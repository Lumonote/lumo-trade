"""原机器学习和大盘过滤上的增量研究。先冻结季度选择，再追加最后一年。"""
from __future__ import annotations

import argparse
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

import numpy as np

from analysis.leader_strength import features
from analysis.leader_trend import BASE, GRID, RANKS, Setting, choose, rerank
from analysis.reversal_compound import quarter, trace
from analysis.reversal_statistics import paired
from analysis.rotation_signals import shortlist, STYLES
from scripts.backfill_reversal import load, store
from scripts.leader_forward import forward
from scripts.reversal_validation import _slices
from scripts.rotation_inputs import ROOT as PRIOR, panel
from scripts.rotation_market import trend
from scripts.rotation_review import build_frames, decisions, replay, validate
from scripts.validate_reversal import CAPITAL


ROOT = Path('results/leader_trend_20270101')
STRICT = ROOT/'高盈利延持探索'
RANK_ONLY = ROOT/'仅排序探索'


def previous():
    filename = PRIOR/'frozen.json.gz'
    data = load(filename)
    validate(data)
    return data,sha256(filename.read_bytes()).hexdigest()


class Panel:
    def __init__(self,last,old,min_gain=0.):
        self.min_gain = min_gain
        p = panel(last)
        archive = old['ranking']
        if last==2026:
            full = shortlist(p)
            model = full['training'][-1]
            if (full['rows'][:-242]!=archive['rows'] or full['training'][:-1]!=archive['training']
                    or not model['frozen'] or not model['label_end']<'2026'<=model['predict_start']):
                raise ValueError('模型未冻结或追加年度改变历史排序')
            archive = full
        self.training = archive['training']
        rows = archive['rows']
        self.frames = build_frames(p,rows)
        self.plans = decisions(rows,old['steps'])
        self.periods = [c.period for c in self.plans]
        self.rows = [dict(day=r['day'],picks=r['picks'][c.style])
                     for r,c in zip(rows,self.plans,strict=True)]
        self.info = features(p,self.rows)
        self.ma60 = np.lib.stride_tricks.sliding_window_view(np.asarray(p['market']),60).mean(axis=1)[-len(rows):]
        above = trend(p['market'])[-len(rows):]
        self.guarded = [r if ok else dict(r,picks={k:[] for k in r['picks']})
                        for r,ok in zip(rows,above,strict=True)]
        self.allowed = [ok and (not c.filter or r['breadth']>=.4) for ok,r,c in
                        zip(above,rows,self.plans,strict=True)]
        self.orders = {}
        for rank in RANKS:
            daily = []
            for r,f,c in zip(self.rows,self.info,self.plans,strict=True):
                codes = rerank(r['picks'],f,rank)
                name = STYLES[c.style] if rank==BASE.ranking else rank
                daily.append({s:f'{name} 第{i}名' for i,s in enumerate(codes,1)})
            self.orders[rank] = daily

    def baseline(self,offset=0,cost=.2):
        return replay(self.frames[offset:],self.guarded[offset:],self.plans[offset:],cost=cost)

    def run(self,choices,*,offset=0,cost=.2,audit=True):
        frames = []
        for t,(f,c) in enumerate(zip(self.frames,choices,strict=True)):
            if t>=offset:
                signal = self.orders[c.ranking][t] if self.allowed[t] else {}
                frames.append(dict(f,signals=[signal]))
        use = choices[offset:]
        ledger = forward(frames,self.periods[offset:],[c.extension for c in use],
                         [c.trail for c in use],cost=cost,verify_ledger=audit,min_gain=self.min_gain)
        if audit:
            ledger['annual'] = _slices(ledger,CAPITAL,ledger['summary'],'year')
        return ledger

    def days(self,choices,ledger):
        result = []
        for t,(c,daily,orders,events) in enumerate(zip(choices,ledger['curve'],ledger['daily_orders'],
                                                       ledger['daily_events'],strict=True)):
            old = self.rows[t]['picks']
            planned = {o['code']:o['amount'] for o in orders}
            codes = self.orders[c.ranking][t]
            paused = not self.allowed[t] or self.frames[t]['regime']=='halt'
            if (paused and planned) or not planned.keys()<=codes.keys():
                raise ValueError('委托与可交易候选不符')
            candidates = [dict(code=s,original=old.index(s)+1,amount=planned.get(s,0.),
                               **self.info[t][s]) for s in codes]
            result.append(dict(day=daily['day'],index=self.frames[t]['index'],ma60=float(self.ma60[t]),
                               period=self.periods[t],paused=paused,policy=c.label(),exposure=daily['exposure'],
                               candidates=candidates,events=events))
        return result


def fit(trials):
    steps = []
    for n in range(4,13):
        config,stats = choose(trials,n)
        end = trials[GRID[0]]['main'][n-1]['end']
        effective = f'{2023+n//4}Q{n%4+1}'
        if quarter(end)>=effective:
            raise ValueError('选参日期越界')
        steps.append(dict(train_end=end,effective=effective,config=asdict(config),
                          eligible=sum(s['eligible'] for s in stats.values()),metrics=stats.get(config)))
    return steps,stats


def rollout(rows,steps):
    schedule = {s['effective']:Setting(**s['config']) for s in steps}
    return [BASE if r['day']<'2024' else schedule[min(quarter(r['day']),'2026Q1')] for r in rows]


def check_off(source,reference,offset=0):
    """关闭四项增强后，逐笔还原旧回放的现金、费用、成交和挂单。"""
    out = source.run([BASE]*len(source.rows),offset=offset)
    for k in ('curve','holdings','summary','rebalance','annual'):
        if out[k]!=reference[k]:
            raise ValueError('关闭增强后基准不一致 '+k)
    for x,y in zip(out['trades'],reference['trades'],strict=True):
        if any(x[k]!=v for k,v in y.items()) or x['extended']:
            raise ValueError('基准平仓不一致')


def tune(root=ROOT,min_gain=0.):
    past,digest = previous()
    source = Panel(2025,past,min_gain)
    before = source.baseline()
    if source.rows[-1]['day']!='2025-12-31':
        raise ValueError('训练截止日异常')
    trials = {}
    for i,c in enumerate(GRID,1):
        use = [c]*len(source.rows)
        trials[c] = {name:trace(source.run(use,audit=False,cost=cost))
                     for name,cost in [('main',.2),('stress',.5)]}
        if i%9==0:
            print('开发期完成',i,'/',len(GRID),flush=True)
    steps,stats = fit(trials)
    check_off(source,before)
    after = source.run(rollout(source.rows,steps))
    winner = Setting(**steps[-1]['config'])
    if winner!=BASE and trace(source.run([winner]*len(source.rows)))!=trials[winner]['main']:
        raise ValueError('快速账户和复核账户不一致')
    lock = dict(source=digest,min_gain=min_gain,features=source.info,steps=steps,base=trace(before),dev=trace(after),
                trials=[dict(config=asdict(c),metrics=stats[c],**s) for c,s in trials.items()])
    store(root/'frozen.json.gz',lock)
    print('锁定',steps[-1],flush=True)
    print('2023–2025 逐季',before['summary']['account_return'],after['summary']['account_return'],flush=True)


def controls(source,plans,offset):
    # 保持每个决策时点已选的参数，拆开重排、延持和跟踪三种影响，不参与选参。
    results,annual = {},{}
    for name,rank,extend,trail in [('排序',True,False,False),('延持',False,True,False),
                                   ('跟踪',False,False,True),('延持与跟踪',False,True,True),
                                   ('排序与跟踪',True,False,True)]:
        choices = [Setting(c.ranking if rank else BASE.ranking,c.extension if extend else 0,
                           c.trail if trail else 0.) for c in plans]
        ledger = source.run(choices,offset=offset)
        results[name] = ledger['summary']
        annual[name] = ledger['annual']
        if name=='排序':
            ranked = ledger
    return results,ranked,annual


def attribution(ranked,full):
    """按买入日与代码配对，单列成交集合变化。相同买点也可能因可用现金不同而股数不同。"""
    def index(ledger):
        rows = ledger['trades']+ledger['holdings']
        keyed = {(r['buy'],r['code']):r for r in rows}
        if len(keyed)!=len(rows):
            raise ValueError('相同买点存在重复交易')
        return keyed
    a,b = index(ranked),index(full)
    rows = []
    for key in sorted(a.keys()|b.keys()):
        x,y = a.get(key,{}),b.get(key,{})
        group = '共同买入' if x and y else ('仅重排买入' if x else '仅全开买入')
        rows.append(dict(buy=key[0],code=key[1],group=group,
                         rank_sell=x.get('sell'),rank_qty=x.get('qty'),rank_pnl=x.get('pnl',0.),
                         full_sell=y.get('sell'),full_qty=y.get('qty'),full_pnl=y.get('pnl',0.)))
    delta = full['summary']['end_value']-ranked['summary']['end_value']
    if abs(sum(r['full_pnl']-r['rank_pnl'] for r in rows)-delta)>.011:
        raise ValueError('按买点拆分的损益与账户差额不符')
    return rows


def evaluate(lock,root=ROOT):
    past,digest = previous()
    trials = {Setting(**s['config']):s for s in lock['trials']}
    if digest!=lock['source'] or fit(trials)[0]!=lock['steps']:
        raise ValueError('开发期记录变化')
    source = Panel(2026,past,lock.get('min_gain',0.))
    if source.info[:-242]!=lock['features']:
        raise ValueError('追加行情改变了历史龙头因子')
    baseline = load(PRIOR/'market_check.json.gz')['cases']['大盘过滤']
    plans = rollout(source.rows,lock['steps'])
    accounts,stress,paired_stats,parts,matched,annual = {},{},{},{},{},{}
    j = len(plans)-242
    for key,offset in [('carry',0),('test',j)]:
        b = source.baseline(offset)
        if b!=baseline[key]:
            raise ValueError('已验证基准无法重现 '+key)
        check_off(source,b,offset)
        a = source.run(plans,offset=offset)
        if not offset and (trace(a)[:12]!=lock['dev'] or trace(b)[:12]!=lock['base']):
            raise ValueError('开发期账户发生变化')
        accounts[key] = dict(base=b,opt=a)
        stress[key] = dict(base=source.baseline(offset,.5)['summary'],
                           opt=source.run(plans,offset=offset,cost=.5)['summary'])
        paired_stats[key] = paired(b,a)
        parts[key],ranked,annual[key] = controls(source,plans,offset)
        matched[key] = attribution(ranked,a)
        print(key,[(x['summary']['account_return'],x['summary']['max_dd']) for x in (b,a)],flush=True)
    starts = []
    for i in range(j,j+15):
        b = source.baseline(i)['summary']
        a = source.run(plans,offset=i)['summary']
        starts.append(dict(day=source.rows[i]['day'],base=b['account_return'],opt=a['account_return']))
    data = dict(**accounts,steps=lock['steps'],min_gain=source.min_gain,days=source.days(plans,accounts['carry']['opt']),
                selected=plans[-1].label(),paired=paired_stats,stress=stress,parts=parts,
                starts=starts,training=source.training,matched=matched,parts_annual=annual)
    store(root/'review.json.gz',data)
    return data


def rank_control():
    """复现高盈利门槛研究中已有的排序对照，导出全量逐日记录，不另行选参。"""
    lock = load(STRICT/'frozen.json.gz')
    parent = load(STRICT/'review.json.gz')
    past,digest = previous()
    if (lock['source']!=digest or lock['steps']!=parent['steps'] or lock['min_gain']!=.10
            or fit({Setting(**s['config']):s for s in lock['trials']})[0]!=lock['steps']):
        raise ValueError('排序对照与探索组来源不符')
    source = Panel(2026,past)
    if source.info[:-242]!=lock['features']:
        raise ValueError('拆分对照时龙头因子发生变化')
    plans = [Setting(c.ranking,0,0.) for c in rollout(source.rows,lock['steps'])]
    j = len(plans)-242
    data = dict(steps=lock['steps'],training=source.training,rank_only=True,
                selected='仅排序探索 · '+plans[-1].ranking+' · 原到期日退出',stress={},paired={},starts=[])
    for k,offset in [('carry',0),('test',j)]:
        a = source.run(plans,offset=offset)
        b = source.baseline(offset)
        if (b!=parent[k]['base'] or a['summary']!=parent['parts'][k]['排序']
                or a['annual']!=parent['parts_annual'][k]['排序']):
            raise ValueError('无法复现已记录的排序对照')
        data[k] = dict(base=b,opt=a)
        data['stress'][k] = dict(base=parent['stress'][k]['base'],
                                 opt=source.run(plans,offset=offset,cost=.5)['summary'])
        data['paired'][k] = paired(b,a)
    data['days'] = source.days(plans,data['carry']['opt'])
    for d in data['days']:
        d['policy'] = d['policy'].split(' · ')[0]+' · 原到期日退出'
    for i,r in enumerate(parent['starts'],j):
        if r['day']!=source.rows[i]['day']:
            raise ValueError('启动日错位')
        data['starts'].append(dict(r,opt=source.run(plans,offset=i)['summary']['account_return']))
    store(RANK_ONLY/'review.json.gz',data)
    return data


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',choices=('tune','test','report','all','rank'))
    parser.add_argument('--strict',action='store_true',help='另存扣费后盈利超过 10% 才延持的探索性复测')
    args = parser.parse_args()
    stage = args.stage
    root,gain = (STRICT,.10) if args.strict else (ROOT,0.)
    if stage=='rank':
        data = rank_control()
        from scripts.leader_report import rank_export
        rank_export(RANK_ONLY,data)
    elif stage in ('tune','all'):
        tune(root,gain)
    if stage not in ('tune','rank'):
        frozen = load(root/'frozen.json.gz')
        if frozen.get('min_gain',0.)!=gain:
            raise ValueError('延持收益门槛与锁定记录不符')
        data = load(root/'review.json.gz') if stage=='report' else evaluate(frozen,root)
        from scripts.leader_report import export
        export(root,data,frozen)
