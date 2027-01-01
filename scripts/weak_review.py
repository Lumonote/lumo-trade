"""在冻结的龙头行业榜上逐季优化，先锁定开发期，再分别追加两种 2026 账户。"""
from __future__ import annotations

import argparse
from dataclasses import asdict
from hashlib import sha256
from math import prod
from pathlib import Path

from analysis.regime_features import indicators
from analysis.reversal_compound import quarter, trace
from analysis.reversal_statistics import paired
from analysis.weak_market import BASE, GRID, RANKINGS, Plan, choose, limits, reorder, state, strength
from scripts.backfill_reversal import load, store
from scripts.leader_review import Panel, RANK_ONLY, STRICT, Setting, fit as prior_fit, previous, rollout
from scripts.reversal_validation import _slices
from scripts.rotation_market import trend
from scripts.validate_reversal import CAPITAL
from scripts.weak_forward import forward


ROOT = Path('results/weak_review_20270101')


def paths(ledger,regimes):
    """每日收益归到前一收盘已知的状态，季度末记录截至当时的累计弱势收益。"""
    out = trace(ledger)
    previous_nav = weak = 1.
    start = 0
    if len(regimes)!=len(ledger['curve']):
        raise ValueError('市场状态与账户日历不同')
    for q in out:
        end = start+q['days']
        for d,prior in zip(ledger['curve'][start:end],regimes[start:end],strict=True):
            if prior=='弱势':
                weak *= d['nav']/previous_nav
            previous_nav = d['nav']
        q['weak_nav'] = weak
        start = end
    return out


def fit(trials):
    steps = []
    for n in range(4,13):
        plan,stats = choose(trials,n)
        end = trials[GRID[0]]['main'][n-1]['end']
        effective = f'{2023+n//4}Q{1+n%4}'
        if quarter(end)>=effective:
            raise ValueError('未来信息进入当季选择')
        steps.append(dict(train_end=end,effective=effective,plan=asdict(plan),
                          eligible=sum(s['eligible'] for s in stats.values()),metrics=stats.get(plan)))
    return steps,stats


def schedule(rows,steps):
    periods = {s['effective']:Plan(**s['plan']) for s in steps}
    return [BASE if r['day']<'2024' else periods[min(quarter(r['day']),'2026Q1')] for r in rows]


class Market:
    def __init__(self,last):
        past,source = previous()
        path = STRICT/'frozen.json.gz'
        lock = load(path)
        if (lock['source']!=source or lock['min_gain']!=.10 or
                prior_fit({Setting(**t['config']):t for t in lock['trials']})[0]!=lock['steps']):
            raise ValueError('原龙头重排选参档案不一致')
        self.digest = [source,sha256(path.read_bytes()).hexdigest()]
        p = self.source = Panel(last,past)
        if p.info[:len(lock['features'])]!=lock['features']:
            raise ValueError('原行业或龙头因子改变')
        self.prior = [Setting(c.ranking,0,0.) for c in rollout(p.rows,lock['steps'])]
        quotes = p.frames[0]['quotes']
        market = quotes.market
        self.ind = indicators(market)
        self.states = [state(d) for d in self.ind]
        # 首日空仓，前一日只需判断是否低于均线。预警和常态的细分自首个信号日开始。
        above = trend(market['market'])[-len(self.ind)-1]
        self.lag = ['期初' if above else '弱势']+self.states[:-1]
        self.features = []
        self.signals = {name:[] for name in RANKINGS}
        for i,(frame,prior,d) in enumerate(zip(p.frames,self.prior,self.ind,strict=True)):
            if frame['day']!=d['day'] or abs(d['ma60']-p.ma60[i])>1e-9:
                raise ValueError('指数与基准错位')
            old = p.orders[prior.ranking][i]
            info = {}
            for j,code in enumerate(old,1):
                returns = frame['quotes'][code].returns
                info[code] = dict(original=j,**p.info[i][code],**strength([x/100 for x in returns],d))
            self.features.append(info)
            for name in RANKINGS:
                codes = reorder(list(old),info,name,self.states[i])
                mapping = {s:f'{name} 第{n}名' for n,s in enumerate(codes,1)}
                self.signals[name].append(old if name==BASE.rank else mapping)

    def run(self,plans,*,offset=0,cost=.2,audit=True):
        frames,targets,stops = [],[],[]
        p = self.source
        for i,(frame,c,regime) in enumerate(zip(p.frames,plans,self.states,strict=True)):
            if i<offset:
                continue
            target,stop = limits(c,regime,self.ind[i])
            signals = self.signals[c.rank][i] if p.allowed[i] and target else {}
            frames.append(dict(frame,signals=[signals]))
            targets.append(target)
            stops.append(stop)
        out = forward(frames,p.periods[offset:],targets,stops,cost=cost,verify_ledger=audit)
        if audit:
            out['annual'] = _slices(out,CAPITAL,out['summary'],'year')
        return out

    def reference(self,offset=0):
        original = self.source.run(self.prior,offset=offset)
        check = self.run([BASE]*len(self.ind),offset=offset)
        by_day = {d['day']:n for n,d in enumerate(self.ind)}
        for t in check['trades']:
            i = by_day[t['signal']]
            t.update(base_period=self.source.periods[i],extended=0)
        if original!=check:
            raise ValueError('关闭增强后与龙头行业基准不一致')
        return original

    def days(self,plans,ledger):
        rows = []
        for i,(c,d,curve,orders,events) in enumerate(zip(plans,self.ind,ledger['curve'],
                ledger['daily_orders'],ledger['daily_events'],strict=True)):
            target,stop = limits(c,self.states[i],d)
            amounts = {o['code']:o['amount'] for o in orders}
            paused = not self.source.allowed[i] or self.source.frames[i]['regime']=='halt' or not target
            codes = self.signals[c.rank][i]
            if (paused and orders) or not amounts.keys()<=codes.keys():
                raise ValueError('拟买计划与信号不符')
            candidates = [dict(code=s,amount=amounts.get(s,0.),**self.features[i][s]) for s in codes]
            rows.append(dict(**d,period=self.source.periods[i],paused=paused,policy=c.label(),
                             exposure=curve['exposure'],state=self.states[i],prior_state=self.lag[i],
                             target=target,stop=stop,candidates=candidates,events=events))
        return rows


def tune():
    market = Market(2025)
    if market.ind[-1]['day']!='2025-12-31':
        raise ValueError('开发截止日异常')
    before = market.reference()
    trials = {}
    for j,c in enumerate(GRID,1):
        plans = [c]*len(market.ind)
        trials[c] = {name:paths(market.run(plans,cost=cost,audit=False),market.lag)
                     for name,cost in [('main',.2),('stress',.5)]}
        if j%16==0:
            print('开发期',j,'/',len(GRID),flush=True)
    steps,stats = fit(trials)
    chosen = Plan(**steps[-1]['plan'])
    if chosen!=BASE and paths(market.run([chosen]*len(market.ind)),market.lag)!=trials[chosen]['main']:
        raise ValueError('快速撮合结果与独立复核不符')
    plans = schedule(market.ind,steps)
    after = market.run(plans)
    lock = dict(inputs=market.digest,steps=steps,base=paths(before,market.lag),dev=paths(after,market.lag),
                days=market.days(plans,after),training=market.source.training,
                trials=[dict(plan=asdict(c),metrics=stats[c],**r) for c,r in trials.items()])
    store(ROOT/'frozen.json.gz',lock)
    print('锁定',steps[-1],flush=True)
    print('截至2025年',lock['base'][-1],lock['dev'][-1],flush=True)


def segment(ledger,regimes):
    """状态只取前收盘。以持仓过夜的权重归因，计入整个账户的费用及空仓日。"""
    by_year = {}
    nav,exposure = 1.,0.
    for point,prior in zip(ledger['curve'],regimes,strict=True):
        for name in ('合计',point['day'][:4]):
            groups = by_year.setdefault(name,{})
            row = groups.setdefault(prior,dict(days=0,active=0,exposure=0.,factor=1.,pnl=0.))
            row['days'] += 1
            row['active'] += int(exposure>0)
            row['exposure'] += exposure
            row['factor'] *= point['nav']/nav
            row['pnl'] += CAPITAL*(point['nav']-nav)
        nav,exposure = point['nav'],point['exposure']
    for year,groups in by_year.items():
        for s in groups.values():
            s['exposure'] /= s['days']
        summary = (ledger['summary'] if year=='合计' else
                   next(y for y in ledger['annual'] if y['year']==year))
        if abs(prod(s['factor'] for s in groups.values())-1-summary['account_return'])>1e-10:
            raise ValueError('分状态复利不能还原账户')
    return by_year


def controls(market,plans,offset):
    result = {}
    for label,rank,stop,cap in [('仅超额排序',1,0,0),('仅亏损退出',0,1,0),('仅降仓',0,0,1),
                                 ('关闭超额排序',0,1,1),('关闭亏损退出',1,0,1),('关闭降仓',1,1,0)]:
        variant = [Plan(c.rank if rank else BASE.rank,c.stop if stop else BASE.stop,
                        c.cap if cap else BASE.cap) for c in plans]
        out = market.run(variant,offset=offset)
        result[label] = dict(summary=out['summary'],annual=out['annual'],
                             states=segment(out,market.lag[offset:]))
    return result


def evaluate(lock):
    trials = {Plan(**t['plan']):t for t in lock['trials']}
    if fit(trials)[0]!=lock['steps']:
        raise ValueError('开发记录与冻结参数不符')
    market = Market(2026)
    if market.digest!=lock['inputs'] or market.source.training[:-1]!=lock['training']:
        raise ValueError('数据或训练前缀发生改变')
    data = compare(market,lock,schedule(market.ind,lock['steps']),BASE,controls)
    store(ROOT/'review.json.gz',data)
    return data


def compare(market,lock,plans,base,split):
    """共享连续账户、独立账户、压力成本和启动日对照，原榜必须精确复现。"""
    old = load(RANK_ONLY/'review.json.gz')
    j = len(lock['days'])
    if len(plans)-j!=242 or market.ind[j]['day']!='2026-01-05':
        raise ValueError('留出窗口异常')
    data = dict(steps=lock['steps'],selected=plans[-1].label(),training=market.source.training,
                states={},weak={},stress={},paired={},parts={},starts=[])
    for k,offset in [('carry',0),('test',j)]:
        baseline = market.reference(offset)
        if old[k]['opt']!=baseline:
            raise ValueError('无法复现原基准 '+k)
        enhanced = market.run(plans,offset=offset)
        if not offset:
            days = market.days(plans,enhanced)
            if (days[:j]!=lock['days'] or paths(baseline,market.lag)[:12]!=lock['base']
                    or paths(enhanced,market.lag)[:12]!=lock['dev']):
                raise ValueError('开发期信号、特征或净值发生改变')
            data['days'] = days
        data[k] = dict(base=baseline,opt=enhanced)
        data['states'][k] = {v:segment(r,market.lag[offset:]) for v,r in data[k].items()}
        data['weak'][k] = {v:r['合计']['弱势']['factor']-1 for v,r in data['states'][k].items()}
        data['paired'][k] = paired(baseline,enhanced)
        data['stress'][k] = {}
        for v,choices in [('base',[base]*len(plans)),('opt',plans)]:
            r = market.run(choices,offset=offset,cost=.5)
            data['stress'][k][v] = dict(**r['summary'],weak=paths(r,market.lag[offset:])[-1]['weak_nav']-1)
        data['parts'][k] = split(market,plans,offset)
        print(k,data['weak'][k],[(s['summary']['account_return'],s['summary']['max_dd'])
                                for s in data[k].values()],flush=True)
    for i,r in enumerate(old['starts'],j):
        b = market.run([base]*len(plans),offset=i)
        a = market.run(plans,offset=i)
        if r['day']!=market.ind[i]['day'] or r['opt']!=b['summary']['account_return']:
            raise ValueError('初始交易机会错位')
        data['starts'].append(dict(day=r['day'],base=r['opt'],opt=a['summary']['account_return'],
                                   base_weak=paths(b,market.lag[i:])[-1]['weak_nav']-1,
                                   opt_weak=paths(a,market.lag[i:])[-1]['weak_nav']-1))
    return data


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=('tune','test','report','all'))
    stage = parser.parse_args().stage
    if stage in ('tune','all'):
        tune()
    if stage!='tune':
        frozen = load(ROOT/'frozen.json.gz')
        data = load(ROOT/'review.json.gz') if stage=='report' else evaluate(frozen)
        from scripts.weak_report import export
        export(ROOT,data,frozen)
