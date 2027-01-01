"""用合成市场核对截面口径、预热窗口和逐日前缀一致性。"""
import json

import numpy as np
import pytest

from analysis.regime_features import indicators


def sample(size=4, warmup=125, days=1):
    offsets = np.arange(-warmup, days)
    shape = (len(offsets), size)
    return dict(days=np.busday_offset('2023-01-02', offsets).astype(str).tolist(),
                market=(100. + np.arange(len(offsets))).tolist(),
                close=np.full(shape, 10.), ref=np.full(shape, 10.),
                upper=np.full(shape, 11.), lower=np.full(shape, 9.),
                allowed=np.ones(shape), returns=np.zeros(shape),
                amount=np.full(shape, 100., dtype=np.float32), flow=np.zeros(shape, dtype=np.float32),
                industry=np.tile(np.arange(1, size + 1, dtype=np.float32), (len(offsets), 1)),
                sectors=[''] + [f'行业{i}' for i in range(1, size + 1)])


def test_index_windows_include_signal_day_and_do_not_emit_warmup():
    p = sample(days=3)
    rows = indicators(p)
    assert [r['day'] for r in rows] == p['days'][125:]
    assert len(rows) == 3
    assert rows[0]['index'] == 225
    for period in (20, 60, 120):
        assert rows[0][f'ma{period}'] == 225 - (period - 1) / 2
    for period in (5, 20, 60):
        assert rows[0][f'ret{period}'] == pytest.approx(225 / (225 - period) - 1)
    assert rows[0]['slope'] == pytest.approx(195.5 / 185.5 - 1)
    assert json.loads(json.dumps(rows, allow_nan=False)) == rows


def test_breadth_uses_current_non_st_and_contiguous_adjusted_returns():
    p = sample(size=6)
    p['returns'][-20:, :] = .01
    p['returns'][-1] = [.1, -.1, 0., .01, .01, np.nan]
    p['returns'][-20, 0] = -.5
    p['returns'][-10, 2] = np.nan
    p['allowed'][-1, 4] = 0
    p['allowed'][-1, 5] = np.nan
    p['returns'][-21, 3] = -.9
    r = indicators(p)[0]
    assert r['count'] == 4
    assert r['breadth'] == .5
    assert r['breadth5'] == .9
    # 第 1 只累计为负，第 2、4 只为正，第 3 只中途缺价，不用更早的价格填补。
    assert r['breadth20'] == pytest.approx(2/3)


def test_price_limits_ignore_unlimited_days_and_use_recorded_values():
    p = sample(size=7)
    p['close'][-1] = [11., 9., .01, 11., 12., 9., 11.]
    p['upper'][-1, 2] = 1_000_000
    p['lower'][-1, 2] = .01
    p['upper'][-1, 3:5] = 12.
    p['lower'][-1, 5] = 8.
    p['allowed'][-1, 6] = 0
    p['returns'][-1] = p['close'][-1] / p['ref'][-1] - 1
    r = indicators(p)[0]
    assert r['limit_up'] == 2
    assert r['limit_down'] == 1


def test_turnover_excludes_today_from_base_and_matches_flow_by_stock():
    p = sample()
    p['amount'][-22] = 10000.
    p['amount'][-1] = [300., 100., 400., 10000.]
    p['allowed'][-1, 3] = 0
    p['flow'][-1] = [25., -5., np.nan, 1000.]
    r = indicators(p)[0]
    assert r['turnover'] == 2.
    assert r['flow'] == .05
    assert r['coverage'] == pytest.approx(2/3)
    assert r['concentration'] == 1.
    assert r['leaders'] == ['行业1']


def test_concentration_nets_by_industry_before_computing_positive_top_five():
    p = sample(size=10)
    p['industry'][-1] = [1, 1, 2, 3, 4, 5, 6, 7, 0, np.nan]
    p['flow'][-1] = [80., -75., 4., 6., 3., 2., 1., -9., 60., 40.]
    r = indicators(p)[0]
    assert r['leaders'] == ['行业3', '行业1', '行业2', '行业4', '行业5']
    assert r['concentration'] == pytest.approx(20/21)
    p['flow'][-1] = -1.
    r = indicators(p)[0]
    assert r['concentration'] == 0.
    assert not r['leaders']


def test_no_warmup_or_no_data_has_json_safe_missing_values():
    p = sample(warmup=0)
    p['allowed'][:] = 0
    r = indicators(p)[0]
    assert r['count'] == 0
    assert r['leaders'] == [] and r['concentration'] == 0.
    assert all(r[k] is None for k in ('ma20', 'ret5', 'breadth', 'breadth20', 'turnover', 'flow'))
    json.dumps(r, allow_nan=False)


def test_future_shock_cannot_change_previous_features():
    p = sample(days=3)
    baseline = indicators(p)
    p['market'][-1] = 20.
    p['returns'][-1, :] = -.1
    p['amount'][-1] *= 20
    p['flow'][-1] = 200.
    changed = indicators(p)
    assert changed[:-1] == baseline[:-1]
    assert changed[-1] != baseline[-1]
