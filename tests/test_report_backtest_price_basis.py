from datetime import datetime

import pandas as pd
import pytest

from data_store import connection, backtest_recommendation_repo
from data_store.price_provenance import stamp_prices
from scripts.opportunity_report_generator import OpportunityReportGenerator


@pytest.fixture
def report(tmp_path, monkeypatch):
    monkeypatch.setenv('KRONOS_SQLITE_PATH', str(tmp_path / 'report.sqlite'))
    connection.reset_for_testing()
    connection.get_conn().executemany('INSERT INTO trade_calendar(cal_date,is_open) VALUES(?,1)',
                                     [(day,) for day in ('20260612', '20260615', '20260616')])
    gen = OpportunityReportGenerator.__new__(OpportunityReportGenerator)
    yield gen
    connection.reset_for_testing()


def _prices(verified=True):
    frame = pd.DataFrame({'timestamps': pd.to_datetime(['2026-06-12', '2026-06-15', '2026-06-16']),
                          'open': [10, 10, 10], 'high': [11, 11, 12], 'low': [9, 9, 9],
                          'close': [10, 10, 12], 'volume': [100, 100, 100]})
    return stamp_prices(frame, 'eastmoney', 'qfq') if verified else frame


def test_repeat_report_mark_requires_price_provenance(report, monkeypatch):
    monkeypatch.setattr(report, '_load_price_history', lambda code: _prices(False))
    assert report._post_selection_mark('600001', '2026-06-12', datetime(2026, 6, 16, 16)) is None


def test_report_mark_excludes_unfinished_daily_bar(report, monkeypatch):
    monkeypatch.setattr(report, '_load_price_history', lambda code: _prices())
    mark = report._post_selection_mark('600001', '2026-06-12', datetime(2026, 6, 16, 14))
    assert mark['ret'] == 0
    assert mark['exit_date'] == '2026-06-15'
    assert mark['execution_status'] == 'daily_bar_fill_unverified'


def test_report_mark_requires_exact_next_session(report, monkeypatch):
    monkeypatch.setattr(report, '_load_price_history', lambda code: _prices().drop(index=1))
    assert report._post_selection_mark('600001', '2026-06-12', datetime(2026, 6, 16, 16)) is None


def test_report_mark_keeps_blocked_exit_as_unresolved(report, monkeypatch):
    frame = _prices()
    frame.loc[2, ['open', 'high', 'low', 'close']] = 9
    monkeypatch.setattr(report, '_load_price_history', lambda code: frame)
    mark = report._post_selection_mark('600001', '2026-06-12', datetime(2026, 6, 16, 16))
    assert mark['ret'] == pytest.approx(-10)
    assert mark['execution_status'] == 'exit_unresolved'


def test_missing_calendar_does_not_invent_weekday_cutoff(report, monkeypatch):
    monkeypatch.setattr(backtest_recommendation_repo, 'decision_calendar', lambda: [])
    assert report._compute_backtest_report_cutoff(datetime(2026, 6, 16)) is None
