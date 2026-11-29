"""Integration tests for auto_backtest's sqlite-native update_returns and the
strengthened optimizer guard. No network: the fetcher is monkeypatched.

2026-07-09 起 recommendations 持久层为 SQLite(backtest_recommendation 表),
测试用 KRONOS_SQLITE_PATH 指向临时库。
"""
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

import scripts.auto_backtest as ab
from data_store import backtest_recommendation_repo as btr
from data_store import connection as conn_mod
from data_store import ohlcv_fetch


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setenv("KRONOS_SQLITE_PATH", str(tmp_path / "k.sqlite"))
    # 隔离:防止表空时自动种子把本机真实存量 CSV 导进测试库
    monkeypatch.setattr(btr, 'seed_from_legacy_csv_if_empty', lambda csv_path=None: 0)
    conn_mod.reset_for_testing()
    yield tmp_path
    conn_mod.reset_for_testing()


_REC_COLUMNS = [
    'report_date', 'rank', 'code', 'name', 'score', 'chase_risk', 'buy_signals',
    'sell_signals', 'rsi', 'day_change', 'change_3d', 'change_5d', 'sector_score',
    'quant_score', 'tech_score', 'momentum_pattern', 'buy_price',
    'return_1d', 'return_3d', 'return_5d', 'return_10d',
]


def _row(**kw):
    base = {c: (None if c.startswith('return_') else 0) for c in _REC_COLUMNS}
    base.update(name='X', momentum_pattern='[]')
    base.update(kw)
    return base


def _seed(rows):
    btr.upsert_rows(rows)


def _verified_optimizer_input(monkeypatch):
    """Optimizer unit fixtures have separately controlled, already verified outcomes."""
    def load():
        frame = btr.load_df()
        frame['return_5d_verified'] = True
        frame['return_5d_exit_date'] = (pd.to_datetime(frame.report_date) + pd.Timedelta(days=7)).dt.strftime('%Y-%m-%d')
        return frame
    monkeypatch.setattr(btr, 'load_decisions_df', load)


def test_update_returns_recompute_all_next_open(tmp_db, monkeypatch):
    _seed([_row(report_date='2026-03-02', rank=1, code='000001', score=80,
                quant_score=70)])

    def fake_ensure(code, beg, end, throttle=0.0):
        return pd.DataFrame([
            {'timestamps': '2026-03-02 00:00:00', 'open': 10, 'high': 10, 'low': 10, 'close': 10},
            {'timestamps': '2026-03-03 00:00:00', 'open': 11, 'high': 12, 'low': 10, 'close': 12},  # D1 buy=11
            {'timestamps': '2026-03-04 00:00:00', 'open': 12, 'high': 13, 'low': 11, 'close': 13},
            {'timestamps': '2026-03-05 00:00:00', 'open': 13, 'high': 14, 'low': 12, 'close': 14},  # D3
            {'timestamps': '2026-03-06 00:00:00', 'open': 14, 'high': 15, 'low': 13, 'close': 15},
            {'timestamps': '2026-03-09 00:00:00', 'open': 15, 'high': 16, 'low': 14, 'close': 16},  # D5
        ])
    monkeypatch.setattr(ohlcv_fetch, 'ensure_daily', fake_ensure)

    res = ab.update_returns(recompute_all=True, throttle=0)
    assert res['updated'] == 1
    out = btr.load_df()
    assert abs(out.loc[0, 'buy_price'] - 11) < 1e-6
    assert abs(out.loc[0, 'return_1d'] - (12 / 11 - 1) * 100) < 1e-3
    assert abs(out.loc[0, 'return_5d'] - (16 / 11 - 1) * 100) < 1e-3


def test_update_returns_partial_fill_when_window_incomplete(tmp_db, monkeypatch):
    """A recent rec with only 3 forward bars fills 1d/3d but leaves 5d/10d empty."""
    _seed([_row(report_date='2026-03-02', rank=1, code='600197', score=75)])

    def fake_ensure(code, beg, end, throttle=0.0):
        return pd.DataFrame([
            {'timestamps': '2026-03-03 00:00:00', 'open': 11, 'high': 12, 'low': 10, 'close': 12},
            {'timestamps': '2026-03-04 00:00:00', 'open': 12, 'high': 13, 'low': 11, 'close': 13},
            {'timestamps': '2026-03-05 00:00:00', 'open': 13, 'high': 14, 'low': 12, 'close': 14},
        ])
    monkeypatch.setattr(ohlcv_fetch, 'ensure_daily', fake_ensure)

    ab.update_returns(recompute_all=True, throttle=0)
    out = btr.load_df()
    assert pd.notna(out.loc[0, 'return_1d']) and pd.notna(out.loc[0, 'return_3d'])
    assert pd.isna(out.loc[0, 'return_5d']) and pd.isna(out.loc[0, 'return_10d'])


def test_optimizer_refuses_on_stale_data(tmp_db, tmp_path, monkeypatch):
    """Enough total samples, but all old → must refuse instead of mis-tuning."""
    old = (datetime.now() - timedelta(days=90)).strftime('%Y-%m-%d')
    _seed([_row(report_date=old, rank=i, code=f'{i:06d}', score=80 + i % 10,
                quant_score=90, chase_risk=30, rsi=50, return_5d=1.0 + i % 3)
           for i in range(40)])
    monkeypatch.setattr(ab, 'SCORING_RUNTIME_CONFIG', str(tmp_path / "cfg.json"))
    _verified_optimizer_input(monkeypatch)

    res = ab.optimize_scoring_config(days_back=120, min_samples=30,
                                     recent_days=45, min_recent=12)
    assert res['applied'] is False
    assert res['reason'].startswith('stale_or_insufficient_recent_returns')


def test_update_returns_incremental_fills_missing_10d(tmp_db, monkeypatch):
    """Incremental (non-recompute) must re-touch a row missing only return_10d —
    the case the old `return_5d.isna()` gate skipped.

    report_date 取相对当前的日期(原硬编码 2026-03-02 会随时间漂出 days_back
    窗口,与存储层无关地失败)。"""
    rd = datetime.now() - timedelta(days=40)
    _seed([_row(report_date=rd.strftime('%Y-%m-%d'), rank=1, code='000001', score=80,
                return_1d=1.0, return_3d=2.0, return_5d=3.0, return_10d=None)])

    def fake_ensure(code, beg, end, throttle=0.0):
        return pd.DataFrame([
            {'timestamps': (rd + timedelta(days=i + 1)).strftime('%Y-%m-%d 00:00:00'),
             'open': 10 + i, 'high': 10 + i, 'low': 10 + i, 'close': 10 + i}
            for i in range(12)  # 12 forward bars, enough for 10d
        ])
    monkeypatch.setattr(ohlcv_fetch, 'ensure_daily', fake_ensure)

    ab.update_returns(days_back=120, recompute_all=False, throttle=0)
    out = btr.load_df()
    assert pd.notna(out.loc[0, 'return_10d'])  # previously-missing horizon now filled


def test_optimizer_runs_and_deweights_inverted_quant(tmp_db, tmp_path, monkeypatch):
    """Inverted quant stages a real dynamic-profile proposal, never activates it."""
    rows = []
    for i in range(40):
        d = (datetime.now() - timedelta(days=10 + (i % 20))).strftime('%Y-%m-%d')
        q = 50 + (i % 11) * 5           # 50..100
        ret = 8.0 - 0.12 * q + (i % 3)  # strong negative quant↔return relationship
        rows.append(_row(report_date=d, rank=i, code=f'{i:06d}', score=70 + i % 20,
                         quant_score=q, chase_risk=40, rsi=55, return_5d=ret))
    _seed(rows)
    cfg = tmp_path / "cfg.json"
    monkeypatch.setattr(ab, 'SCORING_RUNTIME_CONFIG', str(cfg))
    monkeypatch.setenv('KRONOS_SCORING_CONFIG', str(cfg))
    _verified_optimizer_input(monkeypatch)
    cfg.write_text('{"rating_thresholds":{"S":90}}', encoding='utf-8')

    res = ab.optimize_scoring_config(days_back=120, min_samples=30,
                                     recent_days=45, min_recent=12)
    assert res['applied'] is False
    assert res['staged'] is True
    assert any('quant' in s for s in res['signals'])
    import json
    assert json.loads(cfg.read_text()) == {'rating_thresholds': {'S': 90}}
    written = json.loads(Path(res['candidate_path']).read_text(encoding='utf-8'))
    assert written['dynamic_weight_profiles']['base']['quantitative'] < 0.25
    assert written['dynamic_weight_profiles']['bottom_start']['quantitative'] < 0.18
    assert written['status'] == 'candidate' and written['schema_version'] == 2
    assert 'factor_corr_5d' in written and 'newest_return_age_days' in written


def test_save_recommendations_replaces_same_day(tmp_db):
    """save_recommendations 走 SQLite:同日重跑 = 整日替换,不产生重复行。"""
    def _stock(code, name, score):
        return {
            'stock_code': code, 'stock_name': name,
            'scoring_result': {'total_score': score, 'scores': {}, 'details': {}},
        }
    ab.save_recommendations([_stock('000001', 'A', 88)], report_date='2026-07-09')
    ab.save_recommendations([_stock('600519', 'B', 90), _stock('000002', 'C', 82)],
                            report_date='2026-07-09')
    out = btr.load_df()
    assert len(out) == 2
    assert set(out['code']) == {'600519', '000002'}
    assert list(out['rank']) == [1, 2]


def _forward_bars(count):
    return pd.DataFrame([
        {'timestamps': day.strftime('%Y-%m-%d 00:00:00'), 'open': 10.0,
         'high': 12.0, 'low': 9.0, 'close': 11.0}
        for day in pd.bdate_range('2026-03-03', periods=count)
    ])


def test_recomputed_partial_window_clears_old_long_horizons(tmp_db, monkeypatch):
    _seed([_row(report_date='2026-03-02', code='000001', buy_price=20.0,
                return_5d=99.0, return_10d=199.0)])
    monkeypatch.setattr(ohlcv_fetch, 'ensure_daily', lambda *a, **kw: _forward_bars(3))

    ab.update_returns(recompute_all=True, throttle=0)

    out = btr.load_df().iloc[0]
    assert out.buy_price == 10.0
    assert out.return_3d == pytest.approx(10.0)
    assert pd.isna(out.return_5d) and pd.isna(out.return_10d)


@pytest.mark.parametrize('hour,completed_10d', [(14, False), (15, True)])
def test_update_returns_uses_completed_shanghai_bars_only(tmp_db, monkeypatch, hour, completed_10d):
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 3, 16, hour, 30, tzinfo=tz)

    monkeypatch.setattr(ab, 'datetime', FrozenDatetime)
    _seed([_row(report_date='2026-03-02', code='000001')])
    # Day 10 is March 16; the provider also supplies a future March 17 bar.
    monkeypatch.setattr(ohlcv_fetch, 'ensure_daily', lambda *a, **kw: _forward_bars(11))

    ab.update_returns(recompute_all=True, throttle=0)

    out = btr.load_df().iloc[0]
    assert pd.notna(out.return_5d)
    assert bool(pd.notna(out.return_10d)) is completed_10d


def test_return_fill_preserves_concurrent_rescore(tmp_db, monkeypatch):
    _seed([_row(report_date='2026-03-02', code='000001', score=80)])

    def fetch(*args, **kwargs):
        btr.replace_day('2026-03-02', [_row(code='000001', score=95)])
        return _forward_bars(10)

    monkeypatch.setattr(ohlcv_fetch, 'ensure_daily', fetch)
    ab.update_returns(recompute_all=True, throttle=0)
    out = btr.load_df().iloc[0]
    assert out.score == 95
    assert out.return_10d == pytest.approx(10.0)


def test_return_fill_does_not_restore_removed_recommendation(tmp_db, monkeypatch):
    _seed([_row(report_date='2026-03-02', code='000001', score=80)])

    def fetch(*args, **kwargs):
        btr.replace_day('2026-03-02', [_row(code='000002', score=95)])
        return _forward_bars(10)

    monkeypatch.setattr(ohlcv_fetch, 'ensure_daily', fetch)
    ab.update_returns(recompute_all=True, throttle=0)
    assert list(btr.load_df().code) == ['000002']


def test_optimizer_does_not_treat_chase_risk_as_dimension_score(tmp_db, tmp_path, monkeypatch):
    _seed([_row(report_date=(datetime.now() - timedelta(days=10 + i % 20)).strftime('%Y-%m-%d'),
                code=f'{i:06d}', score=80, quant_score=70, sector_score=50,
                tech_score=50, rsi=50, chase_risk=i + 1, return_5d=(i + 1) / 10)
           for i in range(40)])
    monkeypatch.setattr(ab, 'SCORING_RUNTIME_CONFIG', str(tmp_path / 'cfg.json'))
    _verified_optimizer_input(monkeypatch)

    result = ab.optimize_scoring_config()

    assert result['applied'] is False
    assert not (tmp_path / 'cfg.json').exists()


def test_optimizer_rejects_unverified_training_returns(tmp_db, tmp_path, monkeypatch):
    _seed([_row(report_date=(datetime.now() - timedelta(days=10 + i % 20)).strftime('%Y-%m-%d'),
                code=f'{i:06d}', quant_score=i, return_5d=-float(i)) for i in range(40)])
    monkeypatch.setattr(ab, 'SCORING_RUNTIME_CONFIG', str(tmp_path / 'cfg.json'))
    monkeypatch.setattr(btr, 'load_decisions_df', btr.load_df)
    result = ab.optimize_scoring_config()
    assert result['applied'] is False
    assert result['reason'] == 'unverified_training_returns'
    assert not (tmp_path / 'cfg.json.candidate.json').exists()


def test_report_does_not_gate_short_horizons_on_five_day_maturity(tmp_db, tmp_path, monkeypatch):
    _seed([
        _row(report_date='2026-03-02', code='000001', score=80,
             return_1d=2.0, return_3d=6.0, return_5d=10.0),
        _row(report_date='2026-03-06', code='000002', score=90,
             return_1d=10.0, return_3d=2.0),
    ])
    monkeypatch.setattr(ab, 'BACKTEST_DIR', str(tmp_path))
    monkeypatch.setattr(ab, 'BACKTEST_REPORT_DIR', str(tmp_path / 'reports'))

    report = Path(ab.generate_backtest_report()).read_text()

    assert '| 1日收益 | +6.00%' in report
    assert '| 3日收益 | +4.00%' in report
    assert '| 5日收益 | +10.00%' in report
    assert '1日=2条，3日=2条，5日=1条，10日=0条' in report
    assert '| 牛股率 |' not in report  # no completed 10-day observations


def test_report_can_show_first_completed_day_without_any_five_day_data(tmp_db, tmp_path, monkeypatch):
    _seed([_row(report_date='2026-03-02', code='000001', score=80, return_1d=3.0)])
    monkeypatch.setattr(ab, 'BACKTEST_DIR', str(tmp_path))
    monkeypatch.setattr(ab, 'BACKTEST_REPORT_DIR', str(tmp_path / 'reports'))

    report = Path(ab.generate_backtest_report()).read_text()

    assert '| 1日收益 | +3.00%' in report
    assert '暂无收益数据' not in report
    assert '已有收益数据**: 1 条' in report
