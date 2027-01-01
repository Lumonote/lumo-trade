"""对龙头行业重排增加延续模型、个股盈亏比分布与账户独立风险预算。"""
import argparse
from dataclasses import asdict
from pathlib import Path

import numpy as np

from analysis.payoff_learning import predict as payoff
from analysis.payoff_learning import _targets as stock_outcome
from analysis.payoff_policy import BASE, GRID, OBJECTIVES, OFF, PAYOFF, Rule, admission, budget, choose, objective, rank
from analysis.rebound_policy import classify
from analysis.recovery_learning import predict as recovery
from analysis.recovery_learning import _target as market_outcome
from analysis.reversal_compound import quarter
from scripts.backfill_reversal import load, store
from scripts.reversal_validation import _slices
from scripts.validate_reversal import CAPITAL
from scripts.weak_forward import forward
from scripts.weak_review import Market, compare, paths, segment


ROOT = Path('results/payoff_review_20270101')


class PayoffMarket(Market):
    def __init__(self,last):
        super().__init__(last)
        panel = self.source.frames[0]['quotes'].market
        rows = [dict(day=d['day'],picks=list(x)) for d,x in zip(self.ind,self.features,strict=True)]
        self.recovery,first = recovery(panel,self.ind,self.features)
        self.predictions,second = payoff(panel,rows,self.features)
        self.log = first+second
        self.phase,self.votes = zip(*(classify(d,self.ind[i-1] if i else None) for i,d in enumerate(self.ind)))
        values = np.asarray(panel['market'],dtype=float)
        changes = values[1:]/values[:-1]-1
        self.volatility = [float(changes[f['quotes'].t-20:f['quotes'].t].std()) for f in self.source.frames]
        self.books = {}
        for name in (OFF,*PAYOFF):
            book = []
            for i,x in enumerate(self.features):
                codes,valid = rank(list(x),self.predictions[i],name,self.states[i])
                if name==OFF:
                    orders = self.source.orders[self.prior[i].ranking][i]
                else:
                    orders = {s:f'{name} 第{j}名' for j,s in enumerate(codes,1) if s in valid}
                book.append((codes,orders))
            self.books[name] = book

    def prepare(self,plans):
        if len(plans)!=len(self.ind):
            raise ValueError('计划日历不一致')
        frames,periods,targets = [],[],[]
        for i,c in enumerate(plans):
            allow,cap,period = admission(c.recovery,self.phase[i],self.votes[i],self.recovery[i],
                                       self.source.allowed[i],self.source.periods[i])
            target,spec = budget(c.budget,self.states[i],self.volatility[i],cap)
            orders = self.books[c.payoff][i][1] if allow else {}
            frames.append(dict(self.source.frames[i],signals=[orders],entry_only=True,budget=spec))
            periods.append(period)
            targets.append(target)
        return frames,periods,targets

    def run(self,plans,*,offset=0,cost=.2,audit=True):
        return replay(self.prepare(plans),offset=offset,cost=cost,audit=audit)

    def reference(self,offset=0):
        original = self.source.run(self.prior,offset=offset)
        off = self.run([BASE]*len(self.ind),offset=offset)
        periods = {r['day']:n for r,n in zip(self.ind,self.source.periods,strict=True)}
        for t in off['trades']:
            t.update(base_period=periods[t['signal']],extended=0)
        if off!=original:
            raise ValueError('关闭增强后无法还原龙头行业基准')
        return original

    def days(self,plans,ledger):
        frames,periods,_ = self.prepare(plans)
        result = []
        for i,(d,point,orders,events,b) in enumerate(zip(self.ind,ledger['curve'],ledger['daily_orders'],
                                                         ledger['daily_events'],ledger['budgets'],strict=True)):
            c = plans[i]
            codes,valid = self.books[c.payoff][i]
            amounts = {o['code']:o['amount'] for o in orders}
            paused = not frames[i]['signals'][0] or frames[i]['regime']=='halt' or b['target']==0
            if (paused and amounts) or not amounts.keys()<=valid.keys():
                raise ValueError('候选与买入预算不符')
            candidates = [dict(code=s,amount=amounts.get(s,0.),**self.features[i][s],eligible=s in valid,
                               payoff=self.predictions[i][s]) for s in codes]
            result.append(dict(**d,phase=self.phase[i],rebound=self.votes[i],recovery=self.recovery[i],
                               volatility=self.volatility[i],state=self.states[i],prior_state=self.lag[i],
                               policy=c.label(),period=periods[i],target=b['target'],budget=b,stop=0.,
                               paused=paused,exposure=point['exposure'],events=events,candidates=candidates))
        return result


def replay(prepared,offset=0,end=None,*,cost=.2,audit=True):
    frames,periods,targets = (x[offset:end] for x in prepared)
    result = forward(frames,periods,targets,[0.]*len(frames),cost=cost,verify_ledger=audit)
    if audit:
        result['annual'] = _slices(result,CAPITAL,result['summary'],'year')
    return result


def resets(prepared,lag,*,audit=False):
    """每条路径都重新生成账户与委托，首季同时作为 1 月起步账户的首个观察点。"""
    frames = prepared[0]
    starts = [i for i,f in enumerate(frames) if not i or quarter(f['day'])!=quarter(frames[i-1]['day'])]
    boundaries = starts+[len(frames)]
    if len(starts)!=12 or frames[-1]['day']!='2025-12-31':
        raise ValueError('空仓选参仅允许使用开发期行情')
    output = {}
    for i,start in enumerate(starts):
        end = boundaries[i+1 if i%4 else i+4]
        for delay in ((0,5,10) if not i%4 else (0,)):
            r = replay(prepared,start+delay,end,audit=audit)
            output[f'{i}+{delay}'] = paths(r,lag[start+delay:end])
    return output


def fit(trials):
    paths_by_rule = {(name,stride):[] for name in (*OBJECTIVES,'稳健') for stride in (1,2,4)}
    for n in range(4,13):
        _,stats = choose(trials,n)
        end = trials[GRID[0]]['main'][n-1]['end']
        eligible = [c for c in GRID if stats[c]['eligible']]
        for (name,stride),steps in paths_by_rule.items():
            if n%stride:
                c = Rule(**steps[-1]['plan'])
            else:
                c = max(eligible,key=lambda x:objective(stats[x],n,name),default=BASE)
            steps.append(dict(train_end=end,effective=f'{2023+n//4}Q{n%4+1}',plan=asdict(c),
                              eligible=len(eligible),metrics=stats.get(c),updated=not n%stride,
                              selection=objective(stats[c],n,name) if c!=BASE else None))
    return {f'{k}·{n}季':v for (k,n),v in paths_by_rule.items()},stats


def schedule(rows,steps):
    use = {s['effective']:Rule(**s['plan']) for s in steps}
    return [BASE if d['day']<'2024' else use[min(quarter(d['day']),'2026Q1')] for d in rows]


def tune():
    market = PayoffMarket(2025)
    if market.ind[-1]['day']!='2025-12-31':
        raise ValueError('开发截止日不符')
    before = market.reference()
    trials = {}
    for j,c in enumerate(GRID,1):
        prepared = market.prepare([c]*len(market.ind))
        t = {name:paths(replay(prepared,cost=cost,audit=False),market.lag)
             for name,cost in [('main',.2),('stress',.5)]}
        trials[c] = dict(**t,starts=resets(prepared,market.lag))
        if j%10==0:
            print('完成连续与独立账户',j,'/',len(GRID),flush=True)
    freeze(market,before,trials)


def freeze(market,before,trials):
    if market.ind[-1]['day']!='2025-12-31':
        raise ValueError('开发截止日不符')
    candidates,stats = fit(trials)
    rolling = {}
    for name,steps in candidates.items():
        prepared = market.prepare(schedule(market.ind,steps))
        trace = paths(replay(prepared),market.lag)
        cold = resets(prepared,market.lag)
        rolling[name] = dict(steps=steps,dev=trace,resets=cold)
    winner = strongest(rolling)
    steps = candidates[winner]
    chosen = Rule(**steps[-1]['plan'])
    if chosen!=BASE:
        prepared = market.prepare([chosen]*len(market.ind))
        if (paths(replay(prepared),market.lag)!=trials[chosen]['main']
                or resets(prepared,market.lag,audit=True)!=trials[chosen]['starts']):
            raise ValueError('快速复算和独立核对不符')
    plans = schedule(market.ind,steps)
    after = market.run(plans)
    lock = dict(steps=steps,models=market.log,training=market.source.training,inputs=market.digest,
                rolling=rolling,winner=winner,
                days=market.days(plans,after),dev=paths(after,market.lag),base=paths(before,market.lag),
                resets={k:resets(market.prepare(seq),market.lag,audit=True)
                        for k,seq in [('base',[BASE]*len(plans)),('opt',plans)]},
                trials=[dict(x,plan=asdict(c),metrics=stats[c]) for c,x in trials.items()])
    if lock['dev']!=rolling[winner]['dev'] or lock['resets']['opt']!=rolling[winner]['resets']:
        raise ValueError('滚动资金路径未还原')
    store(ROOT/'frozen.json.gz',lock)
    print('滚动收益第一',winner,flush=True)
    print('锁定',steps[-1],flush=True)
    print('开发期账户',lock['base'][-1],lock['dev'][-1],flush=True)


def strongest(rolling):
    return max(rolling,key=lambda name:rolling[name]['dev'][-1]['nav'])


def controls(market,plans,offset):
    result = {}
    for name,a,b,c in [('仅反弹延续',1,0,0),('仅盈亏比',0,1,0),('仅动态预算',0,0,1),
                       ('关闭反弹延续',0,1,1),('关闭盈亏比',1,0,1),('关闭动态预算',1,1,0)]:
        choices = [Rule(r.recovery if a else OFF,r.payoff if b else OFF,r.budget if c else OFF) for r in plans]
        r = market.run(choices,offset=offset)
        result[name] = dict(summary=r['summary'],annual=r['annual'],states=segment(r,market.lag[offset:]))
    return result


def assessment(market,days):
    """只在两种账户结算后按入场收盘价检查成熟标签，单独保存，不加入信号。"""
    checks = []
    for d,f in zip(days,market.source.frames,strict=True):
        quotes = f['quotes']
        p,t = quotes.market,quotes.t
        if d['day']<'2026' or t+6>=len(p['days']):
            continue
        codes = [x['code'] for x in d['candidates']]
        cols = np.asarray([quotes.lookup[s] for s in codes])
        valid,returns,mae = stock_outcome(p,t,cols)
        actual = {s:dict(net=a,mae=b) for s,a,b in zip(np.asarray(codes)[valid].tolist(),
                                                        returns.tolist(),mae.tolist(),strict=True)}
        checks.append(dict(day=d['day'],end=p['days'][t+6],continued=market_outcome(p['market'],t),stocks=actual))
    return checks


def evaluate(lock):
    trials = {Rule(**t['plan']):t for t in lock['trials']}
    candidates,_ = fit(trials)
    winner = strongest(lock['rolling'])
    if (winner!=lock['winner'] or candidates[winner]!=lock['steps'] or
            candidates!={k:r['steps'] for k,r in lock['rolling'].items()}):
        raise ValueError('未能重现全部季末选参')
    market = PayoffMarket(2026)
    models = [r for r in market.log if r['frozen']]
    if (market.digest!=lock['inputs'] or market.source.training[:-1]!=lock['training'] or
            [r for r in market.log if not r['frozen']]!=lock['models'] or len(models)!=2 or
            {r['state'] for r in models}!={'反弹延续','盈亏比'} or
            not all(r['label_end']<'2026'<=r['predict_start'] for r in models)):
        raise ValueError('模型标签边界或开发期特征发生变化')
    plans = schedule(market.ind,lock['steps'])
    data = compare(market,lock,plans,BASE,controls)
    data.update(payoff=True,models=market.log,assessment=assessment(market,data['days']))
    # 全期固定参数是开发期看完后才选出的，单列其 2026 两个账户，避免混入逐季曲线。
    best = max(GRID,key=lambda c:trials[c]['main'][-1]['nav'])
    data['fixed'] = dict(plan=asdict(best),dev=trials[best]['main'])
    for k,offset in [('carry',0),('test',len(lock['days']))]:
        r = market.run([best]*len(plans),offset=offset)
        if not offset and paths(r,market.lag)[:12]!=data['fixed']['dev']:
            raise ValueError('固定参数前缀未还原')
        data['fixed'][k] = dict(summary=r['summary'],annual=r['annual'],states=segment(r,market.lag[offset:]))
    store(ROOT/'review.json.gz',data)
    return data


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=('tune','test','report','all'))
    stage = parser.parse_args().stage
    if stage in ('tune','all'):
        tune()
    if stage!='tune':
        frozen = load(ROOT/'frozen.json.gz')
        data = load(ROOT/'review.json.gz') if stage=='report' else evaluate(frozen)
        from scripts.payoff_report import export
        export(ROOT,data,frozen)
