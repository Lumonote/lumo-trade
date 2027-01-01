"""龙头行业榜的增量信号及含空仓启动的扩展窗口选参。"""
from dataclasses import dataclass
from itertools import product
from math import isfinite, log
from statistics import median

from analysis.reversal_compound import quarter
from analysis.weak_market import metrics


# 延续概率下限，最少确认票数，二次确认，行业扩散下限，反弹买入总仓位上限。
RECOVERY = {'试仓':(.45,3,False,.50,18), '扩散':(.50,3,False,.65,30),
            '强势':(.50,4,False,.60,18), '持续':(.55,3,False,.55,30),
            '二次确认':(.50,3,True,.50,18), '严格':(.60,4,True,.65,18)}
# 非弱势排序权重，反弹排序权重，要求正期望的范围，盈亏比下限。
PAYOFF = {'弱势择优':(0.,.55,'弱势',1.), '轻量':(.16,.40,'弱势',.9),
          '重排':(.35,.60,'无',0.), '均衡':(.35,.60,'风险期',1.),
          '净收益':(.45,.70,'全部',.9), '高盈亏比':(.60,.75,'全部',1.15)}
# 20 日指数波动率目标，预警倍率，弱势倍率，账户回撤阈值，回撤后倍率。
BUDGET = {'缓调':(.014,1.,.85,.10,.8), '稳健':(.011,.85,.75,.07,.65),
          '防守':(.009,.65,.55,.05,.5), '预警收缩':(.013,.60,.85,.08,.7),
          '回撤优先':(.015,.95,.90,.04,.5)}


@dataclass(frozen=True)
class Rule:
    recovery: str
    payoff: str
    budget: str

    def label(self):
        return ('原龙头＋行业重排' if self==BASE else
                f'反弹{self.recovery} · 盈亏比{self.payoff} · 预算{self.budget}')


OFF = '关闭'
BASE = Rule(OFF,OFF,OFF)
GRID = tuple(Rule(*c) for c in product(RECOVERY,PAYOFF,BUDGET))

# 各方案共同要求空仓对数收益为正、最差起点不低于 -25%。
# 收益、年初空仓、单季空仓、弱势、压力成本的权重。弱势含两种账户。
OBJECTIVES = {'复利优先':(1.,0.,0.,0.,0.), '兼顾年初':(.75,.25,0.,0.,0.),
              '兼顾弱势':(.6,.2,0.,.2,0.), '独立账户':(.25,.5,.15,.1,0.),
              '分季收益':(.4,.2,.3,.1,0.), '成本压力':(.4,.2,0.,.1,.3)}


def objective(r,n,name):
    if name=='稳健':
        return r['score']
    values = (log(1+r['ret'])*4/n,r['cold'],r['reset'],
              (log(1+r['weak'])*4/n+r['cold_weak'])/2,log(1+r['stress'])*4/n)
    return sum(w*x for w,x in zip(OBJECTIVES[name],values,strict=True))


def admission(name,phase,votes,forecast,original,period):
    if name==OFF or phase not in ('反弹','下跌'):
        return bool(original),90,period
    prob,minimum,second,breadth,cap = RECOVERY[name]
    ok = (phase=='反弹' and forecast['ready'] and forecast['prob']>=prob
          and votes>=minimum and (not second or forecast['confirm']) and forecast['diffusion']>=breadth)
    return bool(ok),cap if ok else 0,5 if ok else period


def rank(codes,forecast,name,state):
    """净期望/不利波动与条件盈亏比用当日榜内顺序，避免极大预测值垄断排名。"""
    if not codes or len(set(codes))!=len(codes) or set(forecast)!=set(codes):
        raise ValueError('个股预测与原榜不符')
    if name==OFF or not all(p['ready'] for p in forecast.values()):
        return list(codes),set(codes)
    normal,weak,scope,threshold = PAYOFF[name]
    weight = weak if state=='弱势' else normal
    restrict = scope in ('全部',state) or (scope=='风险期' and state!='常态')
    valid = {s for s,p in forecast.items() if not restrict or p['edge']>0 and p['ratio']>=threshold}
    def order(field):
        values = {s:field(p) for s,p in forecast.items()}
        if not all(isfinite(x) for x in values.values()):
            raise ValueError('预测无效')
        return {s:sum(v>x for v in values.values())+.5*(sum(v==x for v in values.values())-1)
                for s,x in values.items()}
    edge = order(lambda p:p['edge']/max(.005,p['mae']))
    ratio = order(lambda p:p['ratio'])
    score = {s:round((1-weight)*i+weight*(.7*edge[s]+.3*ratio[s]),10) for i,s in enumerate(codes)}
    return sorted(codes,key=lambda s:(s not in valid,score[s])),valid


def budget(name,state,volatility,cap):
    """既有持仓不强平，只限制收盘后允许冻结的新增资金。"""
    if name==OFF:
        return cap,None
    if not isfinite(volatility) or volatility<0:
        raise ValueError('指数波动率无效')
    target,warning,weak,drawdown,factor = BUDGET[name]
    scale = min(1.,target/max(.001,volatility))*{'常态':1.,'预警':warning,'弱势':weak}[state]
    scale = max(.25,scale)
    return int(cap*scale+1e-10),(18*scale,1.5*scale,drawdown,factor)


def cold_metrics(paths,n):
    """每年首日、延后 5/10 日起步以及逐季清零，截断到最后一个完整开发季度。"""
    years,quarters = [],[]
    for start in range(0,n,4):
        length = min(4,n-start)
        for delay in (0,5,10):
            path = paths[f'{start}+{delay}'][:length]
            if len(path)!=length:
                raise ValueError('年初空仓账户不足')
            years.append(path[-1])
            if not delay:
                quarters.append(path[0])
        for i in range(start+1,start+length):
            quarters.append(paths[f'{i}+0'][0])
    def annual(key):
        return sum(log(t[key]) for t in years)*4/(3*n)
    def quarterly(key):
        return sum(log(t[key]) for t in quarters)*4/n
    gains = [t['nav']-1 for t in years]
    return dict(cold=annual('nav'),cold_weak=annual('weak_nav'),reset=quarterly('nav'),
                reset_weak=quarterly('weak_nav'),cold_min=min(gains),cold_wins=sum(x>0 for x in gains),
                cold_count=len(gains),cold_median=median(gains))


def choose(trials,n):
    if n not in range(4,13) or set(trials)!=set(GRID):
        raise ValueError('开发网格或窗口长度有误')
    dates = [r['end'] for r in trials[GRID[0]]['main'][:n]]
    if [quarter(d) for d in dates]!=[f'{2023+i//4}Q{i%4+1}' for i in range(n)]:
        raise ValueError('选参日历错误')
    stats = {}
    for rule,t in trials.items():
        main,stress = (t[k][:n] for k in ('main','stress'))
        if any([r['end'] for r in path]!=dates for path in (main,stress)):
            raise ValueError('成本复核日历错误')
        for i in range(n):
            for delay in ((0,5,10) if i%4==0 else (0,)):
                end = min(i+4,n) if i%4==0 else i+1
                path = t['starts'][f'{i}+{delay}'][:end-i]
                if [r['end'] for r in path]!=dates[i:end]:
                    raise ValueError('空仓验证日历错误')
        r = metrics(main,stress)
        r.update(cold_metrics(t['starts'],n))
        # 原得分含双倍弱势日对数收益、压力成本、最佳季剔除及回撤项。
        r['continuous'] = r['raw']
        r['raw'] = (.4*r['continuous']+.4*(r['cold']+2*r['cold_weak'])
                    +.2*(r['reset']+2*r['reset_weak'])+.25*r['cold_min'])
        r['eligible'] = r['eligible'] and r['cold']>0 and r['cold_min']>=-.25
        stats[rule] = r
    for c,s in stats.items():
        near = [v['raw'] for o,v in stats.items()
                if sum((c.recovery!=o.recovery,c.payoff!=o.payoff,c.budget!=o.budget))==1]
        s['score'] = .65*s['raw']+.35*median(near)
    allowed = [c for c in GRID if stats[c]['eligible']]
    return (max(allowed,key=lambda c:stats[c]['score']) if allowed else BASE),stats
