"""验证日收益滚动、观察截止日、季度选参和报告资金连续性。"""
from copy import deepcopy

import pytest

from analysis.reversal_compound import BASE, GRID, WEIGHTS, Config, choose, gates, neighbors
from analysis.reversal_compound import order, rolling, trace
from scripts.compound_report import monthly, series, window_stats
from scripts.reversal_compound import parse, permute, refit


def test_grid_and_tie_order():
    assert len(set(GRID)) == 720
    assert all(sum(w) == 100 for w in WEIGHTS)
    assert BASE == Config(10, 120, (20,)*5)
    with pytest.raises(ValueError):
        Config(period=11)
    frame = dict(signals=[{'b': 2, 'a': 1, 'c': 0}],
                 factors={'a': [0, 100, 0, 0, 0], 'c': [100, 0, 0, 0, 0], 'b': [0, 100, 0, 0, 0]})
    original = deepcopy(frame)
    assert list(order(frame, BASE.weights)) == ['b', 'a', 'c']
    assert list(order(frame, WEIGHTS[1])) == ['c', 'b', 'a']
    assert frame == original
    del frame['factors']['c']
    with pytest.raises(ValueError, match='股票池'):
        order(frame, BASE.weights)


def test_permutations_only_change_priority():
    frames = [dict(day=str(i), signals=[dict.fromkeys('abcdef', 'hit') if i else {}],
                   regime='neutral') for i in range(10)]
    original = deepcopy(frames)
    new = list(permute(frames, 17))
    assert new == original == frames
    priority = lambda tape: [list(f['signals'][0]) for f in tape]
    assert priority(new) != priority(original)
    assert priority(new) == priority(permute(frames, 17))


def test_observation_requires_strict_gain_and_permission_on_signal_day():
    frames = [dict(day=str(i), available=[True], regime='neutral') for i in range(125)]
    curve = [dict(day=f['day'], nav=1. if i <= 120 else 1.01) for i, f in enumerate(frames)]
    frames[122]['regime'] = 'halt'
    frames[123]['available'] = [False]
    assert gates(frames, curve, 120) == [False]*121 + [True, False, False, True]
    curve[-1]['nav'] = .1
    assert gates(frames, curve, 120)[:-1] == gates(frames[:-1], curve[:-1], 120)
    curve[120]['day'] = 'wrong'
    with pytest.raises(ValueError, match='交易日'):
        gates(frames, curve, 120)


def _path(rate):
    return [dict(end=f'{2023+i//4}-{3*(i%4+1):02}-28', n=6, days=60, exposure=12.,
                 nav=(1+rate)**(i+1), dd=-.02) for i in range(12)]


def test_no_isolated_peak_and_no_future_returns_in_refit():
    candidate = Config(6, 120)
    paths = {c: _path(0.) for c in GRID}
    paths[candidate] = _path(.1)
    assert choose(paths, 4)[0] == BASE
    for near in neighbors(candidate):
        paths[near] = _path(.01)
    selected, before = choose(paths, 4)
    assert selected == candidate
    paths[candidate][4:] = _path(-.1)[4:]
    assert choose(paths, 4) == (selected, before)
    schedule, _ = refit(paths)
    assert parse(schedule[0]['config']) == selected
    assert schedule[0]['effective'] == '2024Q1'
    assert schedule[-1]['effective'] == '2026Q1'
    assert parse(schedule[-1]['config']) != selected


def test_rolling_includes_idle_days_and_cross_year_market_value():
    ledger = dict(curve=[dict(day=day, nav=value, dd=dd, cash=0, positions=1, exposure=1.)
                         for day, value, dd in [('2024-12-31', 1.1, 0.), ('2025-01-02', .99, -.1),
                                               ('2025-01-03', .99, -.1)]],
                  annual=[dict(account_return=.1), dict(account_return=-.1)],
                  trades=[dict(sell='2025-01-02')])
    assert rolling(ledger['curve'], 2) == [None, pytest.approx(-.01), pytest.approx(-.1)]
    assert window_stats(ledger, 20) == (0, None, None, None, None)
    assert [p['n'] for p in trace(ledger)] == [0, 1]
    assert [m[3] for m in monthly(ledger)] == pytest.approx([.1, -.1])
    assert series(ledger)[-1][8] == pytest.approx(-.01)
    ledger['annual'][1]['account_return'] = 0.
    with pytest.raises(ValueError, match='年度复合'):
        series(ledger)
