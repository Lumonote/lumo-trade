"""锁参后独立复算。更改第一天及筛选后的提交顺序，不将其结果反馈到训练。"""
from __future__ import annotations

from random import Random
from statistics import median

from analysis.rotation_signals import shortlist, snapshot
from scripts.backfill_reversal import load, store
from scripts.rotation_inputs import ROOT, panel
from scripts.rotation_review import build_frames, decisions, replay, validate
from scripts.validate_reversal import _csv


def staggered(p,rows,lock):
    """在已看过的行情上做执行归因，模型、持有期、风控和排序均不重新选择。"""
    plans = decisions(rows,lock['steps'])
    frames = build_frames(p,rows)
    carry = replay(frames,rows,plans,stagger=True)
    delayed = []
    for i in range(plans[-1].period):
        offset = len(rows)-242+i
        report = replay(frames[offset:],rows[offset:],plans[offset:],stagger=True)
        if not i:
            test = report
        delayed.append(report['summary']['account_return'])
    store(ROOT/'staggered.json.gz',dict(carry=carry,test=test,delayed=delayed,
                                        steps=lock['steps'],inputs=lock['inputs']))
    print('分批建仓',carry['summary']['account_return'],test['summary']['account_return'],
          median(delayed),sum(v>0 for v in delayed),flush=True)


def checks():
    lock = load(ROOT/'frozen.json.gz')
    validate(lock)
    p = panel(2026)
    ranked = shortlist(p)
    if ranked['rows'][:-242]!=lock['ranking']['rows']:
        raise ValueError('开发名单变化')
    staggered(p,ranked['rows'],lock)
    rows = ranked['rows'][-242:]
    plans = decisions(rows,lock['steps'])
    frames = build_frames(p,rows)
    cols = ('n','win_rate','account_return','max_dd','capital_utilization','end_value')
    delay = []
    for i in range(plans[0].period):
        rpt = replay(frames[i:],rows[i:],plans[i:])
        if not i:
            original = rpt
        delay.append([i,rows[i]['day'],*[rpt['summary'][k] for k in cols]])
    ref = load(ROOT/'review.json.gz')['test']['opt']
    if original['curve']!=ref['curve'] or original['trades']!=ref['trades']:
        raise ValueError('独立复算净值或平仓记录不一致')
    held = [t[4] for t in delay]
    print('延迟启动',min(held),median(held),max(held),sum(x>0 for x in held),flush=True)
    _csv(ROOT/'启动日检验.csv','延后交易日 首个信号日 平仓笔数 胜率 收益率 最大回撤 平均仓位 期末权益元',delay)
    # 同日合格股均匀抽取十二只，不借助模型分数。保持持有期和市场开关不变。
    universe = [[p['symbols'][j] for j in snapshot(p,t)[0]] for t in range(len(p['days'])-242,len(p['days']))]
    random_rows = []
    for seed in range(100):
        rng = Random(seed)
        trial = [dict(r,picks={plan.style:rng.sample(stocks,12)})
                 for r,stocks,plan in zip(rows,universe,plans,strict=True)]
        s = replay(frames,trial,plans)['summary']
        random_rows.append([seed,*[s[k] for k in cols]])
        if seed%10==9:
            for frame in frames:
                frame['quotes'].clear()
    _csv(ROOT/'同池随机抽取.csv','随机种子 平仓笔数 胜率 收益率 最大回撤 平均仓位 期末权益元',random_rows)
    random_returns = [r[3] for r in random_rows]
    print('同池随机抽取',median(random_returns),sum(v<held[0] for v in random_returns),flush=True)


if __name__=='__main__':
    checks()
