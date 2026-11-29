import pandas as pd

from analysis.recommendation_decisions import select_latest_decisions


CALENDAR = ['20260612', '20260615', '20260616']


def test_complete_report_replaces_previous_without_looking_at_returns():
    frame = pd.DataFrame([
        {'report_date': '2026-06-12', 'code': '600001', 'return_5d': 90},
        {'report_date': '2026-06-12', 'code': '600002', 'return_5d': 80},
        {'report_date': '2026-06-14', 'code': '600003', 'return_5d': None},
    ])
    result = select_latest_decisions(frame, CALENDAR)
    assert result.code.tolist() == ['600003']
    assert result.entry_date.tolist() == ['2026-06-15']
    assert result.return_5d.isna().all()


def test_empty_latest_report_replaces_old_portfolio():
    frame = pd.DataFrame([{'report_date': '2026-06-12', 'code': '600001'}])
    result = select_latest_decisions(frame, CALENDAR, ['2026-06-14'])
    assert result.empty
    assert result.attrs['decision_coverage']['empty_decision_days'] == 1


def test_unknown_calendar_is_explicit_and_never_invents_a_weekday():
    frame = pd.DataFrame([{'report_date': day, 'code': '600001'}
                          for day in ['2026-06-12', '2026-06-14']])
    result = select_latest_decisions(frame)
    assert len(result) == 2
    assert result.entry_date.isna().all()
    assert result.attrs['decision_coverage']['unresolved_entry_rows'] == 2


def test_supplied_entry_dates_use_same_whole_report_rule():
    frame = pd.DataFrame([{'report_date': day, 'entry_date': '20260615', 'code': code}
                          for day, code in [('2026-06-12', '600001'), ('2026-06-14', '600002')]])
    assert select_latest_decisions(frame).code.tolist() == ['600002']


def test_duplicate_code_only_deduped_within_selected_report():
    frame = pd.DataFrame([{'report_date': '2026-06-14', 'code': '1.SZ', 'return_5d': 1},
                          {'report_date': '2026-06-14', 'code': '000001', 'return_5d': None}])
    result = select_latest_decisions(frame, CALENDAR)
    assert len(result) == 1 and result.return_5d.isna().all()
