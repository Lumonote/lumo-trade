"""组合优化只在训练期选参数，验证和留出按原样重放。"""
import datetime as dt
import json
from concurrent.futures import CancelledError

import pytest

from analysis import portfolio_execution as engine, portfolio_optimizer as optimizer, portfolio_policy
from analysis.screener_portfolio import Quote


LEGS = [dict(name='甲', weight=60, period=3), dict(name='乙', weight=40, period=5)]


def frames(count=80):
    start = dt.date(2025, 1, 1)
    days = [start + dt.timedelta(days=i) for i in range(count*2) if (start + dt.timedelta(days=i)).weekday() < 5]
    return [dict(day=d.isoformat(), available=[True, True]) for d in days[:count]]


def history():
    days = frames(84)
    for i, row in enumerate(days):
        quotes = {}
        for j, code in enumerate(('600001', '600002', '600003', '600004')):
            price = 10 + .01*i*(1 if j % 2 else -1)
            ref = 10 if not i else days[i-1]['quotes'][code].close
            quotes[code] = Quote(code, price, (price/ref-1)*100, ref, ref*1.1, ref*.9, 100, 5, True,
                                 open=ref, high=max(price, ref), low=min(price, ref), volume=50000,
                                 industry='行业'+code, theme='题材'+code, atr=.2)
        row.update(quotes=quotes, signals=[{'600001': 'A', '600002': 'A'}, {'600003': 'B', '600004': 'B'}],
                   index=100+i, regime='neutral')
    return days


def test_replay_scenarios_use_real_fees_and_lots():
    days = history()
    cfg = portfolio_policy.normalize({'correlation': 1})
    report = engine.run(days, LEGS, cfg, 100000, .2)
    a = optimizer.analyze(days, LEGS, cfg, 100000, .2, report)
    results = {row['label']: row['summary'] for row in a['scenarios']}
    assert results['本金 10 万元'] == report['summary']
    assert results['本金 100 万元']['end_value'] > 900000
    assert results['往返费率 0.5%']['fees'] > report['summary']['fees']
    assert len(a['correlation']) == 2
    assert {row['window'] for row in a['rolling']} == {20, 60}
    assert sum(row['kind'] == 'weight' for row in a['scenarios']) == 4
    assert sum(row['kind'] == 'stress' for row in a['scenarios']) == 4
    result = optimizer.optimize(days, LEGS, cfg, 100000, .2, 'balanced')
    assert result['train']['days'] == 42
    assert result['validation']['days'] == result['test']['days'] == 21
    assert result['selected']['legs']
    json.dumps([a, result], allow_nan=False)


def test_window_does_not_use_peak_before_window():
    rows = [dict(day=str(i), nav=1.) for i in range(121)]
    rows[0]['nav'] = 2.
    rows[-1]['nav'] = .9
    stats = optimizer._rolling(rows)
    assert {row['window'] for row in stats} == {20, 60, 120}
    recent = next(p for p in stats if p['window'] == 20 and p['day'] == '120')
    assert recent['max_dd'] == pytest.approx(-.1)
    assert recent['account_return'] == pytest.approx(-.1)


def fixed_replay(calls, cutoff=None):
    def evaluate(days, legs, params, capital, cost, check):
        check()
        k = params['daily_limit']
        calls.append((days[0]['day'], days[-1]['day'], k))
        # 训练样本中每日开 1 只最优。可故意让后续区间反转，诱导错误的回选。
        edge = .1 if k == 1 else .02 if k == 3 else 0.
        if cutoff is not None and days[0]['day'] >= cutoff:
            edge *= -1
        s = dict(n=len(days), signal_days=len(days), account_return=.02+edge, max_dd=-.2+edge,
                 win_rate=.5+edge)
        return dict(summary=s, curve=[dict(contributions=[i*.002, i*.001]) for i in range(len(days))])
    return evaluate


@pytest.mark.parametrize('objective', optimizer.OBJECTIVES)
def test_fit_once_and_holdout_reversal_never_changes_selection(monkeypatch, objective):
    days = frames(96)
    calls = []
    monkeypatch.setattr(optimizer, '_run', fixed_replay(calls, days[48]['day']))
    cfg = {'daily_limit': 5}
    a = optimizer.optimize(days, LEGS, cfg, 100000, .2, objective)
    assert a['selected']['policy']['daily_limit'] == 1
    assert a['passed'] is False and '留出' in a['reason']
    assert len(a['candidates']) <= 17
    assert {(x['period'], x['daily_limit']) for x in a['sensitivity']} == {
        (period, limit) for period in (2, 3, 5, 10) for limit in (1, 3, 5)}
    assert sorted(k for start, _, k in calls if start == days[48]['day']) == [1, 5]
    assert sorted(k for start, _, k in calls if start == days[72]['day']) == [1, 5]
    assert a['train']['end'] < a['validation']['start'] < a['validation']['end'] < a['test']['start']
    assert cfg == {'daily_limit': 5} and LEGS[0]['weight'] == 60
    monkeypatch.setattr(optimizer, '_run', fixed_replay([]))
    b = optimizer.optimize(days, LEGS, cfg, 100000, .2, objective)
    assert b['selected'] == a['selected']
    assert b['passed'] is True
    if objective == 'dynamic':
        assert b['selected']['policy']['allocation'] == 'dynamic'


def test_reject_missing_data_and_short_periods(monkeypatch):
    monkeypatch.setattr(optimizer, '_run', fixed_replay([]))
    days = frames(90)
    for row in days[:12]:
        row['available'][0] = False
    result = optimizer.optimize(days, LEGS, {}, 100000, .2, 'win')
    assert not result['passed'] and '少于 80' in result['reason']
    assert result['train']['start'] == days[12]['day']
    for row in days[12:]:
        row['available'][0] = False
    result = optimizer.optimize(days, LEGS, {}, 100000, .2, 'return')
    assert not result['passed'] and result['selected'] is None
    with pytest.raises(ValueError):
        optimizer.optimize(days[::-1], LEGS, {}, 100000, .2, 'win')
    with pytest.raises(ValueError):
        optimizer.optimize(days, LEGS, {}, 100000, .2, 'future')


def test_six_legs_and_sparse_validation(monkeypatch):
    monkeypatch.setattr(optimizer, '_run', fixed_replay([]))
    days = frames(96)
    legs = [dict(name=str(i), weight=(17 if i < 4 else 16), period=5) for i in range(6)]
    for i, day in enumerate(days):
        day['available'] = [True]*5 + [not 48 <= i < 68]
    result = optimizer.optimize(days, legs, {'daily_limit': 4}, 100000, .2, 'win')
    assert not result['passed'] and '验证样本' in result['reason']
    assert len(result['candidates']) <= 18
    assert any('持仓上限' in row['changes'] for row in result['candidates'])
    for _, config, _ in optimizer._variants(legs, portfolio_policy.normalize(), 'win'):
        assert sum(leg['weight'] for leg in config) == 100
        assert min(leg['weight'] for leg in config) >= 1


def test_no_trade_never_counts_as_a_success():
    days = history()
    for day in days:
        day['signals'] = [{}, {}]
    result = optimizer.optimize(days, LEGS, {}, 100000, .2, 'drawdown')
    assert not result['passed'] and result['selected'] is None
    assert all(x['score'] is None and not x['eligible'] for x in result['candidates'])


def test_cancel_propagates_without_running_scenarios():
    def cancel():
        raise CancelledError()

    with pytest.raises(CancelledError):
        optimizer.optimize(frames(), LEGS, {}, 100000, .2, 'win', check=cancel)
    with pytest.raises(CancelledError):
        optimizer.analyze(frames(), LEGS, {}, 100000, .2, dict(curve=[]), check=cancel)
