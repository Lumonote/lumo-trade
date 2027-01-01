"""仅依据已知收盘数据判断反弹，并按市场状态融合原榜和独立模型。"""
from dataclasses import dataclass
from itertools import product
from math import isfinite
from statistics import median

from analysis.reversal_compound import quarter
from analysis.weak_market import metrics


PHASES = ('上涨','震荡','下跌','反弹')
# 反弹所需条件数、允许新买时的账户总仓位上限、反弹交易期限。
ENTRY = {'关闭':(5,90,0),'试仓':(3,18,5),'分散':(3,36,5),'持有十日':(3,36,10),
         '强确认':(4,36,5),'强确认十日':(4,36,10),'强确认试仓':(4,18,5)}
FILTERS = ('前日普跌','资金转正','收复均线')
for _filter in FILTERS:
    ENTRY[_filter] = (3,36,5)
    ENTRY[_filter+'强确认'] = (4,36,5)
# 个股独立风险分门槛、预计含费净亏损门槛
RISK = {'关闭':(0.,0.),'敏感':(.6,.06),'双弱':(.6,.10),'持续':(.8,.07),'严重':(.8,.12)}
# 保留原榜头部的名额数（仅适用于非弱势日），其余四个数分别为各状态模型权重。
WEIGHTS = {'原榜':(0,0.,0.,0.,0.),'轻量':(0,.10,.10,.25,.30),'均衡':(0,.25,.30,.40,.55),
           '模型优先':(0,.55,.55,.65,.75),'保留前三':(3,.25,.35,.50,.60),
           '保留前五':(5,.30,.40,.50,.75)}


@dataclass(frozen=True)
class Rule:
    entry: str
    risk: str
    model: str

    def label(self):
        return '原龙头＋行业重排' if self==BASE else f'反弹{self.entry} · 风险{self.risk} · 模型{self.model}'


BASE = Rule('关闭','关闭','原榜')
GRID = tuple(Rule(*x) for x in product(tuple(ENTRY)[1:],tuple(RISK)[1:],tuple(WEIGHTS)[1:]))
ORIGINAL = tuple(c for c in GRID if not c.entry.startswith(FILTERS))
FAMILIES = {'基础':ORIGINAL,'增加反弹确认':GRID,'仅五日反弹':tuple(c for c in ORIGINAL if ENTRY[c.entry][2]==5)}


def classify(d,prior):
    """反弹属于 60 日线下的子集，60 日线上按中短期走势区分上涨与震荡。"""
    if any(not isfinite(x) for x in (d['index'],d['ma20'],d['ma60'],d['ret20'],d['breadth'],d['flow'])):
        raise ValueError('市场指标无效')
    up = bool(prior and d['index']>prior['index'])
    votes = sum((up,d['breadth']>=.55,bool(prior and d['flow']>prior['flow']),
                 d['limit_down']==0 or bool(prior and d['limit_down']<prior['limit_down'])))
    if d['index']<d['ma60']:
        return ('反弹' if up and votes>=3 else '下跌'),votes
    return ('上涨' if d['index']>=d['ma20'] and d['ret20']>0 else '震荡'),votes


def rank(codes,scores,phase,name,ready):
    if (len(set(codes))!=len(codes) or set(scores)!=set(codes)
            or any(not 0<=score<=1 for score in scores.values())):
        raise ValueError('状态模型分数或候选不符')
    if not ready or len(codes)<2:
        return list(codes)
    keep,*weights = WEIGHTS[name]
    if phase in ('下跌','反弹'):
        keep = 0
    w = weights[PHASES.index(phase)]
    points = {s:round((1-w)*(1-i/(len(codes)-1))+w*scores[s],10) for i,s in enumerate(codes)}
    return codes[:keep]+sorted(codes[keep:],key=lambda s:-points[s])


def entry(rule,phase,votes,permitted,base_period,confirmations):
    required,cap,period = ENTRY[rule.entry]
    condition = rule.entry.removesuffix('强确认')
    if phase=='反弹' and votes>=required and (condition not in FILTERS or condition in confirmations):
        return True,cap,period
    return permitted,90,base_period


def choose(trials,n,grid=GRID):
    if n not in range(4,13) or set(trials)!=set(GRID):
        raise ValueError('开发期季度或参数组不完整')
    dates = [q['end'] for q in trials[GRID[0]]['main'][:n]]
    if [quarter(d) for d in dates]!=[f'{2023+i//4}Q{i%4+1}' for i in range(n)]:
        raise ValueError('开发期交易日历越界')
    stats = {}
    for c in grid:
        main,stress = [trials[c][k][:n] for k in ('main','stress')]
        if any([q['end'] for q in r]!=dates for r in (main,stress)):
            raise ValueError('日期未对齐')
        stats[c] = metrics(main,stress)
    for c,s in stats.items():
        nearby = [m['raw'] for p,m in stats.items()
                  if sum((c.entry!=p.entry,c.risk!=p.risk,c.model!=p.model))==1]
        s['score'] = .65*s['raw']+.35*median(nearby)
    eligible = [c for c in grid if stats[c]['eligible']]
    return (max(eligible,key=lambda c:stats[c]['score']) if eligible else BASE),stats
