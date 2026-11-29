"""候选因子研究仅消费真实输入;预热、缺失和不足样本不能制造成功结论。"""
import sqlite3

import numpy as np
import pandas as pd
import pytest

from analysis import enhanced_factors as factors
from scripts import validate_v26_factors as research


def frame(n=30, code='000001'):
    return pd.DataFrame({'code': [code] * n,
                         'date': pd.date_range('2026-01-01', periods=n).strftime('%Y-%m-%d'),
                         'close': 10 + np.sin(np.arange(n) / 2), 'volume': [100.] * n,
                         'turnover_rate': [4.] * n, 'float_chg_ratio': [0.02] * n})


def test_chip_threshold_is_continuous_and_monotone_above_eight():
    values = [factors.compute_chip_concentration([turn] * 5, 0.)['chip_locked']
              for turn in (7.99, 8., 8.01, 9.)]
    assert values == sorted(values, reverse=True)
    assert abs(values[1] - values[2]) < 0.1


def test_scalar_ic_has_no_fabricated_time_series_statistics():
    out = factors.validate_factor_ic(pd.Series([1., 2., 3.]), pd.Series([1., 2., 3.]))
    assert out == {'ic': 1., 'ic_mean': None, 'ic_std': None, 'ic_ir': None}


def test_quantile_win_rate_counts_only_evaluable_returns():
    data = pd.DataFrame({'factor': [1., 2., 3., 4.], 'return': [1., np.nan, -1., 2.]})
    out = factors.backtest_factor_monotonicity(data, 'factor', 'return', n_quantiles=1)
    assert out.iloc[0]['count'] == 3
    assert out.iloc[0]['win_rate'] == pytest.approx(2 / 3, abs=0.0001)


def test_forward_returns_do_not_fill_missing_endpoints_or_cross_codes():
    a = pd.DataFrame({'code': ['A'] * 3, 'date': [1, 2, 3], 'close': [10., np.nan, 12.]})
    b = pd.DataFrame({'code': ['B'] * 3, 'date': [1, 2, 3], 'close': [100., 90., 80.]})
    out = research.calculate_forward_returns(pd.concat([b, a], ignore_index=True), [1, 2])
    assert out[out.code == 'A']['return_1d'].isna().all()
    assert out[out.code == 'A']['return_2d'].iloc[0] == pytest.approx(20.)
    assert out[out.code == 'B']['return_1d'].iloc[0] == pytest.approx(-10.)
    assert out.groupby('code').tail(1)['return_1d'].isna().all()


@pytest.mark.parametrize('missing', ['turnover_rate', 'float_chg_ratio'])
def test_chip_factor_requires_real_history(missing):
    with pytest.raises(ValueError, match='真实历史输入'):
        research.compute_chip_factor(frame().drop(columns=missing))


def test_chip_factor_uses_rolling_lists_without_cross_stock_history():
    data = pd.concat([frame(7, 'A'), frame(7, 'B')], ignore_index=True)
    data.loc[data.code == 'B', 'turnover_rate'] = 8.
    out = research.compute_chip_factor(data.sample(frac=1, random_state=2))
    assert out.groupby('code').head(4).chip_locked.isna().all()
    for code, group in out.groupby('code'):
        expected = factors.compute_chip_concentration([4. if code == 'A' else 8.] * 5, .02)
        assert group.iloc[-1].chip_locked == expected['chip_locked']
    assert 'turnover_5d' not in out


def test_chip_missing_window_is_unavailable():
    data = frame(5)
    data.loc[2, 'turnover_rate'] = np.nan
    with pytest.raises(ValueError, match='无完整5日'):
        research.compute_chip_factor(data)


def test_volume_warmup_is_missing_and_does_not_raise():
    out = research.compute_volume_factor(frame())
    assert out.iloc[:23].volume_quality.isna().all()
    assert out.iloc[23:].volume_quality.notna().all()
    assert out.iloc[23:].volume_surge_risk.between(0, 100).all()


def test_stock_pool_uses_joined_schema_and_latest_daily_run(monkeypatch):
    conn = sqlite3.connect(':memory:')
    conn.executescript('''
        CREATE TABLE opportunity_run (id INTEGER, run_date TEXT, run_at TEXT);
        CREATE TABLE opportunity_item (run_id INTEGER, code TEXT, name TEXT,
           total_score REAL, scores_json TEXT, item_rank INTEGER);
        INSERT INTO opportunity_run VALUES(1, '2026-01-05', '2026-01-05T18:00:00');
        INSERT INTO opportunity_run VALUES(2, '2026-01-05', '2026-01-05T19:00:00');
        INSERT INTO opportunity_item VALUES(1, '000001', 'sample', 70, '{"quantitative":50,"sector":40}', 1);
        INSERT INTO opportunity_item VALUES(1, '000002', 'removed', 90, '{"quantitative":90,"sector":40}', 2);
        INSERT INTO opportunity_item VALUES(2, '000001', 'sample', 80, '{"quantitative":60,"sector":45}', 1);
    ''')
    monkeypatch.setattr(research, 'get_conn', lambda: conn)
    out = research.load_stock_pool('2026-01-01', '2026-01-31')
    assert len(out) == 1
    assert out.iloc[0].quant_score == 60 and out.iloc[0].score == 80
    with pytest.raises(ValueError, match='没有历史候选'):
        research.load_stock_pool('2025-01-01', '2025-01-31')
    conn.close()


def test_local_ohlcv_indicators_are_causal_and_do_not_invent_fundamentals(monkeypatch):
    from data_store import ohlcv_repo
    data = frame(40).rename(columns={'date': 'timestamps'})
    data['timestamps'] = pd.to_datetime(data.timestamps)
    data = data.drop(columns=['code', 'turnover_rate', 'float_chg_ratio'])
    data['open'] = data['high'] = data['low'] = data.close
    data['amount'] = data.close * data.volume
    calls = []
    def cached(code, frequency, *, start, end):
        calls.append((code, frequency, start, end))
        return data[data.timestamps <= pd.Timestamp(end)].copy()
    monkeypatch.setattr(ohlcv_repo, 'load_dataframe', cached)
    full = research.fetch_ohlcv_data(['000001'], '2026-01-01', '2026-02-09')
    cut = research.fetch_ohlcv_data(['000001'], '2026-01-01', '2026-01-30')
    pd.testing.assert_series_equal(full.rsi.iloc[:30], cut.rsi)
    assert cut.rsi.dropna().nunique() > 1
    assert 'turnover_rate' not in full and 'float_chg_ratio' not in full
    assert all(call[1] == '1d' for call in calls)
    monkeypatch.setattr(ohlcv_repo, 'load_dataframe', lambda *a, **kw: pd.DataFrame())
    with pytest.raises(ValueError, match='本地日线缓存不足'):
        research.fetch_ohlcv_data(['000001'], '2026-01-01', '2026-01-30')


def test_insufficient_statistics_raise_instead_of_passing_validation():
    with pytest.raises(ValueError, match='至少两个|至少需要两个'):
        research.summarize_ic(pd.DataFrame(columns=['date', 'ic', 'n_stocks']))
    with pytest.raises(ValueError, match='至少需要500'):
        research.validate_factor('factor', pd.DataFrame({'factor': [1.], 'return_5d': [2.]}))
