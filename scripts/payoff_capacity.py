"""补充检验。固定首轮规则、拓宽单股与波动预算，不增加总风险敞口上限。"""
from itertools import product

from analysis.payoff_policy import BASE, cold_metrics
from scripts.backfill_reversal import load, store
from scripts.payoff_review import ROOT, PayoffMarket, paths, replay, resets, schedule, segment


GRID = tuple(product(('原榜','三项','仅弱势增强'),(18,20,22.5,25),(1.5,2.,2.5,3.)))


def build(market,plans,mode,stock,risk):
    if mode=='原榜':
        plans = [BASE]*len(plans)
    elif mode=='仅弱势增强':
        plans = [c if state=='弱势' else BASE for c,state in zip(plans,market.states,strict=True)]
    elif mode!='三项':
        raise ValueError('未知组合')
    frames,periods,targets = market.prepare(plans)
    for f in frames:
        a,b,dd,cut = f['budget'] or (18,1.5,1.,1.)
        f['budget'] = (a/18*stock,b/1.5*risk,dd,cut)
    return frames,periods,targets


def select(trials,n):
    """在已完成的开发季度内，优先选择空仓账户合格后的最高复利。"""
    if n not in (4,8,12):
        raise ValueError('开发末季错误')
    def performance(row):
        main = row['path'][:n]
        cold = cold_metrics(row['resets'],n)
        return (cold['cold']>0 and cold['cold_min']>=-.25 and min(t['dd'] for t in main)>=-.30,
                main[-1]['nav'],cold['cold'],main[-1]['weak_nav'])
    return max(trials,key=performance)['plan']


def prepare(market,plans,steps):
    batches = [build(market,plans,*step) for step in steps]
    return tuple([batches[int(d['day'][:4])-2023][j][i] for i,d in enumerate(market.ind)] for j in range(3))


def develop(lock):
    m = PayoffMarket(2025)
    plans = schedule(m.ind,lock['steps'])
    if m.ind[-1]['day']!='2025-12-31' or m.days(plans,m.run(plans))!=lock['days']:
        raise ValueError('原预测或开发期输入变化')
    trials = []
    for choice in GRID:
        p = build(m,plans,*choice)
        r = replay(p,audit=False)
        trials.append(dict(plan=list(choice),path=paths(r,m.lag),resets=resets(p,m.lag)))
    steps = [['原榜',18,1.5]]+[select(trials,n) for n in (4,8,12)]
    annual = prepare(m,plans,steps)
    path = paths(replay(annual),m.lag)
    if trials[0]['path']!=lock['base'] or trials[16]['path']!=lock['dev']:
        raise ValueError('标准规模未还原首轮账户')
    print('滚动',steps,path[-1],'固定',steps[-1],max(t['path'][-1]['nav'] for t in trials),flush=True)
    store(ROOT/'capacity_lock.json.gz',dict(trials=trials,steps=steps,path=path,source=lock['steps']))


def evaluate(lock):
    frozen = load(ROOT/'capacity_lock.json.gz')
    steps = frozen['steps']
    if (lock['steps']!=frozen['source'] or steps[1:]!=[select(frozen['trials'],n) for n in (4,8,12)]):
        raise ValueError('资金上限选择不符')
    m = PayoffMarket(2026)
    plans = schedule(m.ind,lock['steps'])
    if m.days(plans,m.run(plans))!=load(ROOT/'review.json.gz')['days']:
        raise ValueError('原始预测不一致')
    primary = prepare(m,plans,steps)
    result = dict(steps=steps)
    for mode,p in [('rolling',primary),('fixed',build(m,plans,*steps[-1]))]:
        result[mode] = {}
        expected = frozen['path'] if mode=='rolling' else next(
            t['path'] for t in frozen['trials'] if t['plan']==steps[-1])
        for name,start in [('carry',0),('test',len(lock['days']))]:
            r = replay(p,start)
            if not start and paths(r,m.lag)[:12]!=expected:
                raise ValueError('资金规模回放前缀不一致')
            result[mode][name] = dict(book=r,states=segment(r,m.lag[start:]))
            print(mode,name,r['summary']['account_return'],r['annual'][-1]['account_return'],flush=True)
    if result['rolling']['test']!=result['fixed']['test']:
        raise ValueError('空仓起步不应受以前账户影响')
    store(ROOT/'capacity.json.gz',result)


if __name__=='__main__':
    locked = load(ROOT/'frozen.json.gz')
    develop(locked)
    evaluate(locked)
