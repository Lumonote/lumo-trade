"""合成跨季度行情，验证换参只作用于当天新挂单。"""
from copy import deepcopy
from datetime import date, timedelta

import pytest

from analysis.portfolio_execution import Expiry, run
from scripts.compound_forward import forward, verify
from scripts.validate_reversal import CAPITAL, LEG, RULES
from analysis.screener_portfolio import Quote


def _frames():
    days = [date(2024, 12, i) for i in (27, 30, 31)]
    days.extend(d for i in range(18) if (d := date(2025, 1, 2)+timedelta(days=i)).weekday() < 5)
    frames = []
    for t, day in enumerate(days):
        quotes = {}
        for code in 'abcdefg':
            ref = 5 if code == 'c' and t >= 5 else 10
            px, volume = ref, 100
            if code == 'c' and t == 10:
                px = 4.5
            if code == 'c' and t == 11:
                volume = 0
            if code == 'c' and t == 12:
                ref, px = 4.5, 4.8
            if code == 'a' and t == 2:
                px = 10.5
            if code == 'a' and t == 3:
                ref = 10.5
            quotes[code] = Quote(code, px, 0, ref, ref*1.1, ref*.9, 100, 0, True,
                                 volume=volume, open=px-.1, industry=code, theme=code)
        signal = {0:'a', 1:'b', 2:'c', 3:'d', 4:'e', 5:'f', 12:'g', len(days)-1:'b'}.get(t)
        frames.append(dict(day=day.isoformat(), signals=[{signal: '入选'} if signal else {}],
                           quotes=quotes, available=[True], index=100, regime='neutral'))
    return frames


@pytest.mark.parametrize('period', range(2, 11))
def test_constant_period_reconciles_to_engine(period):
    frames = _frames()
    original = deepcopy(frames)
    actual = forward(frames, [period]*len(frames))
    expected = run(frames, [dict(LEG, period=period)], dict(RULES, max_positions=5),
                   CAPITAL, .2, expiry=Expiry('close'), risk_period=5)
    assert frames == original
    for key in ('trades', 'holdings', 'rebalance'):
        assert actual[key] == expected[key]
    assert actual['summary'] == {k: expected['summary'][k] for k in actual['summary']}
    for point, reference in zip(actual['curve'], expected['curve'], strict=True):
        assert point == {k: reference[k] for k in point}


def test_signal_day_period_survives_quarter_change_and_pending_sale():
    frames = _frames()
    periods = [7]*3 + [2]*(len(frames)-3)
    report = forward(frames, periods)
    trades = {tr['code']: tr for tr in report['trades']}
    assert trades['a']['sell'] == frames[8]['day']
    assert trades['b']['sell'] == frames[9]['day']
    # 季末 c 的挂单在新季度成交，D+7 跌停，随后停牌，再下一个收盘才可卖。
    assert trades['c']['signal'] == '2024-12-31'
    assert trades['c']['buy'] == '2025-01-02'
    assert trades['c']['sell'] == frames[12]['day'] and trades['c']['delayed'] == 2
    assert trades['d']['sell'] == frames[6]['day']
    assert report['summary']['max_positions'] == 5 and 'f' not in trades
    assert report['curve'][3]['positions'] == 3
    assert report['curve'][3]['cash'] < report['curve'][2]['cash']
    assert report['curve'][3]['dd'] == pytest.approx(report['curve'][3]['nav']/report['curve'][2]['nav']-1)
    assert report['summary']['account_return'] == report['curve'][-1]['nav']-1
    truncated = forward(frames[:11], periods[:11])
    assert truncated['curve'] == report['curve'][:11]
    assert [o['code'] for o in truncated['rebalance'] if o['action'] == 'sell'] == ['c']


def test_verify_detects_reset_and_changed_period():
    frames = _frames()
    periods = [7]*3 + [2]*(len(frames)-3)
    report = forward(frames, periods)
    with pytest.raises(ValueError, match='延期'):
        verify(report, frames, [2]*len(frames))
    report['curve'][3]['cash'] = CAPITAL
    with pytest.raises(ValueError, match='cash'):
        verify(report, frames, periods)


def test_only_last_day_signal_does_not_spend_cash():
    frames = _frames()[:1]
    report = forward(frames, [6])
    assert report['summary']['cash'] == report['summary']['end_value'] == CAPITAL
    assert not report['holdings'] and not report['trades']
    assert report['summary']['win_rate'] is None and report['rebalance'][0]['action'] == 'buy'


@pytest.mark.parametrize('periods', [[], [2, 2], [1], [11], [True], [6.]])
def test_reject_bad_schedule(periods):
    with pytest.raises(ValueError, match='持有期'):
        forward(_frames()[:1], periods)
