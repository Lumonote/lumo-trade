"""本地全市场策略重选，开发、锁定和最后一年检验分步进行。"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, asdict
from hashlib import sha256
from itertools import product
from math import log, sqrt
from statistics import median

import numpy as np

from analysis.reversal_compound import quarter, quarter_returns, trace
from analysis.reversal_statistics import paired
from analysis.rotation_signals import STYLES, shortlist
from analysis.screener_portfolio import Quote
from scripts.backfill_reversal import load, store
from scripts.compound_forward import forward
from scripts.reversal_compound import BASE, Store, account
from scripts.compound_inputs import read
from scripts.reversal_validation import _slices
from scripts.rotation_inputs import ROOT, extract, filename, panel
from scripts.validate_reversal import CAPITAL


SIZING = dict(stock_cap=18,theme_cap=100,risk_pct=1.5,industry_cap=25)
PERIODS = (5,10,15)


@dataclass(frozen=True)
class Plan:
    style: str
    period: int
    filter: bool

    def label(self):
        return f'{STYLES[self.style]} · {self.period} 日 · '+('宽度≥40%' if self.filter else '基础风控')


GRID = tuple(Plan(*args) for args in product(STYLES,PERIODS,(False,True)))
INITIAL = Plan('blend',10,True)


class Quotes(dict):
    """按需读取当日报价。候选名单更新或停牌后，仍保留所有持仓的估值入口。"""
    def __init__(self,market,t,lookup):
        super().__init__()
        self.market,self.t,self.lookup = market,t,lookup

    def __missing__(self,code):
        j,t,m = self.lookup[code],self.t,self.market
        px = float(m['close'][t,j])
        if not np.isfinite(px):
            self[code] = None
            return None
        ret = m['returns'][t-19:t+1,j]*100
        sector = int(m['industry'][t,j])
        q = Quote(code,px,float(ret[-1]),float(m['ref'][t,j]),float(m['upper'][t,j]),
                  float(m['lower'][t,j]),None,None,bool(m['allowed'][t,j]),volume=1.,
                  industry=m['sectors'][sector],returns=tuple(ret.tolist()) if np.isfinite(ret).all() else ())
        self[code] = q
        return q

    def get(self,code,default=None):
        return self[code] if code in self.lookup else default


def build_frames(p,rows):
    lookup = {s:j for j,s in enumerate(p['symbols'])}
    offset = len(p['days'])-len(rows)
    result = []
    for t,r in enumerate(rows,offset):
        if r['day']!=p['days'][t] or set(r['picks'])!=set(STYLES):
            raise ValueError('排序与行情不一致')
        result.append(dict(day=r['day'],quotes=Quotes(p,t,lookup),available=[True],
                           regime=p['regime'][t],index=p['market'][t]))
    return result


def replay(frames,rows,plans,*,sizing=SIZING,cost=.2,start='2023',stagger=False):
    chosen,periods = [],[]
    for f,r,c in zip(frames,rows,plans,strict=True):
        if f['day'][:4]<start:
            continue
        codes = r['picks'][c.style] if not c.filter or r['breadth']>=.4 else []
        signal = {s:f'{STYLES[c.style]} 第{i}名' for i,s in enumerate(codes,1)}
        chosen.append(dict(f,signals=[signal]))
        periods.append(c.period)
    report = forward(chosen,periods,sizing=sizing,cost=cost,stagger=stagger)
    report['annual'] = _slices(report,CAPITAL,report['summary'],'year')
    return report


def metric(path,stress):
    q = len(path)
    r = quarter_returns(path)
    dd = min(step['dd'] for step in path)
    net,high = path[-1]['nav'],stress[-1]['nav']
    downside = sqrt(sum(min(0,v)**2 for v in r)/q)
    positive = sum(v>0 for v in r)
    # 以两种成本下的复合收益为主，扣除全期回撤和下行波动。
    score = 4/q*(.7*log(net)+.3*log(high)) + .60*dd - downside + .08*(positive/q-.5)
    return dict(ret=net-1,stress=high-1,dd=dd,positive=positive,n=sum(b['n'] for b in path),
                score=score,ex_best=net/(1+max(r))-1)


def select(trials,n):
    if n<4 or n>12 or any(len(v[key])<n for v in trials.values() for key in ('main','stress')):
        raise ValueError('训练期不完整')
    scores = {c:metric(v['main'][:n],v['stress'][:n]) for c,v in trials.items()}
    for c,s in scores.items():
        same = [x['score'] for k,x in scores.items() if c.style==k.style]
        s['robust'] = .6*s['score']+.4*median(same)
        s['eligible'] = s['n']>=n*3 and s['dd']>=-.30 and s['positive']>=n/3 and s['ret']>0
    eligible = [c for c in GRID if scores[c]['eligible']]
    best = max(eligible,key=lambda c:scores[c]['robust']) if eligible else INITIAL
    return best,scores


def schedule(trials):
    steps = []
    for n in range(4,13):
        plan,stats = select(trials,n)
        cutoff = trials[INITIAL]['main'][n-1]['end']
        effective = f'{2023+n//4}Q{n%4+1}'
        if quarter(cutoff)>=effective:
            raise ValueError('换仓日与训练期重叠')
        steps.append(dict(train_end=cutoff,effective=effective,plan=asdict(plan),
                          eligible=sum(s['eligible'] for s in stats.values()),metrics=stats[plan]))
    return steps,stats


def decisions(rows,steps):
    rules = {s['effective']:Plan(**s['plan']) for s in steps}
    return [INITIAL if r['day']<'2024' else rules['2026Q1' if r['day']>='2026' else quarter(r['day'])]
            for r in rows]


def inputs(last):
    for year in range(2022,last+1):
        if not filename(year).is_file():
            extract(year)
    return panel(last)


def fingerprint():
    return {str(y):sha256(filename(y).read_bytes()).hexdigest() for y in range(2022,2026)}


def tune():
    p = inputs(2025)
    ranking = shortlist(p)
    store(ROOT/'rank2025.json.gz',ranking)
    rows = ranking['rows']
    frames = build_frames(p,rows)
    trials = {}
    for i,c in enumerate(GRID,1):
        trials[c] = {key:trace(replay(frames,rows,[c]*len(rows),cost=cost))
                     for key,cost in [('main',.2),('stress',.5)]}
        if i%6==0:
            print('开发完成',i,len(GRID),flush=True)
    steps,stats = schedule(trials)
    dev = replay(frames,rows,decisions(rows,steps))
    lock = dict(inputs=fingerprint(),steps=steps,dev=trace(dev),ranking=ranking,
                trials=[dict(plan=asdict(c),metrics=stats[c],**v) for c,v in trials.items()])
    store(ROOT/'frozen.json.gz',lock)
    print('锁定',steps[-1],flush=True)
    print('开发期逐季',[(a['year'],a['account_return']) for a in dev['annual']],flush=True)


def validate(lock):
    if fingerprint()!=lock['inputs']:
        raise ValueError('锁定行情已变化')
    trials = {Plan(**t['plan']):t for t in lock['trials']}
    if set(trials)!=set(GRID) or schedule(trials)[0]!=lock['steps']:
        raise ValueError('锁定组合无法复现')
    if lock['steps'][-1]['train_end']!='2025-12-31':
        raise ValueError('训练日期异常')


def baseline(cost=.2):
    source = Store(read(2022,2026),cost=cost)
    return source.setting(BASE)


def evaluate(lock):
    validate(lock)
    p = inputs(2026)
    ranking = shortlist(p)
    rows = ranking['rows']
    old = lock['ranking']
    if rows[:len(old['rows'])]!=old['rows'] or ranking['training'][:-1]!=old['training']:
        raise ValueError('追加年份污染了开发期排序')
    model = ranking['training'][-1]
    if not model['frozen'] or not model['label_end']<'2026'<=model['predict_start']:
        raise ValueError('模型未冻结')
    frames = build_frames(p,rows)
    plans = decisions(rows,lock['steps'])
    carry = replay(frames,rows,plans)
    if trace(carry)[:12]!=lock['dev']:
        raise ValueError('开发期资金发生变化')
    test = replay(frames,rows,plans,start='2026')
    before,alone = baseline()
    stress_base,stress_alone = baseline(.5)
    # 在原仓位规则下单独检验新排名，也保留旧信号按较高仓位的对照。
    old_inputs = Store(read(2022,2026)).tape(BASE)
    old_periods = [10]*len(old_inputs)
    old_large = forward(old_inputs,old_periods,sizing=SIZING)
    old_single = [f for f in old_inputs if f['day'][:4]=='2026']
    old_large_test = forward(old_single,[10]*len(old_single),sizing=SIZING)
    controls = {}
    for name,start,wide,stress in [('carry','2023',old_large,stress_base),('test','2026',old_large_test,stress_alone)]:
        controls[name] = dict(small=replay(frames,rows,plans,start=start,sizing={})['summary'],
                              wide=wide['summary'],stress_base=stress['summary'],
                              stress_opt=replay(frames,rows,plans,start=start,cost=.5)['summary'])
    data = dict(carry=dict(base=before,opt=carry),test=dict(base=alone,opt=test),controls=controls,
                label='全市场滚动选股',selected=plans[-1].label(),training=ranking['training'],
                paired=dict(carry=paired(before,carry),test=paired(alone,test)),
                levels=p['market'][-len(rows)-1:],last=rows[-1],last_plan=asdict(plans[-1]))
    store(ROOT/'review.json.gz',data)
    for k in ('carry','test'):
        print(k,[(r['summary']['account_return'],r['summary']['max_dd']) for r in data[k].values()])
    return data


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=('tune','test','report','all'))
    stage = parser.parse_args().stage
    if stage in ('all','tune'):
        tune()
    if stage!='tune':
        lock = load(ROOT/'frozen.json.gz')
        data = evaluate(lock) if stage!='report' else load(ROOT/'review.json.gz')
        from scripts.rotation_report import export
        export(ROOT,data,lock)
