"""反转重排的连续资金回测。先在截至 2025 年的单独输入上选参，再载入 2026。"""
from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
from random import Random

from analysis.portfolio_execution import Expiry, run
from analysis.reversal_compound import BASE, GRID, PERIODS, WEIGHTS, WINDOWS, Config
from analysis.reversal_compound import choose, gates, order, quarter, trace
from analysis.reversal_statistics import paired
from scripts.backfill_reversal import load, store
from scripts.compound_forward import forward
from scripts.compound_inputs import OUT, build, read, tape_path
from scripts.cycle_audit import audit
from scripts.reversal_validation import _slices
from scripts.validate_reversal import CAPITAL, LEG, RULES


def account(data,period,cost=.2,*,full=True):
    """按原 5 日波动尺度确定预算，按所选周期模拟交易并记录净值。"""
    report = run(data, [dict(LEG,period=period)], dict(RULES,max_positions=5), CAPITAL,cost,
                 expiry=Expiry('close'),risk_period=5,details=full)
    if full:
        audit(report,data,cost,period=period)
        report['annual'] = _slices(report,CAPITAL,report['summary'],'year')
    return report


class Store:
    """独立无门槛观察账户从 2022 年开始滚动。实际账户于 2023 年开始交易。"""
    def __init__(self, data, cost=.2):
        self.data, self.cost = data,cost
        self.start = next(i for i,f in enumerate(data) if f['day']>='2023-01-01')
        if self.start<max(WINDOWS):
            raise ValueError('没有足够的预热交易日')
        self.active = self.data[self.start:]
        self.monitors = {}
        self.orders = {}

    def nav(self,period):
        if period not in self.monitors:
            self.monitors[period] = account(self.data,period,self.cost)['curve']
        return self.monitors[period]

    def tape(self,c):
        if c.weights not in self.orders:
            self.orders[c.weights] = [order(f,c.weights) for f in self.active]
        mask = gates(self.data,self.nav(c.period),c.window)[self.start:]
        return [dict(f,signals=[signals if allowed else {}])
                for f,signals,allowed in zip(self.active,self.orders[c.weights],mask,strict=True)]

    def setting(self,c):
        f = self.tape(c)
        continuous = account(f,c.period,self.cost)
        separate = account([item for item in f if item['day']>='2026-01-01'],c.period,self.cost)
        return continuous,separate


def parse(row):
    return Config(row['period'],row['window'],tuple(row['weights']))


def fingerprint():
    return {str(y):hashlib.sha256(tape_path(y).read_bytes()).hexdigest() for y in range(2022,2026)}


def refit(traces):
    """每季首日收盘开始应用新参数，不改在途单和已买入的到期日。"""
    schedule = []
    for n in range(4,13):
        cfg,stats = choose(traces,n)
        schedule.append(dict(train_end=traces[BASE][n-1]['end'],quarters=n,
                             effective=f'{2023+n//4}Q{n%4+1}',config=asdict(cfg),
                             metrics=stats[cfg],eligible=sum(v['eligible'] for v in stats.values())))
    return schedule,stats


def tune():
    source = Store(read(2022,2025))
    if source.active[-1]['day']!='2025-12-31':
        raise ValueError('训练截止日期有误')
    traces = {}
    for period in PERIODS:
        for w in WEIGHTS:
            for length in WINDOWS:
                c = Config(period,length,w)
                traces[c] = trace(account(source.tape(c),period,full=False))
        print('完成开发期',period,'日',len(traces),'组',flush=True)
    schedule,stats = refit(traces)
    chosen = parse(schedule[-1]['config'])
    for c in {BASE,chosen}:
        if trace(account(source.tape(c),c.period))!=traces[c]:
            raise ValueError('完整账户与训练账户不一致')
    # 保存每一季的前缀与最终选择，判定脚本只读这份锁定结果。
    payload = dict(fingerprint=fingerprint(),schedule=schedule,chosen=asdict(chosen),
                   trials=[dict(config=asdict(c),stats=stats[c],trace=traces[c]) for c in GRID])
    store(OUT/'locked.json.gz',payload)
    print('训练已锁定',chosen.label(),flush=True)
    return payload


def adaptive(source,schedule,*,carry=False):
    rules = {row['effective']:parse(row['config']) for row in schedule[:-1]}
    if len(rules)!=8 or any(quarter(r['train_end'])>=r['effective'] for r in schedule):
        raise ValueError('季度选参发生重叠')
    if carry:
        for q in range(1,5):
            rules[f'2023Q{q}'] = BASE
            rules[f'2026Q{q}'] = parse(schedule[-1]['config'])
    picks = {c:source.tape(c) for c in {*rules.values(),BASE}}
    actual,base,periods = [],[],[]
    for i,f in enumerate(source.active):
        if quarter(f['day']) in rules:
            c = rules[quarter(f['day'])]
            actual.append(picks[c][i])
            periods.append(c.period)
            base.append(picks[BASE][i])
    trial = forward(actual,periods)
    trial['annual'] = _slices(trial,CAPITAL,trial['summary'],'year')
    return dict(base=account(base,BASE.period),opt=trial)


def permute(tape,seed):
    """保留每一日的可买集合，随机化提交给同一仓位分配器的顺序。"""
    rng = Random(seed)
    for frame in tape:
        entries = list(frame['signals'][0].items())
        rng.shuffle(entries)
        yield dict(frame,signals=[dict(entries)])


def controls(source,c):
    """事先固定的归因对照。只在选参结束后运行，不反馈给选参器。"""
    tape = [f for f in source.tape(c) if f['day'][:4]=='2026']
    random_runs = []
    for seed in range(500):
        stats = account(list(permute(tape,seed)),c.period,full=False)['summary']
        random_runs.append(dict(seed=seed,**{k:stats[k] for k in
                                ('n','win_rate','account_return','max_dd','capital_utilization','end_value')}))
    def single(config):
        frames = [f for f in source.tape(config) if f['day'][:4]=='2026']
        return account(frames,config.period)['summary']
    unfiltered = [dict(f,signals=[order(f,c.weights)]) for f in source.active if f['day'][:4]=='2026']
    return dict(random=random_runs,equal=single(Config(c.period,c.window)),
                original_window=single(Config(c.period,BASE.window,c.weights)),
                original_period=single(Config(BASE.period,c.window,c.weights)),
                no_window=account(unfiltered,c.period)['summary'])


def validate_locked(payload):
    if payload['fingerprint']!=fingerprint():
        raise ValueError('开发数据与锁定版本不同，须重新选参')
    traces = {parse(t['config']):t['trace'] for t in payload['trials']}
    if set(traces)!=set(GRID) or any(len(t)!=12 or t[-1]['end']!='2025-12-31' for t in traces.values()):
        raise ValueError('开发季度不完整')
    schedule,_ = refit(traces)
    if any(parse(a['config'])!=parse(b['config']) or a['train_end']!=b['train_end']
           for a,b in zip(schedule,payload['schedule'],strict=True)) or parse(payload['chosen'])!=parse(schedule[-1]['config']):
        raise ValueError('选参记录无法复现')
    return traces


def evaluate(payload):
    traces = validate_locked(payload)
    configs = {'base':BASE,'opt':parse(payload['chosen'])}
    data = read(2022,2026)
    source = Store(data)
    continuous,test = {},{}
    for k,c in configs.items():
        continuous[k],test[k] = source.setting(c)
        if trace(continuous[k])[:12]!=traces[c]:
            raise ValueError('追加 2026 后开发期净值或交易改变')
    stress = Store(data,cost=.5)
    expensive = {}
    for k,c in configs.items():
        full,year = stress.setting(c)
        expensive[k] = dict(continuous=full['summary'],annual=full['annual'],test=year['summary'])
    experiment = adaptive(source,payload['schedule'])
    carry = adaptive(source,payload['schedule'],carry=True)
    if carry['base']['curve']!=continuous['base']['curve']:
        raise ValueError('跨年原方案无法复现')
    paired_stats = {name:paired(pair['base'],pair['opt']) for name,pair in
                    [('test',test),('forward',experiment)]}
    indices = [data[source.start-1]['index']]+[f['index'] for f in source.active]
    for ledger in continuous.values():
        for d,idx in zip(ledger['curve'],indices[1:],strict=True):
            d['index_close'] = idx
    coverage = [dict(day=f['day'],**f['coverage']) for f in source.active]
    result = dict(base=asdict(BASE),opt=asdict(configs['opt']),continuous=continuous,
                  test=test,forward=experiment,carry=carry,stress=expensive,paired=paired_stats,
                  controls=controls(source,configs['opt']),
                  coverage=coverage,index_start=indices[0])
    store(OUT/'result.json.gz',result)
    for key,pair in [('连续',continuous),('独立2026',test),('逐季验证',experiment)]:
        print(key,[(k,r['summary']['account_return'],r['summary']['end_value']) for k,r in pair.items()])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--part',choices=('all','tune','test','report'),default='all')
    args = parser.parse_args()
    if args.part in ('tune','all'):
        if not all(tape_path(y).exists() for y in range(2022,2026)):
            build(last=2025)
        tune()
    if args.part=='tune':
        return
    lock = load(OUT/'locked.json.gz')
    if args.part!='report':
        if not tape_path(2026).exists():
            build(first=2026)
        evaluate(lock)
    from scripts.compound_report import export
    export(OUT,load(OUT/'result.json.gz'),lock)


if __name__=='__main__':
    main()
