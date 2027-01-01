"""龙头行业榜内的相对强弱、收盘风险预算与逐季选择。"""
from dataclasses import dataclass
from itertools import product
from math import isfinite, log, prod, tanh
from statistics import median

from analysis.reversal_compound import quarter, quarter_returns


# 原榜前几名不动、常态权重、预警及弱势权重
RANKINGS = {
    '原榜':(0,0.,0.), '预警加强':(0,.10,.40), '均衡':(0,.30,.30),
    '强度优先':(0,.50,.50), '保留前二':(2,.35,.50), '保留前四':(4,.40,.55),
    '仅预警调整':(0,0.,.50),
}
# 常态、预警、弱势下的持仓亏损阈值。0 关闭。
STOPS = {'关闭':(0.,0.,0.),'紧':(.06,.04,.04),'中':(.09,.06,.05),
         '宽':(.12,.09,.06),'仅风险期':(0.,.07,.05)}
# 预警、跌破 60 日线的目标上限，以权益百分数计。
CAPS = {'关闭':(90,90),'缓降':(80,60),'减半':(65,45),'防守':(50,20),'避险':(35,0),
        '临界缓降':(80,70),'临界防守':(55,35),'广度恶化':(60,45),'快速下行':(55,20)}
STATES = ('常态','预警','弱势')


@dataclass(frozen=True)
class Plan:
    rank: str
    stop: str
    cap: str

    def label(self):
        if self==BASE:
            return '原龙头＋行业重排'
        return f'{self.rank} · 亏损退出{self.stop} · 仓位{self.cap}'


BASE = Plan('原榜','关闭','关闭')
GRID = tuple(Plan(*v) for v in product(tuple(RANKINGS)[1:],tuple(STOPS)[1:],tuple(CAPS)[1:]))


def state(d):
    if not all(isfinite(d[k]) for k in ('index','ma60','ma20','ret5','breadth5')):
        raise ValueError('市场观察窗口缺失')
    if d['index']<d['ma60']:
        return '弱势'
    warnings = (d['index']<d['ma20'],d['ret5']<0,d['breadth5']<.45)
    return '预警' if sum(warnings)>=2 else '常态'


def limits(plan,regime,d):
    i = STATES.index(regime)
    target = (90,*CAPS[plan.cap])[i]
    # 条件降仓在数据确认时生效。解除额外限制不撤回之前已触发的卖单。
    if plan.cap.startswith('临界'):
        if d['index']>1.02*d['ma60'] or d['ret5']>=0:
            target = 90
    elif plan.cap=='广度恶化' and d['breadth20']>=.40:
        target = 90
    elif plan.cap=='快速下行' and (d['breadth5']>=.40 or d['ret5']>=0):
        target = 90
    return target,STOPS[plan.stop][i]


def strength(returns,d):
    """收益以小数输入。把超额相对零点压缩，避免单纯减同一个基准后横截面排序不变。"""
    if len(returns)!=20 or any(not isfinite(r) or r<=-1 for r in returns):
        raise ValueError('个股近20日收益不完整')
    fast = prod(1+r for r in returns[-5:])-1-d['ret5']
    slow = prod(1+r for r in returns)-1-d['ret20']
    if not isfinite(fast+slow):
        raise ValueError('超额强度无效')
    score = .5+.25*(tanh(fast/.05)+tanh(slow/.10))
    return dict(excess5=fast,excess20=slow,strength=score)


def reorder(codes,signals,name,regime):
    if set(codes)!=set(signals) or len(codes)!=len(signals):
        raise ValueError('相对强度与候选不一致')
    keep,ordinary,caution = RANKINGS[name]
    w = ordinary if regime=='常态' else caution
    score = {s:round((1-w)*(1-i/len(codes))+w*signals[s]['strength'],12)
             for i,s in enumerate(codes)}
    return codes[:keep]+sorted(codes[keep:],key=lambda s:-score[s])


def metrics(main,stress):
    """收益与弱势日复利共同评分，额外检查交易成本和去掉最好季度后的表现。"""
    n = len(main)
    last,high = main[-1],stress[-1]
    weak = last['weak_nav']
    ret = last['nav']
    dd = min(q['dd'] for q in main)
    count = sum(q['n'] for q in main)
    rest = ret/(1+max(quarter_returns(main)))
    overall = (.70*log(ret)+.20*log(high['nav']))*4/n+.10*log(rest)*4/(n-1)
    defense = (.8*log(weak)+.2*log(high['weak_nav']))*4/n
    raw = overall+2*defense+.40*dd
    return dict(ret=ret-1,weak=weak-1,stress=high['nav']-1,stress_weak=high['weak_nav']-1,
                dd=dd,n=count,without_best=rest-1,raw=raw,eligible=count>=3*n and dd>=-.30 and ret>1)


def choose(trials,n):
    if n not in range(4,13) or set(trials)!=set(GRID):
        raise ValueError('选参季度或参数组不完整')
    expected = [f'{2023+i//4}Q{i%4+1}' for i in range(n)]
    stats = {}
    calendar = [q['end'] for q in trials[GRID[0]]['main'][:n]]
    if [quarter(d) for d in calendar]!=expected:
        raise ValueError('开发季度错位')
    for c in GRID:
        a,b = [trials[c][k][:n] for k in ('main','stress')]
        if any([q['end'] for q in path]!=calendar for path in (a,b)):
            raise ValueError('成本测试日历错位')
        stats[c] = metrics(a,b)
    for c,r in stats.items():
        # 单独更换一项规则，降低偶然组合对评分的影响。
        neighbors = [m['raw'] for other,m in stats.items()
                     if sum((other.rank!=c.rank,other.stop!=c.stop,other.cap!=c.cap))==1]
        r['score'] = .75*r['raw']+.25*median(neighbors)
    eligible = [c for c in GRID if stats[c]['eligible']]
    best = max(eligible,key=lambda c:stats[c]['score']) if eligible else BASE
    return best,stats
