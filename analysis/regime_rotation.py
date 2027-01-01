"""收盘市场状态、策略路由和季度选择。输入只有当天及此前的截面和已完成交易。"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from math import log, sqrt
from statistics import median

from analysis.reversal_compound import quarter_returns


STATES = ('强势上涨','震荡上涨','横盘震荡','恐慌急跌','持续弱市')
STYLES = ('行业突破','强势回调','缩量回归','等待企稳','低波防守')
SPECIALISTS = ('high','trend','dry',None,'quiet')
SIZING = {'稳健':(80,60,35,0,0),'均衡':(90,75,50,0,15),'进攻':(90,90,70,0,25)}
HOLDING = {'快速':(10,10,5,5,5),'顺势':(15,10,5,5,10),'中期':(15,15,10,5,10)}
MODEL = {'形态优先':.30,'均衡排序':.52,'模型优先':.75}
CORE = {'保留前1名':1,'保留前3名':3,'保留前4名':4}
OVERLAY = {'基准前2名':2,'基准前3名':3,'基准前4名':4,'基准前5名':5}
EXTRA = {'温和':(90,85,70,35,35),'高参与':(90,90,82,35,40)}


@dataclass(frozen=True)
class Policy:
    budget: str
    horizon: str
    ranking: str
    guard: bool

    def label(self):
        return ' · '.join((self.budget+'仓位',self.horizon+'持有',self.ranking,
                         '均线下停买' if self.guard else '按状态开仓'))


FULL = tuple(Policy(*args) for args in product(SIZING,HOLDING,MODEL,(True,False)))
EXPANDED = FULL+tuple(Policy(*args) for args in product(SIZING,('原滚动','分段'),CORE,(True,False)))
GRID = EXPANDED+tuple(Policy(b,'原滚动',r,True) for b,r in product((*SIZING,*EXTRA),OVERLAY))
INITIAL = Policy('原有','原滚动','基准起步',True)


def classify(rows):
    """突发风险立即生效，恢复需连续两个无新冲击交易日及上涨家数回升。"""
    states,previous = [],''
    quiet = 2
    for r in rows:
        if previous>=r['day'] or not r['count']:
            raise ValueError('市场指标缺失或日期重复')
        previous = r['day']
        up = r['limit_up']/r['count']
        down = r['limit_down']/r['count']
        shock = (down>=.025 or r['ret5']<=-.055 or
                 (r['breadth']<=.14 and (down>=.005 or r['turnover']>=1.2)))
        if shock:
            quiet = 0
        elif quiet<2:
            quiet = min(2,quiet+1) if r['breadth']>=.4 else 0
        rising = r['index']>=r['ma60']
        votes = sum((r['breadth20']>=.58,r['breadth5']>=.54,up>down*2 and up>=.009,
                     r['turnover']>=1.,r['flow']>=0 and r['concentration']>=.30))
        if quiet<2:
            state = 3
        elif (not rising and r['ma20']<r['ma60'] and r['slope']<0 and
              (r['index']<r['ma120'] or r['ret60']<0) and r['breadth20']<.5):
            state = 4
        elif rising and r['index']>r['ma20'] and r['ret20']>.025 and votes>=3:
            state = 0
        elif rising and (r['slope']>=0 or (r['ret20']>0 and votes>=2)):
            state = 1
        else:
            state = 2
        states.append(state)
    return states


def rank(state,ranking,picks,leaders,quotes,prior=None):
    """按模型和对应风格的前十二名做倒序计分，正资金流入居前的行业小幅加分。"""
    if ranking=='基准起步':
        return picks[prior.style]
    if state==3:
        return []
    keep = CORE.get(ranking,OVERLAY.get(ranking,0))
    if keep and prior is None:
        raise ValueError('需要上轮训练时实际使用的策略')
    weight = MODEL.get(ranking,.52)
    scores = {}
    for name,w in (('tree',weight),(SPECIALISTS[state],1-weight)):
        for i,code in enumerate(picks[name]):
            scores[code] = scores.get(code,0.)+w*(12-i)/12
    for code in scores:
        q = quotes.get(code)
        if q is None or not q.valid:
            raise ValueError('当日候选缺少可用行情')
        if q.industry in leaders:
            scores[code] += .05
    ranked = sorted(scores,key=lambda code:-round(scores[code],10))
    if keep:
        return list(dict.fromkeys(picks[prior.style][:keep]+ranked))[:12]
    return ranked[:12]


def horizon(c,state,prior):
    if c.horizon=='原滚动' or (c.horizon=='分段' and state in (0,1)):
        return prior.period
    if c.horizon=='分段':
        return 5 if state in (2,3) else 10
    return HOLDING[c.horizon][state]


def allocation(row,state,regime,c,prior=None,breadth=None):
    """返回目标上限和是否暂停新委托。均线守卫只停新买，原始组合风险限制仍然有效。"""
    if c==INITIAL or c.ranking in OVERLAY:
        blocked = (regime=='halt' or row['index']<row['ma60'] or
                   (prior.filter and breadth<.4))
        if c==INITIAL:
            return 90,blocked
        target = (EXTRA if c.budget in EXTRA else SIZING)[c.budget][state]
        return target,blocked or state==3 or target==0
    target = SIZING[c.budget][state]
    # 叠加策略保留原账户的市场开仓限制，提前卖出由新状态直接触发。
    if c.ranking in CORE:
        return target,target==0 or regime=='halt' or (c.guard and row['index']<row['ma60'])
    if regime=='halt':
        target = 0
    elif regime=='risk_off':
        target = min(target,30)
    paused = target==0 or (c.guard and row['index']<row['ma60'])
    return target,paused


def measure(main,stress):
    n = len(main)
    returns = quarter_returns(main)
    nav = main[-1]['nav']
    risk = min(x['dd'] for x in main)
    positive = sum(r>0 for r in returns)
    high = stress[-1]['nav']
    rest = nav/(1+max(returns))
    downside = sqrt(sum(min(r,0)**2 for r in returns)/n)
    # 扣费后增长为主。去掉最佳季再次评分，降低单一行情主导选择的可能性。
    score = (4/n*(.65*log(nav)+.20*log(high))+.15*4/(n-1)*log(rest)
             +.45*risk-.50*downside+.06*(positive/n-.5))
    trades = sum(x['n'] for x in main)
    return dict(ret=nav-1,stress=high-1,dd=risk,positive=positive,n=trades,ex_best=rest-1,
                raw=score,eligible=nav>1 and trades>=n*3 and risk>=-.30 and positive>=n/3)


def choose(trials,n):
    """传入全轨迹时先截断。相同选股方式和开仓条件下对仓位、期限扰动做稳健性折扣。"""
    if n not in range(4,13) or set(trials)!=set(GRID):
        raise ValueError('训练季度或候选组不全')
    stats = {}
    for c in GRID:
        x,y = [trials[c][k][:n] for k in ('main','stress')]
        if len(x)!=n or len(y)!=n or any(a['end']!=b['end'] or a['end']>='2026' for a,b in zip(x,y)):
            raise ValueError('训练期错位或越界')
        stats[c] = measure(x,y)
    for c,s in stats.items():
        nearby = [p['raw'] for k,p in stats.items() if k.ranking==c.ranking and k.guard==c.guard]
        s['score'] = .7*s['raw']+.3*median(nearby)
    valid = [c for c in GRID if stats[c]['eligible']]
    return (max(valid,key=lambda c:stats[c]['score']) if valid else INITIAL),stats
