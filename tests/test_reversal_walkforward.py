"""滚动回测的信号可见性、训练边界、机会名单与账户一致性。"""
from copy import deepcopy
from datetime import date, timedelta

import pytest

from analysis.reversal_rules import Rules, annotate, apply_rules, early_exit, evidence, opportunities
from analysis.screener_portfolio import Quote
from scripts.reversal_walkforward import backtest, feedback_frames, fold, monitor_curve
from scripts.reversal_walkforward_report import combined, scaled_return


def frame(i=0):
    quotes = {k:Quote('样本',10,1,10,11,9,100,5,True,open=9.8,volume=60000,
                      returns=[1.]*20,streak=2) for k in 'abc'}
    quotes['a'].streak = 1
    quotes['c'].net = 0
    return dict(day=(date(2024,1,2)+timedelta(days=i)).isoformat(),index=100+i,
                regime='neutral',available=[True],quotes=quotes,signals=[dict.fromkeys(quotes,'信号')],
                peers={k:['行业',1.,150.,.9] for k in quotes})


@pytest.mark.parametrize('params',[(0,0,1),(1,3,2),(3,1,2),(True,0,2)])
def test_invalid_configuration(params):
    with pytest.raises(ValueError):
        Rules(*params)


def test_rank_matches_opportunities_and_preserves_order_and_inputs():
    f = frame()
    saved = deepcopy(f)
    first, = annotate([f], [99]*20)
    assert first == annotate([f,frame(1)], [99]*20)[0]
    rule = Rules(2,1,3)
    ranked = apply_rules(first,rule)
    assert list(ranked['signals'][0]) == ['b','a']
    picks = opportunities(first,rule,6,'2023-12-29')
    assert [c['code'] for c in picks['candidates'] if c['status']=='入选'] == ['b','a']
    assert [c['original_rank'] for c in picks['candidates']] == [2,3,1]
    assert picks['qualified']==2 and picks['candidates'][1]['status']=='质量过滤'
    assert f==saved and apply_rules(first,Rules())['signals']==f['signals']
    first['available'] = [False]
    assert not opportunities(first,rule,6,'2023-12-29')['market_ok']
    assert not apply_rules(first,rule)['signals'][0]


def test_missing_fields_never_award_points():
    q = frame()['quotes']['b']
    q.returns[1] = None
    q.streak = None
    q.volume = float('inf')
    assert evidence(q,None)==evidence(q,['行业',1,1,None])==[]


def test_compounded_return_and_exact_thresholds():
    q = frame()['quotes']['b']
    q.returns = [0.]*18+[10,-9.5]
    q.volume = 50000
    assert evidence(q,None)==['成交量≥5万手','连续净流入≥2日']


def test_confirmed_industry_requires_two_weak_closes_after_entry_and_loss():
    f = dict(frame(),exit_level=2)
    f['peers']['a'] = ['行业',-.1,-1,.49]
    assert early_exit(f,'a',1,.01,.01)=='行业转弱'
    f['previous_weak'] = set()
    assert early_exit(f,'a',2,-.01,0)==''
    f['previous_weak'].add('a')
    assert early_exit(f,'a',1,-.01,0)==early_exit(f,'a',2,0,0)==''
    assert early_exit(f,'a',2,-.01,0)=='行业转弱'
    assert early_exit(f,'a',2,-.07,0)=='反转止损'
    assert early_exit(f,'a',2,.03,.08)=='移动止盈'
    f['peers'].clear()
    assert early_exit(f,'a',2,-.01,0)==''


@pytest.mark.parametrize('period,exit_price',[(6,9.8),(10,10)])
def test_trigger_submits_next_session_sale_at_requested_price(period,exit_price):
    data = [frame(i) for i in range(5)]
    for i,f in enumerate(data):
        f['signals'] = [{'a':'信号'} if i==0 else {}]
    data[2]['peers']['a'] = ['行业',-1,-1,.4]
    frames = [apply_rules(f,Rules(1,1,2)) for f in annotate(data,[99]*20)]
    r = backtest(frames,period)
    t, = r['trades']
    assert t['trigger_day']==frames[2]['day'] and t['sell']==frames[3]['day']
    assert t['exit']==exit_price and t['exit_reason']=='行业转弱'
    assert r['curve'][:3]==backtest(frames[:3],period)['curve']


def test_single_previous_calendar_year_only():
    data = [dict(day=f'{y}-{m:02d}-{i:02d}') for y in range(2020,2024)
            for m in range(1,13) for i in range(1,21)]
    train,test = fold(data,2022)
    assert train==data[240:480] and test==data[480:720]
    with pytest.raises(ValueError):
        fold(data[270:],2022)
    with pytest.raises(ValueError):
        fold(data[:245]+data[244:],2022)


def test_observer_restarts_at_training_boundary_and_uses_only_known_nav():
    data = [frame(i) for i in range(124)]
    data[122]['regime'] = 'halt'
    training = [dict(day=f['day'],nav=1.) for f in data[:120]]
    training[-1]['nav'] = .8
    testing = [dict(day=f['day'],nav=n) for f,n in zip(data[120:],[1,1.3,1.4,1.2])]
    curve = monitor_curve(training,testing)
    assert curve[120]['nav']==.8 and curve[121]['nav']==pytest.approx(1.04)
    frames = list(feedback_frames(data,curve))
    assert [f['feedback_ok'] for f in frames[-5:]] == [False,False,True,False,False]
    assert frames[121]['signals']==data[121]['signals'] and frames[122]['signals']==[{}]
    assert list(feedback_frames(data[:122],curve[:122]))==frames[:122]
    with pytest.raises(ValueError):
        monitor_curve(training,training)
    with pytest.raises(ValueError):
        list(feedback_frames(data,curve[:-1]))


def test_scaling_is_daily_and_candidate_average_weights_completed_trades():
    base = dict(curve=[{'nav':1.2},{'nav':.96}],summary={'capital_utilization':.4})
    test = dict(summary={'capital_utilization':.2})
    assert scaled_return(base,test)==pytest.approx(-.01)
    rows = [{'candidates':{'after':dict(n=n,wins=win,mean=r)}}
            for n,win,r in [(0,0,None),(1,1,.1),(3,0,-.05)]]
    assert combined({'years':rows},'after')==pytest.approx([4,.25,-.0125])
