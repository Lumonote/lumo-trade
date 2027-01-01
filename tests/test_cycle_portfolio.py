"""市场权重、信号次序、观察名单和下一年隔离。"""
import datetime as dt
from copy import deepcopy

import pytest

from analysis.cycle_portfolio import STYLES, layout, ranked, signals, stability, watchlist
from analysis.screener_portfolio import Quote
from scripts.cycle_inputs import advance, net_amount, quote
from scripts.portfolio_cycles import fit, simulate
from scripts.validate_reversal import CAPITAL, RULES


def frame(i=0, market='neutral'):
    codes = [f'{i:06d}' for i in range(1,10)]
    quotes = {c:Quote(c,10,0,10,11,9,10,1,True,volume=90000,open=10,industry=c,theme=c,
                     returns=[0.]*20) for c in codes}
    scores = {style:{k:float(j) for j,k in enumerate(codes)} for style in STYLES}
    result = dict(day=(dt.date(2024,1,1)+dt.timedelta(days=i)).isoformat(),index=100.,regime=market,
                  quotes=quotes,signals=[dict.fromkeys(codes,'原榜')],available=[True],picks=scores,
                  universe=5000,feedback_ok=True,feedback_return=.01)
    result['ranked'] = {style:ranked(result,style) for style in STYLES}
    return result


def view(f,plan):
    legs,policy = layout(plan,RULES)
    return watchlist(signals(f,plan,legs),plan,legs,policy,CAPITAL)


def test_universe_ranking_gate_and_preview_use_same_order():
    f = frame()
    snapshot = deepcopy(f)
    original,_ = view(f,'base')
    ranked_view,_ = view(f,'rank')
    assert original[0]['code']=='000001' and original[0]['score'] is None
    assert ranked_view[0]['code']=='000009' and ranked_view[0]['score']==8
    assert f==snapshot
    f['feedback_ok'] = False
    assert not view(f,'rank')[0] and not view(f,'base')[0]
    assert view(f,'mix')[0]
    assert not view(frame(market='halt'),'adapt')[0]


def test_risk_adjustment_and_duplicate_holdings_across_strategies():
    bull, description = view(frame(market='risk_on'),'adapt')
    bear,_ = view(frame(market='risk_off'),'adapt')
    assert bull[0]['style']=='龙头回调' and '龙头回调' in description
    assert bear[0]['style']=='低波动稳健'
    assert len({s['code'] for s in bull})==len(bull)==5
    assert all(o['style']!='龙头回调' for o in bear)
    assert not view(dict(frame(),available=[False]),'adapt')[0]


def test_reversal_tied_and_missing_ranks():
    f = frame()
    f['picks']['reversal'] = {'000001':None,'000003':55.,'000002':55.}
    assert list(ranked(f,'reversal'))==['000003','000002','000001']


def test_ten_day_signal_and_no_future_in_preview():
    data = [frame(i) for i in range(16)]
    preview = [dict(day=f['day'],plans={}) for f in data]
    short = simulate(data[:3],'adapt',preview=preview[:3])
    first = deepcopy(preview[:3])
    result = simulate(data,'adapt',preview=preview)
    assert result['curve'][:3]==short['curve'] and first==preview[:3]
    assert result['summary']['max_positions']==5
    assert {t['buy'] for t in result['trades']}=={data[1]['day']}
    assert {t['sell'] for t in result['trades']}=={data[11]['day']}
    assert {t['code'] for t in result['trades']}=={r['code'] for r in preview[0]['plans']['adapt']['candidates']}
    assert simulate(data,'mix',coverage=5001)['summary']['n']==0


def test_training_has_no_access_to_testing_and_uses_fixed_tie_order():
    train = [frame(i) for i in range(16)]
    selected,trials = fit(train)
    assert selected=='low_vol' and sum(t['chosen'] for t in trials)==1
    assert all(t['summary']['n']==5 for t in trials)
    with pytest.raises(ValueError):
        layout('rolling',RULES)


def test_stability_is_cutoff_safe_and_cash_not_positive():
    def row(plan,y,r,n):
        s = dict(n=n,wins=n//2,account_return=r,max_dd=min(r,0),capital_utilization=.2 if n else 0)
        return dict(year=str(y),plan=plan,report={'summary':s})
    rows = [row('cash',y,0,0) for y in range(2023,2026)]
    rows.extend(row('trade',y,.02 if y!=2024 else -.03,50) for y in range(2023,2026))
    original = stability(rows,2025)
    assert original[0]['plan']=='trade' and original[0]['positive']==2
    assert original[1]['win_rate'] is None and original[1]['positive']==0
    assert original==stability(rows+[row('trade',2026,-.99,150)],2025)
    with pytest.raises(ValueError):
        stability(rows[:-1],2025)


def test_reference_adjustment_and_suspension_break_history():
    bar = dict(close=5,pre_close=5,vol=200,pct_chg=0)
    first = advance({'X':(10,(.02,))},{'X':bar})
    assert first['X'][1]==(.02,0)
    assert not advance(first,{'X':dict(bar,vol=0)})
    q = quote('000001.SZ',bar,{}, {},(.02,0),'','行业','股票','dc')
    assert q.reference==5 and q.lower==4.5 and q.upper==5.5
    assert net_amount('proxy',{}) is None
    assert net_amount('dc',{'net_amount':12})==12
    assert net_amount('proxy',dict(buy_lg_amount=4,sell_lg_amount=1,buy_elg_amount=3,sell_elg_amount=2))==4
