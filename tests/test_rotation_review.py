"""逐季选参、时间隔离及增大仓位后的成交校验。"""
from datetime import date, timedelta

import numpy as np
import pytest

from analysis.portfolio_execution import Expiry, run
from analysis.rotation_signals import STYLES, score, snapshot
from analysis.screener_portfolio import Quote
from scripts.compound_forward import forward
from scripts.rotation_market import breakdown, trend
from scripts.rotation_review import GRID, INITIAL, SIZING, Plan, decisions, schedule, select
from scripts.validate_reversal import CAPITAL, LEG, RULES


def test_15_day_cost_and_sizing_are_audited_against_original_engine():
    days = [date(2023,1,3)+timedelta(days=i) for i in range(31)]
    days = [d.isoformat() for d in days if d.weekday()<5]
    frames = []
    for t,day in enumerate(days):
        symbols = 'abcdefg'
        quotes = {c:Quote(c,10,0,10,11,9,0,0,True,industry=c,volume=0 if t==16 else 500,
                          returns=(.1,-.1)*10) for c in symbols}
        frames.append(dict(day=day,signals=[dict.fromkeys(symbols,'buy') if t==0 else {}],
                           available=[True],regime='neutral',index=100,quotes=quotes))
    report = forward(frames,[15]*len(frames),sizing=SIZING,cost=.5)
    expected = run(frames,[dict(LEG,period=15)],dict(RULES,**SIZING,max_positions=5),CAPITAL,
                   .5,expiry=Expiry('close'),risk_period=5)
    assert report['trades']==expected['trades']
    assert report['trades'][0]['sell']==days[17]
    assert report['trades'][0]['buy']==days[1]
    assert report['trades'][0]['qty']==1700
    assert report['summary']['fees']==expected['summary']['fees']
    with pytest.raises(ValueError,match='仅允许'):
        forward(frames,[15]*len(frames),sizing={'max_positions':8})


def _path(r):
    return [dict(end=f'{2023+i//4}-{3*(i%4+1):02}-28',nav=(1+r)**(i+1),dd=-.1,n=12)
            for i in range(12)]


def test_refit_uses_only_available_quarters_and_freezes_2026():
    assert len(GRID)==48
    preferred = Plan('trend',5,True)
    trials = {c:dict(main=_path(-.01),stress=_path(-.02)) for c in GRID}
    assert select(trials,4)[0]==INITIAL
    trials[preferred] = dict(main=_path(.1),stress=_path(.08))
    before = select(trials,4)
    assert before[0]==preferred
    trials[preferred]['main'][4:] = _path(-.05)[4:]
    assert select(trials,4)==before
    steps,_ = schedule(trials)
    rows = [dict(day=d) for d in ('2023-12-29','2024-01-02','2026-01-05','2026-12-31')]
    assert decisions(rows,steps)==[INITIAL,preferred,INITIAL,INITIAL]
    assert all(s['train_end']<'2026' for s in steps)


def test_feature_mask_ignores_future_and_excludes_untradeable_symbols():
    rng = np.random.default_rng(20)
    n = 621
    rets = rng.normal(0,.01,size=(75,n))
    prices = 15*np.cumprod(1+rets,axis=0)
    p = dict(close=prices,returns=rets,flow=rets*1500,amount=np.full_like(prices,5000.),
             industry=np.ones_like(prices),allowed=np.ones_like(prices),high=prices*1.01,
             low=prices*.99,upper=prices*1.09,lower=prices*.91,open=prices/(1+rets))
    p['allowed'][60,0] = 0
    p['upper'][60,1] = prices[60,1]
    p['flow'][59,2] = np.nan
    p['returns'][5,3] = np.nan
    idx,features,breadth = snapshot(p,60)
    assert idx[0]==4 and features.shape==(n-4,16)
    assert 0<=breadth<=1 and features.min()>=0 and features.max()<=1
    for array in p.values():
        array[61:] = np.nan
    assert np.array_equal(snapshot(p,60)[1],features)
    scores = score(features,np.full(len(idx),np.nan),breadth)
    assert scores.keys()==STYLES.keys()
    assert all(np.isfinite(x).all() for x in scores.values())


def test_market_state_precedes_return_and_reconciles_after_switch():
    levels = [10.]*60+[8.,11.,12.]
    assert trend(levels)[-4:]==[True,False,True,True]
    assert trend(levels[:-2])==trend(levels)[:-2]
    ledger = dict(curve=[dict(nav=x,exposure=1.) for x in (1.02,.98,1.01)])
    result = breakdown(ledger,levels)
    above,below = result['rows']
    assert above['days']==2 and below['days']==1
    assert below['net']==pytest.approx(.98/1.02-1)
    assert below['market']==pytest.approx(11/8-1)
    assert (1+above['net'])*(1+below['net'])==pytest.approx(1.01)


def test_stagger_waits_for_next_slot_without_reserving_future_money():
    quotes = {s:Quote(s,10,0,10,11,9,0,0,True,industry=s,volume=100) for s in 'abcdef'}
    frames = [dict(day=f'2024-03-{i:02}',quotes=quotes,signals=[dict.fromkeys(quotes,'pick')],
                   available=[True],index=100,regime='neutral') for i in range(1,16)]
    report = forward(frames,[15]*len(frames),sizing=SIZING,stagger=True)
    assert [h['buy'] for h in report['holdings']]==[frames[i]['day'] for i in (1,4,7,10,13)]
    assert report['summary']['max_positions']==5 and min(p['cash'] for p in report['curve'])>0
