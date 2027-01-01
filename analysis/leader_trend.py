"""原机器学习榜内的龙头、行业加权和逐季选择。模型不接触执行期的价格。"""
from dataclasses import dataclass
from itertools import product
from math import log
from statistics import median

from analysis.reversal_compound import quarter_returns


# 保留名次、个股相对强度权重、行业持续性权重。其余权重留给原模型名次。
RANKS = {
    '原榜':(12,0.,0.),
    '轻度加权':(0,.12,.12),
    '龙头优先':(0,.35,.15),
    '行业优先':(0,.15,.35),
    '同步走强':(0,.30,.30),
    '保留前二':(2,.30,.20),
    '保留前三':(3,.25,.25),
    '保留前四':(4,.20,.30),
    '强势补位':(5,.35,.25),
    '双强确认':(0,.25,.25),
}
EXTENSION = (5,10,15)
TRAIL = (.05,.08,.12)


@dataclass(frozen=True)
class Setting:
    ranking: str
    extension: int
    trail: float

    def label(self):
        if self==BASE:
            return '原机器学习＋大盘过滤'
        return f'{self.ranking} · 最多延持 {self.extension} 日 · 跟踪回撤 {self.trail:.0%}'


BASE = Setting('原榜',0,0.)
GRID = tuple(Setting(*s) for s in product(tuple(RANKS)[1:],EXTENSION,TRAIL))


def rerank(codes,features,ranking):
    if len(set(codes))!=len(codes) or set(codes)!=set(features):
        raise ValueError('候选与特征未对齐')
    keep,leader,sector = RANKS[ranking]
    points = {}
    for i,code in enumerate(codes):
        a,b = features[code]['leader'],features[code]['persistence']
        if not 0<=a<=1 or not 0<=b<=1:
            raise ValueError('强度必须为有效分位')
        original = 1-i/len(codes)
        value = original*(1-leader-sector)+leader*a+sector*b
        if ranking=='双强确认':
            # 未达到双重确认的股票保持原有顺序，只有双强者获得正向加分。
            value = original+(.25*(a+b) if a>=.70 and b>=.60 else 0.)
        points[code] = round(value,10)
    return codes[:keep]+sorted(codes[keep:],key=lambda c:-points[c])


def metrics(main,stress):
    q = len(main)
    r = quarter_returns(main)
    nav,high = main[-1]['nav'],stress[-1]['nav']
    dd = min(x['dd'] for x in main)
    rest = nav/(1+max(r))
    # 以扣费后的年化对数收益为主，另考察提高成本及去掉最佳季后的表现。
    growth = 4/q*(.70*log(nav)+.20*log(high))+.10*4/(q-1)*log(rest)
    closed = sum(x['n'] for x in main)
    return dict(ret=nav-1,stress=high-1,without_best=rest-1,dd=dd,n=closed,
                positive=sum(v>0 for v in r),raw=growth+.25*dd,
                eligible=closed>=q*3 and dd>=-.30 and nav>1)


def nearby(c):
    return [p for p in GRID if p.ranking==c.ranking and
            abs(TRAIL.index(p.trail)-TRAIL.index(c.trail))+
            abs(EXTENSION.index(p.extension)-EXTENSION.index(c.extension))==1]


def choose(trials,n):
    """在当季开始前截断。优先收益，邻近两个参数的表现作为稳定性修正。"""
    if set(trials)!=set(GRID) or n not in range(4,13):
        raise ValueError('候选组或季度不完整')
    stats = {}
    expected = [r['end'] for r in trials[GRID[0]]['main'][:n]]
    if len(expected)!=n or expected!=sorted(set(expected)) or expected[-1]>='2026':
        raise ValueError('季度越界')
    for c in GRID:
        main,high = (trials[c][k][:n] for k in ('main','stress'))
        if any([r['end'] for r in x]!=expected for x in (main,high)):
            raise ValueError('交易日历错位')
        stats[c] = metrics(main,high)
    for c,s in stats.items():
        others = [stats[p] for p in nearby(c)]
        s['neighbor'] = median(x['ret'] for x in others)
        s['score'] = .8*s['raw']+.2*median(x['raw'] for x in others)
    valid = [c for c,s in stats.items() if s['eligible']]
    best = max(valid,key=lambda c:stats[c]['score']) if valid else BASE
    return best,stats
