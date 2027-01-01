"""固定持仓上限对照的独立复核，使用真实引擎和内存行情。"""
import datetime as dt
import json
from copy import deepcopy

import pytest

from analysis.portfolio_execution import run
from analysis.screener_portfolio import Quote
from scripts.reversal_validation import validate_pair


CAPITAL = 100000


def _report(limit, *, empty=False, price='close', delayed=False):
    frames = []
    days = [dt.date(2025, 12, 26)+dt.timedelta(days=i) for i in range(24)]
    for i, day in enumerate(d for d in days if d.weekday() < 5 and d.day != 1):
        quotes = {}
        for j in range(7):
            code = str(600000+j)
            ref = frames[-1]['quotes'][code].close if i else 10.
            px = 10 + (i%5-2)*(.1 if j < 5 else -.2)
            quotes[code] = Quote(code, px, (px/ref-1)*100, ref, ref*1.1, ref*.9, 100, 5, True,
                                 open=px, volume=0 if delayed and i == 6 else 10000,
                                 industry=code, theme=code)
        picks = {k: '信号' for k in quotes} if not empty and i in (0, 12) else {}
        frames.append(dict(day=day.isoformat(), quotes=quotes, signals=[picks], available=[True],
                           regime='neutral', index=100+i))
    policy = dict(daily_limit=10, max_positions=limit, price_type=price)
    return run(frames, [dict(name='强势反转', period=5, weight=100)], policy, CAPITAL, .2)


def test_yearly_nav_uses_previous_close_and_sales_use_exit_date():
    ten, five = _report(10), _report(5)
    expected = deepcopy(ten)
    result = validate_pair(ten, five, CAPITAL)
    assert ten == expected and result['passed']
    assert len(result['annual']) == 2
    prior, current = result['annual']
    assert prior['year'] == '2025' and current['year'] == '2026'
    assert prior['ten']['n'] == 0 and prior['ten']['win_rate'] is None
    assert current['ten']['n'] == 7 and current['five']['n'] == 5
    assert prior['ten']['end_value'] == current['ten']['start_value']
    assert result['ten']['pending'] == 7 and result['five']['pending'] == 5
    assert result['five']['max_positions'] == 5
    prev = ten['curve'][prior['days']-1]['nav']
    assert current['ten']['account_return'] == pytest.approx(ten['curve'][-1]['nav']/prev-1)
    values = [prev] + [r['nav'] for r in ten['curve'][prior['days']:]]
    assert current['ten']['max_dd'] == pytest.approx(
        min(v/max(values[:t+1])-1 for t, v in enumerate(values)))
    assert current['ten']['unrealized_change'] == pytest.approx(
        ten['summary']['unrealized_pnl'] - prior['ten']['unrealized_change'])
    assert result['delta']['account_return'] == pytest.approx(
        five['summary']['account_return'] - ten['summary']['account_return'])
    daily = []
    for report in (ten, five):
        values = [1.] + [row['nav'] for row in report['curve']]
        daily.append([b/a-1 for a, b in zip(values, values[1:])])
    assert result['bootstrap']['mean_daily_delta'] == pytest.approx(
        (sum(daily[1])-sum(daily[0]))/len(daily[0]))
    assert validate_pair(ten, five, CAPITAL)['bootstrap'] == result['bootstrap']
    json.dumps(result, allow_nan=False)


def test_no_trades_keep_zero_days_and_undefined_win_rate():
    cash = _report(5, empty=True)
    result = validate_pair(cash, cash, CAPITAL)
    assert result['delta']['win_rate'] is None
    assert result['bootstrap']['zero_days'] == len(cash['curve'])
    assert result['bootstrap']['both_flat_days'] == len(cash['curve'])
    assert result['bootstrap']['ci95'] == [0., 0.]
    assert result['bootstrap']['exploratory']
    assert result['ten']['max_dd'] == 0 and result['ten']['account_return'] == 0


def test_suspension_delay_and_open_exit_are_distinct():
    assert validate_pair(_report(10, delayed=True), _report(5, delayed=True), CAPITAL)['passed']
    assert validate_pair(_report(10, price='open'), _report(5, price='open'), CAPITAL)['passed']
    with pytest.raises(ValueError, match='时点不同'):
        validate_pair(_report(10, price='open'), _report(5), CAPITAL)
    with pytest.raises(ValueError, match='持仓上限'):
        validate_pair(_report(10), _report(10), CAPITAL)


@pytest.mark.parametrize('section,key,value', [
    ('summary', 'win_rate', .123), ('summary', 'fees', 0.), ('summary', 'max_dd', float('nan')),
    ('trades', 'pnl', 100000), ('trades', 'qty', 101), ('trades', 'delayed', 2),
    ('curve', 'cash', 997.), ('curve', 'positions', 1), ('curve', 'regime', 'risk_off'),
    ('holdings', 'value', 500.), ('holdings', 'weight', .75),
])
def test_reject_inconsistent_reports(section, key, value):
    report = _report(5)
    target = report[section] if section == 'summary' else report[section][0]
    target[key] = value
    with pytest.raises(ValueError):
        validate_pair(_report(10), report, CAPITAL)
