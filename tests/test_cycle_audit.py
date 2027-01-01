"""以合成行情核验固定期限多策略账户共享资金和持仓上限。"""
from datetime import date, timedelta

import pytest

from analysis.portfolio_execution import Expiry, run
from analysis.screener_portfolio import Quote
from scripts.cycle_audit import audit
from scripts.validate_reversal import CAPITAL, RULES


def _sample(allocation='fixed', cost=.2, days=16, limit=5):
    legs = [dict(name='反转', style='reversal', period=10, weight=60),
            dict(name='趋势', style='trend', period=10, weight=40)]
    frames = []
    for i in range(days):
        quotes = {}
        for code in 'abcdefgh':
            if code == 'a' and i == 12:
                continue
            ref, px = 10, 10
            if code == 'a' and i >= 4:
                ref, px = (4.5, 4.7) if i == 13 else (5, 4.5 if i == 11 else 5)
            if code == 'b' and i == 11:
                px = 10.5
            quotes[code] = Quote(code, px, 0, ref, ref*1.1, ref*.9, 0, 0, True,
                                 open=px-.1, volume=100, industry=code, theme=code)
        signals = {0: ('abc', 'ade'), 1: ('f', ''), 14: ('g', ''), 15: ('', 'h')}.get(i, ('', ''))
        frames.append(dict(day=(date(2025, 2, 3)+timedelta(days=i)).isoformat(),
                           index=100, regime='neutral', quotes=quotes, available=[True, True],
                           signals=[dict.fromkeys(s, '入选') for s in signals]))
    policy = dict(RULES, max_positions=limit, allocation=allocation)
    report = run(frames, legs, policy, CAPITAL, cost, expiry=Expiry('close'), risk_period=5)
    return report, frames


@pytest.mark.parametrize('allocation', ['fixed', 'dynamic'])
@pytest.mark.parametrize('cost', [.2, .5])
def test_independent_multileg_ledger(allocation, cost):
    report, frames = _sample(allocation, cost)
    assert audit(report, frames, cost) is None
    assert report['summary']['max_positions'] == 5
    assert {x['leg'] for x in report['trades']} == {0, 1}
    assert [x['delayed'] for x in report['trades'] if x['code'] == 'a'] == [2]
    assert [h['code'] for h in report['holdings']] == ['g']
    assert [o['code'] for o in report['rebalance']] == ['h']
    with pytest.raises(ValueError):
        audit(report, frames, .8)


@pytest.mark.parametrize('days', [1, 2, 11, 12, 13])
def test_no_closed_sample_or_pending_expiry(days):
    report, frames = _sample(days=days)
    audit(report, frames)
    if days >= 11:
        assert report['rebalance'][0]['action'] == 'sell'
        report['rebalance'].pop()
        with pytest.raises(ValueError, match='遗漏'):
            audit(report, frames)


def test_higher_position_count_fails_even_with_consistent_ledger():
    report, frames = _sample(limit=6)
    assert report['summary']['max_positions'] == 6
    with pytest.raises(ValueError, match='超过 5'):
        audit(report, frames)


@pytest.mark.parametrize('field,value', [('exit', 5), ('entry', 11), ('fees', 0), ('delayed', 1),
                                         ('net', .7), ('exit_reason', '止盈'), ('sell', '2025-02-12')])
def test_reject_tampered_trade(field, value):
    report, frames = _sample()
    next(x for x in report['trades'] if x['code'] == 'a')[field] = value
    with pytest.raises(ValueError):
        audit(report, frames)


@pytest.mark.parametrize('kind', ['closed', 'open', 'pending'])
def test_require_signal_on_exact_branch(kind):
    report, frames = _sample()
    lot = {'closed': next(t for t in report['trades'] if t['code'] == 'b'),
           'open': report['holdings'][0], 'pending': report['rebalance'][0]}[kind]
    lot['leg'] = 1-lot['leg']
    with pytest.raises(ValueError, match='对应策略'):
        audit(report, frames)


@pytest.mark.parametrize('field', ['cash', 'positions', 'nav', 'dd', 'contributions', 'leg_nav'])
def test_reconcile_each_daily_mark_and_contribution(field):
    report, frames = _sample()
    point = report['curve'][5]
    if isinstance(point[field], list):
        point[field][0] += .1
    else:
        point[field] += 1
    with pytest.raises(ValueError):
        audit(report, frames)


@pytest.mark.parametrize('field', ['fees', 'annualized_return', 'max_dd', 'win_rate', 'account_return',
                                   'sharpe', 'calmar', 'profit_factor', 'weighted_win_rate'])
def test_reject_incorrect_annual_summary(field):
    report, frames = _sample()
    report['summary'][field] += .1
    with pytest.raises(ValueError, match=field):
        audit(report, frames)


def test_branch_drawdown_is_separate_from_portfolio():
    report, frames = _sample()
    report['branches'][1]['max_dd'] += .01
    with pytest.raises(ValueError, match='max_dd'):
        audit(report, frames)


def test_unexplained_delay_and_missing_signal_for_held_position():
    report, frames = _sample()
    frames[11]['quotes']['a'].lower = 4.4
    with pytest.raises(ValueError, match='延期'):
        audit(report, frames)
    report, frames = _sample()
    frames[14]['available'][0] = False
    with pytest.raises(ValueError, match='对应策略'):
        audit(report, frames)


def _spanning(period):
    """年末首笔买入，次年到期受阻两天，卖出后同股再买并留仓至区间结束。"""
    dates = [date(2024, 12, d) for d in (27, 30, 31)]
    dates.extend(d for i in range(35) if (d := date(2025, 1, 2)+timedelta(days=i)).weekday() < 5)
    due = 1+period
    frames, ref = [], 10.
    for i, day in enumerate(dates[:2*period+4]):
        price = 10.6 if i == 2 else ref*.9 if i == due else 10.
        if i >= due+2:
            price = 9.7
        quotes = {
            'a': Quote('甲', price, 0, ref, ref*1.1, ref*.9, 0, 0, True,
                       open=price+.1, volume=0 if i == due+1 else 100),
            'b': Quote('乙', 11 if i == 1 else 10, 0, 10, 11, 9, 0, 0, True, open=10, volume=100),
        }
        if i != due+1:
            ref = price
        signals = [{'a': '入选'} if i in (0, due+2) else {}, {'b': '入选'} if i == 0 else {}]
        frames.append(dict(day=day.isoformat(), index=100, regime='neutral', quotes=quotes,
                           available=[True, True], signals=signals))
    legs = [dict(name=name, style=style, period=period, weight=50)
            for name, style in [('反转', 'reversal'), ('趋势', 'trend')]]
    report = run(frames, legs, dict(RULES, max_positions=5), CAPITAL, .2, expiry=Expiry('close'), risk_period=5)
    return report, frames


@pytest.mark.parametrize('period', range(2, 11))
def test_period_cross_year_rollover_and_limit_delay(period):
    report, frames = _spanning(period)
    audit(report, frames, period=period)
    trade, = report['trades']
    assert report['summary']['counts']['limit_up'] == 1
    assert trade['buy'] == '2024-12-30' and trade['sell'] == frames[period+3]['day']
    assert trade['delayed'] == report['summary']['counts']['exit_blocked'] == 2
    assert report['holdings'][0]['days'] == period-1
    assert [o['action'] for o in report['rebalance']] == ['sell']
    curve = report['curve']
    assert curve[2]['cash'] == curve[3]['cash'] < CAPITAL
    assert curve[3]['dd'] == pytest.approx(curve[3]['nav']/curve[2]['nav']-1)
    assert report['summary']['account_return'] == pytest.approx(curve[-1]['nav']-1)
    report['rebalance'].clear()
    with pytest.raises(ValueError, match='遗漏'):
        audit(report, frames, period=period)


@pytest.mark.parametrize('period', [1, 11, 4., True, None, '7'])
def test_reject_invalid_horizon(period):
    with pytest.raises(ValueError, match='整数'):
        audit({}, [], period=period)


def test_reject_mixed_periods_and_default_remains_ten():
    report, frames = _spanning(4)
    with pytest.raises(ValueError, match='持有期限'):
        audit(report, frames)
    report['branches'][1]['period'] = 10
    with pytest.raises(ValueError, match='持有期限'):
        audit(report, frames, period=4)


def test_reject_year_reset_and_forged_limit_evidence():
    report, frames = _spanning(3)
    report['curve'][3]['dd'] = 0
    with pytest.raises(ValueError, match='dd'):
        audit(report, frames, period=3)
    report, frames = _spanning(3)
    frames[4]['quotes']['a'].lower = 8.
    with pytest.raises(ValueError, match='延期'):
        audit(report, frames, period=3)
    report, frames = _spanning(3)
    frames[1]['quotes']['a'].upper = 10.
    with pytest.raises(ValueError, match='买入受阻'):
        audit(report, frames, period=3)
