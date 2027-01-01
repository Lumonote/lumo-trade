"""同业相对强弱的合成截面与因果性测试。"""
import json

import numpy as np
import pytest

from analysis.leader_strength import features


def panel(peers=10, days=45):
    shape = (days, 1 + peers + 10)
    groups = np.ones(shape, dtype=float)
    groups[:, 1 + peers:] = 2.
    return dict(days=np.busday_offset('2023-01-02', np.arange(days)).astype(str).tolist(),
                symbols=[f'{i:06}' for i in range(shape[1])],
                industry=groups, sectors=['', '机械', '消费'], allowed=np.ones(shape),
                returns=np.where(groups == 1, .005, -.005),
                amount=np.full(shape, 5000.), flow=np.where(groups == 1, 50., -50.))


def row(p, t=-1, picks=('000000',)):
    return dict(day=p['days'][t], picks=list(picks))


def score(p):
    return features(p, [row(p)])[0]['000000']


def test_all_members_count_even_if_not_picked_and_own_stock_never_lifts_industry():
    p = panel()
    assert score(p) == dict(leader=.5, persistence=1., streak=20, industry='机械')
    # 将唯一入选股票由领涨改为领跌，另外十只同业和市场对照保持不动。
    p['returns'][:, 0] = .1
    p['amount'][:, 0] = 10000
    p['flow'][:, 0] = 2000
    assert score(p) == dict(leader=.9, persistence=1., streak=20, industry='机械')
    p['returns'][:, 0] = -.1
    p['amount'][:, 0] = 4000
    p['flow'][:, 0] = -2000
    assert score(p) == dict(leader=0., persistence=1., streak=20, industry='机械')
    # 同行与市场均很弱时也不能因本股大涨而给本行业加分。
    p['returns'][:, 1:11] = -.009
    p['flow'][:, 1:11] = -100
    weak = score(p)
    p['returns'][:, 0] = .2
    p['flow'][:, 0] = 2000
    assert score(p)['streak'] == weak['streak'] == 0
    assert score(p)['persistence'] == weak['persistence'] < .5


def test_historical_industry_membership_and_missing_picks_do_not_bridge_gap():
    p = panel()
    # 最近三日前的行业人数不足；不能把今天的成员身份倒填过去。
    p['industry'][:-3, 1] = 2
    assert score(p)['streak'] == 3
    rows = [row(p, -4), row(p, -3, []), row(p)]
    result = features(p, rows)
    assert result[0]['000000']['streak'] == 0
    assert result[1] == {}
    assert result[-1]['000000'] == score(p)
    p['returns'][-2, 1:11] = -.05
    assert score(p)['streak'] == 1


def test_sparse_and_invalid_peers_receive_less_weight():
    p = panel(peers=1)
    p['returns'][:, 0] = .01
    p['amount'][:, 0] = 10000
    p['flow'][:, 0] = 1000
    low = score(p)
    assert low['leader'] == pytest.approx(.54)
    assert low['persistence'] == pytest.approx(.54)
    assert low['streak'] == 0
    p['allowed'][-1, 1] = 0
    assert score(p) == dict(leader=.5, persistence=.5, streak=0, industry='机械')


@pytest.mark.parametrize('field,day,value', [
    ('industry', -1, 0), ('industry', -1, np.nan), ('allowed', -1, 0),
    ('flow', -1, np.nan), ('returns', -20, np.nan), ('returns', -1, -1),
    ('amount', -1, 1999.9), ('amount', -15, 0), ('amount', -10, np.inf),
])
def test_invalid_candidates_preserve_the_original_frozen_list(field, day, value):
    p = panel()
    p[field][day, 0] = value
    picks = ['000005', '000000', '999999', '000001']
    r = features(p, [row(p, picks=picks)])[0]
    assert list(r) == picks
    assert r['000000']['leader'] == r['000000']['persistence'] == .5
    assert r['000000']['streak'] == 0
    assert r['999999'] == dict(leader=.5, persistence=.5, streak=0, industry='')
    assert json.loads(json.dumps(r, allow_nan=False)) == r


def test_liquidity_floor_and_history_window():
    p = panel()
    p['amount'][:, 0] = 4000.
    p['amount'][-1, 0] = 2000.
    assert score(p)['persistence'] == .5
    p['amount'][-20, 0] = 6000.
    assert score(p)['persistence'] == 1.
    p['returns'][-21, 0] = np.nan
    assert score(p)['persistence'] == 1.
    assert features(p, [row(p, 18)])[0]['000000']['leader'] == .5


def test_future_prices_funds_or_classification_do_not_change_earlier_outputs():
    p = panel()
    rows = [row(p, i, ['000000', '000020']) for i in range(40, 45)]
    before = features(p, rows)
    p['returns'][42:] = -.15
    p['industry'][42:] = 2
    p['amount'][42:] = 50000.
    p['flow'][42:] = 10000.
    after = features(p, rows)
    assert before[:2] == after[:2] == features(p, rows[:2])
    assert before[-1] != after[-1]


def test_unknown_or_out_of_order_dates_are_rejected():
    p = panel()
    assert features(p, []) == []
    with pytest.raises(ValueError):
        features(p, [row(p), row(p, -2)])
    with pytest.raises(ValueError):
        features(p, [dict(day='2023-01-01', picks=[])])
