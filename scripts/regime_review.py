"""滚动选参和账户复核。开发进程不加载 2026 年行情、排名或结果。"""
from __future__ import annotations

import argparse
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from analysis.regime_features import indicators
from analysis.regime_rotation import CORE, GRID, INITIAL, MODEL, OVERLAY, STATES, STYLES, Policy
from analysis.regime_rotation import allocation, choose, classify, horizon, rank
from analysis.reversal_compound import quarter, trace
from analysis.reversal_statistics import paired
from analysis.rotation_signals import shortlist
from scripts.backfill_reversal import load, store
from scripts.regime_forward import forward
from scripts.reversal_validation import _slices
from scripts.rotation_inputs import ROOT as PRIOR, panel
from scripts.rotation_market import trend
from scripts.rotation_review import build_frames, decisions, replay, validate
from scripts.validate_reversal import CAPITAL


ROOT = Path('results/regime_rotation_20270101')


def archive():
    previous = load(PRIOR/'frozen.json.gz')
    validate(previous)
    hashes = {key:sha256((PRIOR/key).read_bytes()).hexdigest() for key in ['frozen.json.gz']}
    return previous,hashes


class Market:
    def __init__(self,last,previous):
        p = panel(last)
        source = previous['ranking']
        if last==2026:
            # 重训最后一次截面模型，标签边界只能到 2025 年末。
            ranks = shortlist(p)
            end = ranks['training'][-1]
            if (ranks['rows'][:-242]!=source['rows'] or ranks['training'][:-1]!=source['training']
                    or not end['frozen'] or not end['label_end']<'2026'<=end['predict_start']):
                raise ValueError('历史排名改变或留出数据进入训练')
            source = ranks
        self.rows = source['rows']
        self.training = source['training']
        self.frames = build_frames(p,self.rows)
        self.ind = indicators(p)
        if [r['day'] for r in self.ind]!=[r['day'] for r in self.rows]:
            raise ValueError('环境指标与候选未对齐')
        self.states = classify(self.ind)
        self.prior = decisions(self.rows,previous['steps'])
        self.levels = p['market'][-len(self.rows)-60:]
        self.signals = {}
        for name in (*MODEL,*CORE,*OVERLAY,INITIAL.ranking):
            daily = []
            for f,r,state,info in zip(self.frames,self.rows,self.states,self.ind,strict=True):
                codes = rank(state,name,r['picks'],info['leaders'],f['quotes'],self.prior[len(daily)])
                daily.append({c:f'{STATES[state]} · {STYLES[state]} · {name} · 第{i}名'
                              for i,c in enumerate(codes,1)})
            self.signals[name] = daily

    def reference(self,*,cost=.2,start='2023'):
        above = trend(self.levels)[-len(self.rows):]
        filtered = [r if ok else dict(r,picks={name:[] for name in r['picks']})
                    for r,ok in zip(self.rows,above,strict=True)]
        return replay(self.frames,filtered,self.prior,cost=cost,start=start)

    def run(self,plans,*,cost=.2,start='2023',full=True,control=None):
        if control not in (None,'rank','timing'):
            raise ValueError('未知归因模式')
        frames,periods,targets = [],[],[]
        for i,(f,r,s,c) in enumerate(zip(self.frames,self.ind,self.states,plans,strict=True)):
            if f['day'][:4]<start:
                continue
            policy = INITIAL if control=='rank' else c
            target,paused = allocation(r,s,f['regime'],policy,self.prior[i],self.rows[i]['breadth'])
            ranking = INITIAL.ranking if control=='timing' else c.ranking
            ranked = self.signals[ranking][i]
            if control=='rank' and not ranked:
                ranked = self.signals[INITIAL.ranking][i]
            signals = {} if paused else ranked
            frames.append(dict(f,signals=[signals]))
            periods.append(horizon(policy,s,self.prior[i]))
            targets.append(target)
        report = forward(frames,periods,targets,cost=cost,verify_ledger=full)
        if full:
            report['annual'] = _slices(report,CAPITAL,report['summary'],'year')
        return report

    def details(self,plans,report):
        days = []
        for i,(frame,info,s,c,curve,orders) in enumerate(zip(
                self.frames,self.ind,self.states,plans,report['curve'],report['daily_orders'],strict=True)):
            target,paused = allocation(info,s,frame['regime'],c,self.prior[i],self.rows[i]['breadth'])
            amounts = {o['code']:o['amount'] for o in orders}
            ranked = self.signals[c.ranking][i]
            if (paused and amounts) or not amounts.keys()<=ranked.keys():
                raise ValueError('订单不在市场允许的候选内')
            candidates = [dict(code=code,industry=frame['quotes'][code].industry,
                               amount=amounts.get(code,0.)) for code in ranked]
            style = STYLES[s]+' · '+c.ranking if s!=3 else STYLES[s]
            if c==INITIAL:
                style = '基准起步'
            if paused:
                style += '（暂停新买）'
            days.append(dict(**info,state=STATES[s],style=style,policy=c.label(),
                             period=horizon(c,s,self.prior[i]),target=target,paused=paused,
                             exposure=curve['exposure'],candidates=candidates))
        return days


def fit(trials):
    steps = []
    for q in range(4,13):
        c,stats = choose(trials,q)
        end = trials[GRID[0]]['main'][q-1]['end']
        effective = f'{2023+q//4}Q{q%4+1}'
        if quarter(end)>=effective:
            raise ValueError('滚动窗口跨越决策日')
        steps.append(dict(train_end=end,effective=effective,plan=asdict(c),metrics=stats.get(c),
                          count=sum(s['eligible'] for s in stats.values())))
    return steps,stats


def apply_schedule(rows,steps):
    configs = {step['effective']:Policy(**step['plan']) for step in steps}
    return [INITIAL if r['day']<'2024' else configs[min(quarter(r['day']),'2026Q1')] for r in rows]


def tune():
    old,hashes = archive()
    m = Market(2025,old)
    trials = {}
    for i,c in enumerate(GRID,1):
        plans = [c]*len(m.rows)
        trials[c] = {key:trace(m.run(plans,cost=cost,full=False))
                     for key,cost in [('main',.2),('stress',.5)]}
        if i%6==0:
            print('开发期已完成',i,'/',len(GRID),flush=True)
    steps,stats = fit(trials)
    plans = apply_schedule(m.rows,steps)
    dev = m.run(plans)
    base = m.reference()
    if m.ind[-1]['day']!='2025-12-31':
        raise ValueError('训练截止日异常')
    payload = dict(hashes=hashes,steps=steps,indicators=m.ind,dev=trace(dev),base=trace(base),
                   trials=[dict(config=asdict(c),stats=stats[c],**trials[c]) for c in GRID])
    store(ROOT/'frozen.json.gz',payload)
    print('2026 年锁定',steps[-1],flush=True)
    print('逐季收益',[(a['year'],a['account_return']) for a in dev['annual']],flush=True)


def evaluate(lock):
    previous,hashes = archive()
    trials = {Policy(**v['config']):v for v in lock['trials']}
    if hashes!=lock['hashes'] or fit(trials)[0]!=lock['steps']:
        raise ValueError('锁定参数或原始归档改变')
    m = Market(2026,previous)
    if m.ind[:-242]!=lock['indicators']:
        raise ValueError('增加交易日后环境指标发生变化')
    plans = apply_schedule(m.rows,lock['steps'])
    prior = load(PRIOR/'market_check.json.gz')['cases']['大盘过滤']
    accounts,stress,comparison,controls = {},{},{},{}
    for key,first in [('carry','2023'),('test','2026')]:
        base = m.reference(start=first)
        for field in ('trades','curve','summary','holdings'):
            if base[field]!=prior[key][field]:
                raise ValueError(f'{key} 基准账本 {field} 不一致')
        adaptive = m.run(plans,start=first)
        if key=='carry' and (trace(adaptive)[:12]!=lock['dev'] or trace(base)[:12]!=lock['base']):
            raise ValueError('已完成的开发期轨迹变化')
        accounts[key] = dict(base=base,opt=adaptive)
        stress[key] = dict(base=m.reference(start=first,cost=.5)['summary'],
                           opt=m.run(plans,start=first,cost=.5)['summary'])
        controls[key] = {mode:m.run(plans,start=first,control=mode)['summary']
                         for mode in ('rank','timing')}
        comparison[key] = paired(base,adaptive)
        print(key,[(x['summary']['account_return'],x['summary']['max_dd'])
                   for x in (base,adaptive)],flush=True)
    data = dict(**accounts,stress=stress,paired=comparison,controls=controls,selected=plans[-1].label(),
                days=m.details(plans,accounts['carry']['opt']),training=m.training,
                levels=m.levels,steps=lock['steps'])
    # 两组均比较相同的 15 个启动日。
    starts = []
    for lag in range(15):
        j = len(m.rows)-242+lag
        above = trend(m.levels)[-(len(m.rows)-j):]
        base_rows = [r if ok else dict(r,picks={k:[] for k in r['picks']})
                     for r,ok in zip(m.rows[j:],above,strict=True)]
        base = replay(m.frames[j:],base_rows,m.prior[j:])['summary']
        anchor = m.rows[j]['day']
        # 执行账本从空仓开始，状态识别仍包含此前的市场历史。
        daily = data['days'][j:]
        frames = [dict(f,signals=[{} if d['paused'] else m.signals[c.ranking][i]])
                  for i,(f,d,c) in enumerate(zip(m.frames[j:],daily,plans[j:],strict=True),j)]
        opt = forward(frames,[d['period'] for d in daily],[d['target'] for d in daily])['summary']
        if lag==0 and (base!=accounts['test']['base']['summary'] or opt!=accounts['test']['opt']['summary']):
            raise ValueError('独立账户不能复现')
        starts.append(dict(day=anchor,base=base['account_return'],opt=opt['account_return']))
    data['starts'] = starts
    store(ROOT/'review.json.gz',data)
    return data


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=('all','tune','test','report'))
    stage = parser.parse_args().stage
    if stage in ('tune','all'):
        tune()
    if stage!='tune':
        lock = load(ROOT/'frozen.json.gz')
        results = load(ROOT/'review.json.gz') if stage=='report' else evaluate(lock)
        from scripts.regime_report import export
        export(ROOT,results,lock)
