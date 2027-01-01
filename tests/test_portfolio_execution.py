"""真实资金组合与模拟跟单共用规则的离线测试。"""
import datetime as dt
import json

import pytest

from analysis.portfolio_execution import (
    buy_lot, health_state, run, shadow_step, stop_reason, transaction_fees,
)
from analysis.portfolio_policy import normalize
from analysis.screener_portfolio import Quote


LEGS = [dict(name='样本', weight=100, period=2)]
FREE = normalize(dict(min_fee=0, stamp_tax=0, slippage=0, stock_cap=10, risk_pct=0))


def quote(close=10, ref=10, op=None, volume=1000):
    return Quote('样本', close, (close/ref-1)*100, ref, ref*1.1, ref*.9, 10, 1, True,
                 open=op if op is not None else close, volume=volume, industry='银行', theme='蓝筹')


def frame(t, quotes, *signals, index=100., available=None):
    date = dt.date(2026, 1, 1) + dt.timedelta(days=t)
    return dict(day=date.isoformat(), quotes=quotes, signals=list(signals or ({},)),
                regime='neutral', available=available if available is not None else [True]*max(1, len(signals)),
                index=index)


def test_commission_stamp_slippage_and_whole_lots():
    cfg = normalize(dict(slippage=.05, impact=.01))
    assert transaction_fees(1000, 'buy', cfg, .2) == 5.6
    assert transaction_fees(1000, 'sell', cfg, .2) == 6.1
    assert transaction_fees(10000, 'sell', cfg, .2) == 18.5
    assert buy_lot(1005.59, 10, cfg, .2) == (0, 0.)
    assert buy_lot(1005.60, 10, cfg, .2) == (100, 5.60)
    assert buy_lot(10000, 10, cfg, .2) == (900, 12.15)
    assert buy_lot(10000, 10, FREE, 0) == (1000, 0.)
    assert buy_lot(0, None, FREE, .2) == (0, 0.)


def test_cash_and_trade_accounting_and_end_of_sample():
    frames = [frame(0, {'a':quote()}, {'a':'入选'}), frame(1, {'a':quote()}),
              frame(2, {'a':quote(10.5)}, index=102), frame(3, {'a':quote(10.5,10.5)})]
    cfg = normalize()
    report = run(frames, LEGS, cfg, 100000, .2)
    assert len(report['trades']) == 1
    trade = report['trades'][0]
    assert (trade['qty'], trade['sell'], trade['exit_reason']) == (900, '2026-01-04', '到期')
    assert trade['fees'] == pytest.approx(11.25+16.54)
    assert trade['pnl'] == pytest.approx(450-trade['fees'])
    assert trade['net'] == pytest.approx(trade['pnl']/9011.25)
    assert report['summary']['end_value'] == pytest.approx(100000+trade['pnl'])
    # 末日自前日浮盈高点回撤卖出费用，大于首日买入费用的回撤。
    assert report['summary']['max_dd'] == pytest.approx(-16.54/100438.75)
    assert report['curve'][2]['matched'] == pytest.approx(1+.02*9000/99988.75)
    assert report['curve'][2]['pool'] == pytest.approx(1.05)
    for end in range(1, len(frames)):
        partial = run(frames[:end], LEGS, cfg, 100000, .2)
        assert partial['curve'] == report['curve'][:end]
        assert partial['summary']['n'] == 0
        if end == 1:
            assert partial['summary']['frozen'] == 10000
            assert partial['rebalance'][0]['action'] == 'buy'
        else:
            assert partial['holdings'][0]['qty'] == 900
            assert partial['summary']['pending'] == 1
        if end == 3:
            assert partial['rebalance'][0]['action'] == 'sell'
            assert partial['summary']['unrealized_pnl'] == pytest.approx(438.75)
    json.dumps(report, allow_nan=False)


def test_expiry_open_timing_and_no_intraday_lookahead():
    frames = [frame(0, {'a':quote()}, {'a':'入选'}),
              frame(1, {'a':quote(11, op=10)}),
              frame(2, {'a':quote(11,11)}),
              frame(3, {'a':quote(11,11)}),
              frame(4, {'a':quote(10,11,op=11.5)})]
    result = run(frames, LEGS, dict(FREE,price_type='open'), 100000, 0)
    trade = result['trades'][0]
    assert trade['entry'] == 10 and trade['exit'] == 11.5
    assert result['curve'][1]['nav'] == pytest.approx(1.01)
    assert trade['sell'] == '2026-01-05' and trade['net'] == .15
    assert result['summary']['account_return'] == pytest.approx(.015)
    close = run(frames, LEGS, FREE, 100000, 0)
    assert close['summary']['n'] == 0
    assert close['summary']['counts']['limit_up'] == 1


def test_missing_suspended_limit_down_and_ex_rights():
    frames = [frame(0, {'a':quote()}, {'a':'入选'}), frame(1, {'a':quote()}),
              frame(2, {'a':quote(5,5)}), frame(3, {}, index=None),
              frame(4, {'a':quote(4.5,5)}), frame(5, {'a':quote(4.5,4.5,volume=0)}),
              frame(6, {'a':quote(4.8,4.5)})]
    r = run(frames, LEGS, FREE, 100000, 0)
    assert [p['nav'] for p in r['curve']] == pytest.approx([1,1,1,1,.99,.99,.996])
    assert r['trades'][0]['net'] == -.04
    assert r['trades'][0]['delayed'] == 3
    assert r['summary']['counts']['exit_blocked'] == 3
    assert r['summary']['matched_return'] is None


def test_exit_trigger_uses_next_open_and_survives_limit_down():
    assert stop_reason(.1, .1, 0, dict(FREE,take_profit=10)) == '止盈'
    assert stop_reason(.02, .1, 0, dict(FREE,trailing=6)) == '移动止盈'
    assert stop_reason(-.05, 0, .025, dict(FREE,atr_stop=2)) == 'ATR止损'
    frames = [frame(0, {'a':quote()}, {'a':'A'}), frame(1, {'a':quote()}),
              frame(2, {'a':quote(9.5)}), frame(3, {'a':quote(9,9.5,op=8.55)}),
              frame(4, {'a':quote(9.4,9,op=9.1)})]
    r = run(frames, LEGS, dict(FREE,stop_loss=5), 100000, 0)
    trade = r['trades'][0]
    assert (trade['exit_reason'], trade['exit'], trade['delayed']) == ('止损',9.1,1)
    assert trade['net'] == pytest.approx(-.09)


def test_cross_leg_ownership_budget_and_attribution():
    legs = [dict(name='一', weight=70, period=2), dict(name='二',weight=30,period=3)]
    quotes = {'a':quote(), 'b':quote(20,20)}
    frames = [frame(0, quotes, {'a':'A'}, {'a':'重叠','b':'B'}),
              frame(1, quotes, {},{}), frame(2, quotes, {},{}),
              frame(3, {'a':quote(10.5),'b':quote(19,20)}, {},{}),
              frame(4, {'b':quote(19,19)}, {},{})]
    r = run(frames, legs, dict(FREE,cash_pct=0,industry_cap=100,theme_cap=100,stock_cap=100), 100000, 0)
    assert r['summary']['max_positions'] == 2
    assert r['summary']['counts']['overlap'] == 1
    assert r['summary']['win_rate'] == .5
    assert r['summary']['weighted_win_rate'] == pytest.approx(.7)
    assert r['summary']['profit_factor'] == pytest.approx(7/3)
    assert r['summary']['account_return'] == pytest.approx(.02)
    assert [s['pnl'] for s in r['branches']] == pytest.approx([3500,-1500])
    assert [x['sell'] for x in r['trades']] == ['2026-01-05','2026-01-04']
    assert [s['target_weight'] for s in r['branches']] == pytest.approx([.7,.3])
    assert [s['delta_amount'] for s in r['branches']] == pytest.approx([71400,30600])
    for point in r['curve']:
        assert sum(point['contributions']) == pytest.approx(point['nav']-1)


def test_failed_entry_not_backfilled_and_missing_day_separate_from_cash():
    q = {'a':quote(9.9), 'b':quote()}
    frames = [frame(0, q, {'a':'A','b':'B'}), frame(1, {'a':quote(10.2),'b':quote()}),
              frame(2, q, {'a':'A'}, available=[False]), frame(3, q)]
    r = run(frames, LEGS, dict(FREE,daily_limit=1), 10000, 0)
    assert r['summary']['n'] == 0
    assert r['summary']['counts']['below_lot'] == 1
    assert r['summary']['counts']['daily_limit'] == 1
    assert r['summary']['missing_days'] == 1
    assert r['branches'][0]['available_days'] == 3


def test_shadow_health_can_recover_while_real_account_paused():
    assert health_state([]) == 'testing'
    assert health_state([-.001]*10) == 'watch'
    policy = dict(FREE,health_gate=True)
    frames = []
    for i in range(35):
        x = 4*i
        delta = -.04 if i < 12 else .04
        frames += [frame(x, {'a':quote()}, {'a':'A'}), frame(x+1, {'a':quote()}),
                   frame(x+2, {'a':quote()}), frame(x+3, {'a':quote(10*(1+delta))})]
    r = run(frames, LEGS, policy, 100000, 0)
    assert r['summary']['counts']['health_gate'] > 0
    assert r['branches'][0]['health'] == 'active'
    assert r['trades'][0]['sell'] == frames[-1]['day']
    snapshot = None
    for f, point in zip(frames, r['curve']):
        states, snapshot = shadow_step(f, LEGS, policy, 100000, 0, snapshot)
        assert states == point['health']
        snapshot = json.loads(json.dumps(snapshot))
        assert shadow_step(f, LEGS, policy, 100000, 0, snapshot) == (states,snapshot)
    assert len(snapshot['books'][0]['closed']) == 20


@pytest.mark.parametrize('volume', [None, 0, -1, float('nan')])
def test_missing_volume_cannot_fill_buy(volume):
    frames = [frame(0, {'a':quote()}, {'a':'A'}), frame(1, {'a':quote(volume=volume)})]
    r = run(frames, LEGS, FREE, 100000, 0)
    assert r['summary']['counts']['suspended'] == 1
    assert not r['holdings'] and r['summary']['cash'] == 100000


def test_fast_mode_does_not_count_profitable_unclosed_position_as_a_win():
    frames = [frame(0, {'a':quote()}, {'a':'A'}), frame(1, {'a':quote()}),
              frame(2, {'a':quote(10.5)})]
    r = run(frames, LEGS, FREE, 100000, 0, details=False)
    s = r['summary']
    assert s['n'] == s['wins'] == 0
    assert s['win_rate'] is None and s['pending'] == 1
    assert s['account_return'] == pytest.approx(.005)
    assert s['max_dd'] == 0
    assert s['capital_utilization'] == pytest.approx((.1+10500/100500)/3)
    assert r['branches'][0]['current_weight'] == pytest.approx(10500/100500)
