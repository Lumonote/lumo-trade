"""只用收盘前已发生的量价及当日归档。信号最早在下一交易日收盘执行。"""
from __future__ import annotations

import numpy as np
from scipy.stats import rankdata

from analysis.rotation_learning import predict


STYLES = {'dry':'缩量回归','trend':'强势回调','high':'行业突破','quiet':'低波防守',
          'small':'低成交额修复','tree':'树模型','blend':'多因子融合','switch':'市场切换'}
FEATURES = ('当日','三日','五日','二十日','前段趋势','低波','量能收缩','流动性',
            '同行趋势','资金比例','五日资金','收盘强度','日内趋势','隔夜趋势','低价','距高点')


def ranks(x):
    return (rankdata(x,method='average',axis=0)-.5)/len(x)


def snapshot(p,t):
    """只按当日合格样本计算分位，横截面不使用当期以后的上市/退市信息。"""
    if t<60:
        raise ValueError('历史不足')
    price, amount = p['close'][t],p['amount'][t-19:t+1]
    history = p['returns'][t-59:t+1]
    cash = p['flow'][t-4:t+1]
    valid = ((p['allowed'][t]==1) & (p['industry'][t]>0) & (price>=3) & (price<=90)
             & (amount[-1]>=2000) & (amount.mean(0)>=4000) & (amount.min(0)>0)
             & np.isfinite(history).all(0) & np.isfinite(cash).all(0)
             & (price<p['upper'][t]-1e-6) & (price>p['lower'][t]+1e-6)
             & (np.abs(history[-1])<.095))
    idx = np.flatnonzero(valid)
    if len(idx)<500:
        raise ValueError(p['days'][t]+' 候选股票截面不足')
    r = history[:,idx]
    x = np.log1p(r)
    vol = x[-20:].std(0)
    amt, fund = amount[:,idx],cash[:,idx]
    h,l = p['high'][t,idx],p['low'][t,idx]
    intra = np.log(p['close'][t-19:t+1,idx]/p['open'][t-19:t+1,idx]).sum(0)
    ret20 = x[-20:].sum(0)
    group = p['industry'][t,idx].astype(int)
    peers = np.bincount(group)[group]-1
    peer = np.bincount(group,weights=ret20)[group]-ret20
    peer = np.divide(peer,peers,out=np.full_like(peer,np.median(ret20)),where=peers>0)
    path = np.cumsum(x[-20:],axis=0)
    features = np.column_stack((r[-1],x[-3:].sum(0),x[-5:].sum(0),ret20,
                                x[:-5].sum(0),-vol,-amt[-3:].mean(0)/amt.mean(0),amt.mean(0),
                                peer,fund[-1]/amt[-1],fund.sum(0)/amt[-5:].sum(0),
                                (price[idx]-l)/np.maximum(h-l,.01),intra,ret20-intra,-price[idx],
                                ret20-path.max(0)))
    if not np.isfinite(features).all():
        raise ValueError(p['days'][t]+' 因子无效')
    return idx,ranks(features),float(np.mean(ret20>0))


def score(x,model,breadth):
    r1,r3,r5,r20,trend,low,dry,liq,peer,flow,flow5,finish,intra,gap,cheap,near = x.T
    recovery = .30*(1-r5)+.15*(1-r3)+.20*dry+.15*low+.10*finish+.10*peer
    pullback = .30*trend+.20*peer+.20*(1-r5)+.15*dry+.15*low
    breakout = .25*peer+.20*near+.20*r20+.15*flow5+.10*finish+.10*liq
    defense = .45*low+.20*trend+.15*dry+.10*peer+.10*(1-r3)
    small = .35*(1-liq)+.20*cheap+.15*dry+.15*low+.15*(1-r5)
    blend = ranks(.30*recovery+.25*pullback+.25*small+.20*defense)
    # 模型尚未具备成熟标签时使用同一个预设融合分数。
    tree = model if np.isfinite(model).all() else blend
    return dict(dry=recovery,trend=pullback,high=breakout,quiet=defense,small=small,
                tree=tree,blend=.55*blend+.45*tree,
                switch=(.6*pullback+.4*breakout if breadth>=.6 else
                        .6*defense+.4*small if breadth<.4 else .6*recovery+.4*tree))


def shortlist(p):
    start = p['days'].index('2023-01-03')
    days = p['days'][start:]
    features = np.full((len(days),len(p['symbols']),len(FEATURES)),np.nan,dtype=np.float32)
    breadth = []
    for i in range(len(days)):
        ix,x,share = snapshot(p,i+start)
        features[i,ix] = x
        breadth.append(share)
    valid = np.isfinite(features[:,:,0])
    print('截面已完成',len(days),'日',int(valid.sum()),'个有效样本',flush=True)
    model,log = predict(features,p['returns'][start:],days,valid)
    rows = []
    for i,day in enumerate(days):
        ix = np.flatnonzero(valid[i])
        scores = score(features[i,ix],model[i,ix],breadth[i])
        picks = {name:[p['symbols'][ix[j]] for j in np.argsort(-values,kind='stable')[:12]]
                 for name,values in scores.items()}
        rows.append(dict(day=day,breadth=breadth[i],universe=len(ix),picks=picks))
    return dict(rows=rows,training=log)
