"""沿用龙头行业重排，训练四个独立市场模型，复核反弹入场及个股风险。"""
import argparse
from dataclasses import asdict
from pathlib import Path

from analysis.rebound_learning import predict
from analysis.rebound_policy import BASE, FAMILIES, FILTERS, GRID, RISK, WEIGHTS, Rule, choose, classify, entry, rank
from analysis.weak_market import metrics
from analysis.rebound_risk import risk_scores
from analysis.reversal_compound import quarter
from scripts.backfill_reversal import load, store
from scripts.reversal_validation import _slices
from scripts.validate_reversal import CAPITAL
from scripts.weak_forward import forward
from scripts.weak_review import Market, compare, paths, segment


ROOT = Path('results/rebound_review_20270101')


class Research(Market):
    def __init__(self,last):
        super().__init__(last)
        panel = self.source.frames[0]['quotes'].market
        rows = [dict(day=d['day'],picks=list(x)) for d,x in zip(self.ind,self.features,strict=True)]
        phases = [classify(d,self.ind[i-1] if i else None) for i,d in enumerate(self.ind)]
        self.phase,self.votes = zip(*phases)
        self.confirmations = []
        for i,d in enumerate(self.ind):
            t = self.source.frames[i]['quotes'].t
            conditions = (i>0 and self.ind[i-1]['breadth']<.30,d['flow']>0,
                          d['index']>=sum(panel['market'][t-4:t+1])/5)
            self.confirmations.append([k for k,passed in zip(FILTERS,conditions) if passed])
        self.model,self.log = predict(panel,rows,self.phase,self.features)
        self.risk = risk_scores(panel,rows)
        self.ready = [any(r['state']==s and r['predict_start']<=d['day']<=r['predict_end'] for r in self.log)
                      for d,s in zip(rows,self.phase)]
        self.books = {k:[] for k in WEIGHTS}
        self.flags = {k:[] for k in RISK}
        for i,row in enumerate(rows):
            for name in WEIGHTS:
                codes = rank(row['picks'],self.model[i],self.phase[i],name,self.ready[i])
                if name==BASE.model:
                    signals = self.source.orders[self.prior[i].ranking][i]
                else:
                    signals = {s:f'{self.phase[i]} · {name} 第{j}名' for j,s in enumerate(codes,1)}
                self.books[name].append(signals)
            for key,(cut,_) in RISK.items():
                self.flags[key].append({s for s,x in self.risk[i].items() if cut and x>=cut})

    def instruction(self,i,c):
        allowed,cap,period = entry(c,self.phase[i],self.votes[i],self.source.allowed[i],
                                   self.source.periods[i],self.confirmations[i])
        # 传入与旧账本一致的信号，由引擎统一处理暂停交易并记录被拦截的委托数。
        return allowed,cap,period

    def run(self,plans,*,offset=0,cost=.2,audit=True):
        if len(plans)!=len(self.ind):
            raise ValueError('每日配置长度不符')
        frames,periods,targets,stops = [],[],[],[]
        for i in range(offset,len(plans)):
            c = plans[i]
            allowed,cap,period = self.instruction(i,c)
            orders = self.books[c.model][i] if allowed else {}
            frames.append(dict(self.source.frames[i],signals=[orders],entry_only=True,
                               independent=self.flags[c.risk][i]))
            periods.append(period)
            targets.append(cap)
            stops.append(RISK[c.risk][1])
        result = forward(frames,periods,targets,stops,cost=cost,verify_ledger=audit)
        if audit:
            result['annual'] = _slices(result,CAPITAL,result['summary'],'year')
        return result

    def reference(self,offset=0):
        original = self.source.run(self.prior,offset=offset)
        off = self.run([BASE]*len(self.ind),offset=offset)
        periods = {d['day']:p for d,p in zip(self.ind,self.source.periods,strict=True)}
        for t in off['trades']:
            t.update(base_period=periods[t['signal']],extended=0)
        for key in original:
            if original[key]!=off[key]:
                raise ValueError('关闭增强后无法还原原始龙头行业账本 '+key)
        return original

    def days(self,plans,ledger):
        days = []
        for i,(d,c,curve,orders,events) in enumerate(zip(self.ind,plans,ledger['curve'],ledger['daily_orders'],
                                                       ledger['daily_events'],strict=True)):
            allowed,cap,period = self.instruction(i,c)
            allowed = allowed and self.source.frames[i]['regime']!='halt'
            limit,stop = RISK[c.risk]
            amounts = {o['code']:o['amount'] for o in orders}
            codes = self.books[c.model][i]
            if (not allowed and orders) or not amounts.keys()<=codes.keys():
                raise ValueError('拟买与可用信号不一致')
            candidates = [dict(code=s,amount=amounts.get(s,0.),**self.features[i][s],model=self.model[i][s],
                               risk=self.risk[i][s]) for s in codes]
            days.append(dict(**d,state=self.states[i],prior_state=self.lag[i],phase=self.phase[i],
                             rebound=self.votes[i],model_ready=self.ready[i],risk_limit=limit,stop=stop,
                             period=period,policy=c.label(),target=cap,paused=not allowed,exposure=curve['exposure'],
                             candidates=candidates,events=events,confirmations=self.confirmations[i]))
        return days


def fit(trials,grid=GRID):
    steps = []
    for n in range(4,13):
        c,stats = choose(trials,n,grid)
        end = trials[GRID[0]]['main'][n-1]['end']
        steps.append(dict(train_end=end,effective=f'{2023+n//4}Q{1+n%4}',plan=asdict(c),
                          eligible=sum(s['eligible'] for s in stats.values()),metrics=stats.get(c)))
    return steps,stats


def schedule(rows,steps):
    rules = {s['effective']:Rule(**s['plan']) for s in steps}
    return [BASE if d['day']<'2024' else rules[min(quarter(d['day']),'2026Q1')] for d in rows]


def tune():
    market = Research(2025)
    if market.ind[-1]['day']!='2025-12-31':
        raise ValueError('开发期时间异常')
    before = market.reference()
    trials = {}
    for i,c in enumerate(GRID,1):
        plans = [c]*len(market.ind)
        trials[c] = {name:paths(market.run(plans,cost=cost,audit=False),market.lag)
                     for name,cost in [('main',.2),('stress',.5)]}
        if i%20==0:
            print('开发期',i,'/',len(GRID),flush=True)
    freeze(market,before,trials)


def freeze(market,before,trials):
    if market.ind[-1]['day']!='2025-12-31':
        raise ValueError('只能在开发期冻结')
    families = {}
    for name,grid in FAMILIES.items():
        steps,values = fit(trials,grid)
        if grid==GRID:
            stats = values
        plans = schedule(market.ind,steps)
        main = paths(market.run(plans),market.lag)
        stress = paths(market.run(plans,cost=.5),market.lag)
        families[name] = dict(count=len(grid),main=main,stress=stress,steps=steps,metrics=metrics(main,stress))
        print(name,families[name]['metrics'],flush=True)
    best = max(families,key=lambda k:families[k]['metrics']['raw'])
    steps = families[best]['steps']
    chosen = Rule(**steps[-1]['plan'])
    if chosen!=BASE and paths(market.run([chosen]*len(market.ind)),market.lag)!=trials[chosen]['main']:
        raise ValueError('快速撮合与复核账户不一致')
    plans = schedule(market.ind,steps)
    after = market.run(plans)
    lock = dict(steps=steps,family=best,families=families,inputs=market.digest,training=market.source.training,models=market.log,
                days=market.days(plans,after),base=paths(before,market.lag),dev=paths(after,market.lag),
                trials=[dict(plan=asdict(c),metrics=stats[c],**x) for c,x in trials.items()])
    store(ROOT/'frozen.json.gz',lock)
    print('锁定',steps[-1],flush=True)
    print('截至2025年',lock['base'][-1],lock['dev'][-1],flush=True)


def controls(market,plans,offset):
    result = {}
    for name,buy,risk,model in [('仅反弹',1,0,0),('仅独立风险',0,1,0),('仅分市场模型',0,0,1),
                                ('关闭反弹',0,1,1),('关闭独立风险',1,0,1),('关闭分市场模型',1,1,0)]:
        choices = [Rule(c.entry if buy else BASE.entry,c.risk if risk else BASE.risk,
                        c.model if model else BASE.model) for c in plans]
        r = market.run(choices,offset=offset)
        result[name] = dict(summary=r['summary'],annual=r['annual'],states=segment(r,market.lag[offset:]))
    return result


def evaluate(lock):
    trials = {Rule(**t['plan']):t for t in lock['trials']}
    family = max(FAMILIES,key=lambda k:metrics(lock['families'][k]['main'],lock['families'][k]['stress'])['raw'])
    if (family!=lock['family'] or fit(trials,FAMILIES[family])[0]!=lock['steps']
            or lock['families'][family]['main']!=lock['dev']):
        raise ValueError('无法复现选参')
    market = Research(2026)
    models = [r for r in market.log if r['frozen']]
    if (market.digest!=lock['inputs'] or market.source.training[:-1]!=lock['training'] or
            [r for r in market.log if not r['frozen']]!=lock['models'] or len(models)!=4 or
            {r['state'] for r in models}!=set(market.phase) or
            not all(r['label_end']<'2026'<=r['predict_start'] for r in models)):
        raise ValueError('四个状态的训练边界或开发记录改变')
    plans = schedule(market.ind,lock['steps'])
    data = compare(market,lock,plans,BASE,controls)
    data.update(rebound=True,models=market.log,risk_evidence={},alternatives={})
    # 在开发期定下的三种候选范围分别承接各自的持仓，仅做路径敏感性比较。
    for name,s in lock['families'].items():
        choices = schedule(market.ind,s['steps'])
        r = data['carry']['opt'] if name==family else market.run(choices)
        if paths(r,market.lag)[:12]!=s['main']:
            raise ValueError('候选范围对应的历史路径改变')
        data['alternatives'][name] = dict(summary=r['summary'],annual=r['annual'],
                                         states=segment(r,market.lag),selected=choices[-1].label())
    for k in ('carry','test'):
        r = data[k]['opt']
        evidence = []
        start = len(plans)-len(r['curve'])
        for i,events in enumerate(r['daily_events'],start):
            for event in events:
                if event['reason']=='个股独立风险':
                    s = event['code']
                    score = market.risk[i][s]
                    if score<RISK[plans[i].risk][0]:
                        raise ValueError('独立风险分未到阈值')
                    evidence.append(dict(day=market.ind[i]['day'],code=s,risk=score))
        data['risk_evidence'][k] = evidence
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
        from scripts.rebound_report import export
        export(ROOT,data,frozen)
