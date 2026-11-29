import hashlib
import json
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from data_store.schema import migrate
from scripts.reconcile_backtest_history import build_bundle, apply_bundle


def _source(path, *, verified=False, locked=False):
    with sqlite3.connect(path) as conn:
        migrate(conn)
        conn.execute("INSERT INTO backtest_recommendation(report_date,code,item_rank,name,score,return_5d) "
                     "VALUES('2026-06-12','600001',1,'X',90,99)")
        days = ['20260612', '20260615', '20260616', '20260617', '20260618', '20260619']
        conn.executemany('INSERT INTO trade_calendar(cal_date,is_open) VALUES(?,1)', [(day,) for day in days])
        for index, day in enumerate(days[1:]):
            iso = f'{day[:4]}-{day[4:6]}-{day[6:]}'
            closing = 9 if locked and index == 4 else 10 + index
            op = closing if locked and index == 4 else 10
            hi = closing if locked and index == 4 else max(11, closing)
            lo = closing if locked and index == 4 else 9
            conn.execute("INSERT INTO ohlcv(code,frequency,ts,open,high,low,close,volume,amount,source,adjustment,batch_id,fetched_at) "
                         "VALUES('600001','1d',?,?,?,?,?,100,1000,?,?,?,?)",
                         (iso+' 00:00:00', op, hi, lo, closing,
                          'eastmoney' if verified else None, 'qfq' if verified else 'unknown',
                          'batch-1' if verified else None, '2026-06-20T00:00:00'))


def test_unknown_prices_remain_diagnostics_and_bundle_is_idempotent(tmp_path):
    source = tmp_path / 'source.sqlite'
    _source(source)
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    bundle = build_bundle(source, tmp_path / 'bundles', '2026-06-20')
    assert bundle == build_bundle(source, tmp_path / 'bundles', '2026-06-20')
    payload = json.loads((bundle / 'payload.json').read_text())
    five = next(row for row in payload['rows'] if row['horizon'] == 5)
    assert five['diagnostic_mark'] == pytest.approx(40)
    assert five['validated_return'] is None
    assert five['price_basis_status'] == 'unknown_adjustment'
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before


def test_verified_price_mark_does_not_claim_locked_exit_fill(tmp_path):
    source = tmp_path / 'source.sqlite'
    _source(source, verified=True, locked=True)
    bundle = build_bundle(source, tmp_path / 'bundles', '2026-06-20')
    five = next(row for row in json.loads((bundle / 'payload.json').read_text())['rows'] if row['horizon'] == 5)
    assert five['validated_return'] == pytest.approx(-10)
    assert five['execution_status'] == 'exit_unresolved'
    assert five['realized_return'] is None


def test_apply_backs_up_preserves_main_table_and_health_reads_audit(tmp_path, monkeypatch):
    from data_store import connection, backtest_recommendation_repo as btr
    from webui.services.scoring_health_service import ScoringHealthService
    source = tmp_path / 'source.sqlite'
    _source(source)
    bundle = build_bundle(source, tmp_path / 'bundles', '2026-06-20')
    target = tmp_path / 'copy.sqlite'
    with sqlite3.connect(source) as original, sqlite3.connect(target) as copy:
        original.backup(copy)
    result = apply_bundle(bundle, target)
    assert result['applied'] is True
    assert Path(result['backup']).is_file()
    assert apply_bundle(bundle, target)['reason'] == 'already_applied'
    with sqlite3.connect(target) as conn:
        assert conn.execute('SELECT return_5d FROM backtest_recommendation').fetchone()[0] == 99
    monkeypatch.setenv('KRONOS_SQLITE_PATH', str(target))
    connection.reset_for_testing()
    try:
        frame = btr.load_decisions_df()
        assert frame.return_5d.isna().all()
        assert frame.legacy_return_5d.iloc[0] == 99
        assert not frame.return_5d_verified.any()
        health = ScoringHealthService([tmp_path]).health()
        assert health['baseline']['full']['evaluable'] == 0
        assert health['outcome_coverage']['price_basis'] == 'published strict audit sidecar'
        from datetime import datetime
        from scripts.opportunity_report_generator import OpportunityReportGenerator
        report = OpportunityReportGenerator.__new__(OpportunityReportGenerator)
        monkeypatch.setattr(report, '_compute_backtest_report_cutoff', lambda *args, **kwargs: datetime(2026, 6, 20))
        report_frame, _, _, _ = report._prepare_backtest_history(datetime(2026, 6, 20))
        assert report_frame.return_5d.isna().all()
        assert report_frame.legacy_return_5d.iloc[0] == 99
    finally:
        connection.reset_for_testing()


def test_apply_rejects_modified_bundle(tmp_path):
    source = tmp_path / 'source.sqlite'
    _source(source, verified=True)
    bundle = build_bundle(source, tmp_path / 'bundles', '2026-06-20')
    (bundle / 'payload.json').write_text('{}')
    with pytest.raises(ValueError, match='content changed'):
        apply_bundle(bundle, source)


def test_apply_rejects_different_recommendation_history(tmp_path):
    source = tmp_path / 'source.sqlite'
    _source(source)
    bundle = build_bundle(source, tmp_path / 'bundles', '2026-06-20')
    with sqlite3.connect(source) as conn:
        conn.execute('UPDATE backtest_recommendation SET score=80')
    with pytest.raises(ValueError, match='differs'):
        apply_bundle(bundle, source)


@pytest.mark.parametrize('column,value', [('fetched_at', None), ('batch_id', None), ('source', 'unknown')])
def test_incomplete_provenance_cannot_certify_prices(tmp_path, column, value):
    source = tmp_path / 'source.sqlite'
    _source(source, verified=True)
    with sqlite3.connect(source) as conn:
        conn.execute(f'UPDATE ohlcv SET {column}=?', (value,))
    bundle = build_bundle(source, tmp_path / 'bundles', '2026-06-20')
    rows = json.loads((bundle / 'payload.json').read_text())['rows']
    assert all(row['validated_return'] is None for row in rows)


def test_rebuild_detects_modified_review_report(tmp_path):
    source = tmp_path / 'source.sqlite'
    _source(source)
    bundle = build_bundle(source, tmp_path / 'bundles', '2026-06-20')
    (bundle / 'corrected_report.md').write_text('tampered')
    with pytest.raises(ValueError, match='content changed'):
        build_bundle(source, tmp_path / 'bundles', '2026-06-20')
