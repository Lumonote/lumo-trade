"""用前缀曲线选参。比率均为小数，收益按账户净值复合，零交易期仍计入时间。"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations, product
from math import fsum, isfinite, log, prod
from statistics import median


FACTORS = ('低波动','风险调整趋势','净流入占比','同行强度','流动性')
WINDOWS = (60,90,120,150,180)
PERIODS = tuple(range(2,11))
WEIGHTS = ((20,)*5,) + tuple(
    tuple((40 if size==1 else 35) if i in preferred else (15 if size==1 else 10)
          for i in range(5)) for size in (1,2) for preferred in combinations(range(5),size))


@dataclass(frozen=True)
class Config:
    period: int = 10
    window: int = 120
    weights: tuple = WEIGHTS[0]

    def __post_init__(self):
        if (self.period not in PERIODS or self.window not in WINDOWS or self.weights not in WEIGHTS
                or type(self.period) is not int or type(self.window) is not int):
            raise ValueError('不在预设的持有期、观察期和因子权重范围内')

    def label(self):
        return f'{self.period} 日 / {self.window} 日 / '+ '·'.join(map(str,self.weights))


BASE = Config()
GRID = tuple(Config(*parts) for parts in product(PERIODS,WINDOWS,WEIGHTS))


def order(f,weights):
    original = f['signals'][0]
    if original.keys()!=f['factors'].keys():
        raise ValueError('股票池与因子不一致')
    scores = {c:round(fsum(x*w for x,w in zip(fs,weights,strict=True))/100,6)
              for c,fs in f['factors'].items()}
    # 同分沿用同日大单分项净流入原榜，避免用代码改变旧排序。
    return {c:original[c] for c in sorted(original,key=lambda c:-scores[c])}


def gates(frames,curve,window):
    if window not in WINDOWS or len(curve)!=len(frames):
        raise ValueError('观察窗口或交易日历无效')
    result = []
    for i,(f,p) in enumerate(zip(frames,curve,strict=True)):
        if f['day']!=p['day'] or not isfinite(p['nav']) or p['nav']<=0:
            raise ValueError('观察净值或交易日不一致')
        result.append(i>=window and p['nav']>curve[i-window]['nav'] and f['available'][0]
                      and f['regime'] in ('neutral','risk_off','risk_on','recovery'))
    return result


def quarter(day):
    return day[:4]+'Q'+str((int(day[5:7])-1)//3+1)


def trace(report):
    """季末数据只从已成交记录和已知日终净值中取，未来退出不提前计入。"""
    counts = {}
    for t in report['trades']:
        k = quarter(t['sell'])
        counts[k] = counts.get(k,0)+1
    result = {}
    for day in report['curve']:
        key = quarter(day['day'])
        point = result.setdefault(key,dict(n=counts.get(key,0),dd=0.,days=0,exposure=0.))
        point['end'] = day['day']
        point['nav'] = day['nav']
        point['dd'] = min(point['dd'],day['dd'])
        point['days'] += 1
        point['exposure'] += day['exposure']
    return list(result.values())


def quarter_returns(points):
    nav = [1.]+[r['nav'] for r in points]
    return [b/a-1 for a,b in zip(nav,nav[1:])]


def measure(points,reference):
    if not points or [r['end'] for r in points]!=[r['end'] for r in reference]:
        raise ValueError('训练季度无法对齐')
    q = len(points)
    days = sum(r['days'] for r in points)
    exposure = fsum(r['exposure'] for r in points)/days
    closed = sum(r['n'] for r in points)
    returns,base = quarter_returns(points),quarter_returns(reference)
    positive = sum(x>0 for x in returns)
    beats = sum(x>y+1e-12 for x,y in zip(returns,base))
    nav = points[-1]['nav']
    dd = min(r['dd'] for r in points)
    # 年化对数超额收益扣回撤，另按季度盈利及跑赢频率各给最多四个百分点。
    score = 4/q*log(nav/reference[-1]['nav'])+dd+.08*((positive+beats)/q-1)
    return dict(ret=nav-1,dd=dd,n=closed,exposure=exposure,positive=positive,beats=beats,
                worst=min(returns),raw=score,active=closed>=5*q and exposure>=.05)


def neighbors(c):
    """上下一个持有期、相邻观察窗，以及同一持有期/观察窗下最接近的权重。"""
    distance = lambda w: sum(abs(x-y) for x,y in zip(c.weights,w))
    nearest = min(distance(w) for w in WEIGHTS if w!=c.weights)
    return ([Config(p,c.window,c.weights) for p in PERIODS if abs(p-c.period)==1]
            + [Config(c.period,w,c.weights) for w in WINDOWS if abs(w-c.window)==30]
            + [Config(c.period,c.window,w) for w in WEIGHTS if distance(w)==nearest])


def choose(traces, quarters):
    """先截断至决策时点，再做分数、近邻与资格比较。无可靠候选时沿用基准。"""
    if quarters<4 or any(len(traces[c])<quarters for c in GRID):
        raise ValueError('训练窗口不完整')
    baseline = traces[BASE][:quarters]
    stats = {c:measure(traces[c][:quarters],baseline) for c in GRID}
    floor = max(0.,stats[BASE]['ret'])
    for c,s in stats.items():
        nearby = [stats[k] for k in neighbors(c)]
        local = median(v['raw'] for v in nearby)
        mid = median(v['ret'] for v in nearby)
        s.update(score=(s['raw']+local)/2,neighbor_return=mid,neighbors=len(nearby),
                 eligible=(s['active'] and s['ret']>floor and mid>0 and s['beats']>=quarters/3))
    candidates = [c for c in GRID if stats[c]['eligible'] and stats[c]['score']>stats[BASE]['score']]
    best = max(candidates,key=lambda c:stats[c]['score']) if candidates else BASE
    return best,stats


def rolling(curve, length):
    """每个交易日向前看 length 个交易日，按起止净值计算含现金的组合收益率。"""
    if type(length) is not int or length<1:
        raise ValueError('窗口须为正整数')
    nav = [1.] + [row['nav'] for row in curve]
    if not all(isfinite(x) and x>0 for x in nav):
        raise ValueError('净值必须为正')
    returns = [y/x-1 for x,y in zip(nav,nav[1:])]
    if abs(prod(1+r for r in returns)-nav[-1])>1e-9:
        raise ValueError('日收益复合与期末净值不一致')
    return [None if i<length else nav[i]/nav[i-length]-1 for i in range(1,len(nav))]
