"""冻结选股池的个股相对风险测试，仅使用合成行情。"""
import json

import numpy as np
import pytest

from analysis.rebound_risk import risk_scores


def panel(days=40, size=12):
    shape = (days, size)
    return dict(days=np.busday_offset('2023-01-02', np.arange(days)).astype(str).tolist(),
                symbols=[f'{i:06}' for i in range(size)], market=[100.] * days,
                industry=np.ones(shape), sectors=['', '机械', '消费'], allowed=np.ones(shape),
                amount=np.full(shape, 5000., dtype=np.float32), flow=np.zeros(shape, np.float32),
                returns=np.zeros(shape), close=np.full(shape, 10.), ref=np.full(shape, 10.))


def row(p, t=-1, picks=('000000',)):
    return dict(day=p['days'][t], picks=list(picks))


def score(p):
    return risk_scores(p, [row(p)])[0]['000000']


def test_weak_market_or_industry_alone_does_not_trigger():
    p = panel()
    p['returns'][-5:, 0] = -.02
    p['flow'][-3:, 0] = -300
    p['amount'][-1, 0] = 8000
    assert score(p) == 1.
    p['returns'][-5:, 1:] = -.02
    assert score(p) == 0.
    p['market'][-5:] = [100 * .98 ** i for i in range(1, 6)]
    assert score(p) == 0.
    p['returns'][-5:, 1:] = 0.
    assert score(p) == 0.


def test_relative_lag_does_not_trigger_for_a_rising_stock():
    p = panel()
    p['market'][-5:] = [100 * 1.03 ** i for i in range(1, 6)]
    p['returns'][-5:, 1:] = .03
    p['returns'][-5:, 0] = [-.005, -.005, -.005, .01, .01]
    assert score(p) == 0.


@pytest.mark.parametrize('daily,expected', [(-.003, 0.), (-.006, .6), (-.011, .8)])
def test_independent_multiday_weakness(daily, expected):
    p = panel()
    p['returns'][-5:, 0] = daily
    assert score(p) == expected


def test_ex_self_peers_and_distinct_confirmations():
    p = panel(size=11)
    # 若不剔除本股，恰好落后同行 5 个百分点的边界会被错误降档。
    p['returns'][-1, 0] = -.05
    assert score(p) == .5
    p['flow'][-3:, 0] = [-50, -100, 200]
    assert score(p) == .5
    p['flow'][-1, 0] = 50
    assert score(p) == .6
    p['amount'][-1, 0] = 7500
    assert score(p) == .7
    p['amount'][-21, 0] = np.nan
    assert score(p) == .6
    p['flow'][-3, 0] = np.nan
    assert score(p) == .5


def test_adjusted_ex_rights_prices_do_not_create_artificial_drop():
    p = panel()
    p['close'][-3:, 0] /= 2
    p['ref'][-3:, 0] /= 2
    p['returns'] = p['close'] / p['ref'] - 1
    p['flow'][-3:, 0] = -1000
    p['amount'][-1, 0] = 20000
    assert score(p) == 0.


@pytest.mark.parametrize('field,k,value', [('industry', 10, 2.), ('allowed', 10, 0.),
                                          ('returns', 0, np.nan), ('amount', 0, 0.)])
def test_history_and_industry_membership_are_point_in_time(field, k, value):
    p = panel(size=11)
    p['returns'][-5:, 0] = -.02
    assert score(p) == .8
    p[field][-4, k] = value
    assert score(p) == 0.


def test_required_five_day_price_window_and_market_history():
    p = panel(days=5)
    p['returns'][:, 0] = -.02
    assert score(p) == 0.
    p = panel()
    p['returns'][-5:, 0] = -.02
    p['market'][-6] = None
    assert score(p) == 0.


def test_union_of_last_seventeen_frozen_lists_including_today():
    p = panel()
    rows = [row(p, t, []) for t in range(18)]
    rows[0]['picks'] = ['000000', '999999']
    rows[1]['picks'] = ['000001']
    rows[17]['picks'] = ['000002', '000001']
    p['returns'][12:17, 0] = -.02
    result = risk_scores(p, rows)
    assert result[16] == {'000000': .8, '999999': 0., '000001': 0.}
    assert result[17] == {'000001': 0., '000002': 0.}
    assert json.loads(json.dumps(result, allow_nan=False)) == result


def test_prefix_invariance_with_future_shocks_and_sparse_signal_dates():
    p = panel()
    rows = [row(p, i) for i in (10, 26, 29, 30, 38)]
    baseline = risk_scores(p, rows[:3])
    p['returns'][30:, 0] = -.03
    p['amount'][30:, 0] = 10000
    p['flow'][30:, 0] = -1000
    result = risk_scores(p, rows)
    assert result[:3] == baseline
    assert result[-1]['000000'] == .9
    assert result[-1] == risk_scores(p, rows[-1:])[0]
    with pytest.raises(ValueError):
        risk_scores(p, rows[::-1])
