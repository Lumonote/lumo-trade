"""锁定策略的事后大盘归因。只改变开仓许可及分批节奏，不重选模型或持有期。"""
from math import prod
from statistics import median
import numpy as np

from analysis.rotation_signals import shortlist
from scripts.backfill_reversal import load,store
from scripts.rotation_inputs import ROOT, panel
from scripts.rotation_review import build_frames, decisions, replay, validate


def trend(levels):
    """每一项只用包含该交易日在内的最近 60 个沪深 300 收盘点位。"""
    values = np.asarray(levels,dtype=float)
    if len(values)<60 or not np.isfinite(values).all() or values.min()<=0:
        raise ValueError('沪深300预热期或点位不完整')
    averages = np.lib.stride_tricks.sliding_window_view(values,60).mean(1)
    return [None]*59+(values[59:]>=averages).tolist()


def breakdown(ledger,levels):
    curve = ledger['curve']
    n = len(curve)
    if len(levels)<n+60:
        raise ValueError('无上个交易日的完整均线')
    # 归因用昨日已知状态。昨日收盘到今日收盘的盈亏不按今天收盘后的信息归类。
    flags = np.asarray(trend(levels)[-n-1:-1],dtype=bool)
    nav = np.array([1.]+[r['nav'] for r in curve])
    stock = nav[1:]/nav[:-1]-1
    index = np.array(levels[-n-1:])
    daily = index[1:]/index[:-1]-1
    weight = np.array([0.]+[r['exposure'] for r in curve[:-1]])
    parts = []
    for state in (True,False):
        keep = flags==state
        if not keep.any():
            continue
        parts.append(dict(above=state,days=int(keep.sum()),market=float(np.prod(1+daily[keep])-1),
                          matched=float(np.prod(1+daily[keep]*weight[keep])-1),exposure=float(weight[keep].mean()),
                          net=float(np.prod(1+stock[keep])-1)))
    if abs(prod(1+s['net'] for s in parts)-nav[-1])>1e-9:
        raise ValueError('强弱状态的逐日收益无法还原期末资产')
    beta = np.cov(stock,daily)[0,1]/np.var(daily,ddof=1) if daily.std()>0 else None
    corr = np.corrcoef(stock,daily)[0,1] if min(stock.std(),daily.std())>0 else None
    return dict(corr=corr,beta=beta,rows=parts)


def benchmark(p,rows,lock,data):
    plans = decisions(rows,lock['steps'])
    frames = build_frames(p,rows)
    flags = trend(p['market'])[-len(rows):]
    if any(b is None for b in flags) or p['market'][-len(rows)-1:]!=data['levels']:
        raise ValueError('市场基准未对齐')
    guarded = [r if ok else dict(r,picks={k:[] for k in r['picks']})
               for r,ok in zip(rows,flags,strict=True)]
    parts = {k:{v:breakdown(d,p['market']) for v,d in data[k].items()} for k in ('carry','test')}
    cases = {}
    for variant,stagger in [('大盘过滤',False),('大盘过滤并分批',True)]:
        carry = replay(frames,guarded,plans,stagger=stagger)
        delayed = []
        for i in range(plans[-1].period):
            offset = len(rows)-242+i
            result = replay(frames[offset:],guarded[offset:],plans[offset:],stagger=stagger)
            if i==0:
                test = result
            delayed.append(result['summary']['account_return'])
        cases[variant] = dict(carry=carry,test=test,delayed=delayed)
        print(variant,carry['summary']['account_return'],test['summary']['account_return'],
              median(delayed),sum(v>0 for v in delayed),flush=True)
    store(ROOT/'market_check.json.gz',dict(cases=cases,parts=parts,inputs=lock['inputs'],steps=lock['steps']))


if __name__=='__main__':
    lock = load(ROOT/'frozen.json.gz')
    validate(lock)
    p = panel(2026)
    ranks = shortlist(p)
    if ranks['rows'][:-242]!=lock['ranking']['rows']:
        raise ValueError('选股记录变化')
    benchmark(p,ranks['rows'],lock,load(ROOT/'review.json.gz'))
