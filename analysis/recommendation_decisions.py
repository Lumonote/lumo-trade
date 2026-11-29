"""Select archived decisions using publication dates, never future return availability."""
from __future__ import annotations

import bisect
from collections.abc import Iterable

import pandas as pd


def _day(value) -> str | None:
    parsed = pd.to_datetime(str(value), errors='coerce')
    return None if pd.isna(parsed) else parsed.strftime('%Y-%m-%d')


def select_latest_decisions(frame: pd.DataFrame, calendar: Iterable[str] = (),
                            report_dates: Iterable[str] = ()) -> pd.DataFrame:
    """A newer complete report replaces the entire prior report for that entry.

    ``report_dates`` includes completed empty reports. Without a confirmed next
    session, retain that report under its own unresolved key and expose coverage;
    do not invent weekdays or select a report because its outcomes are available.
    """
    out = frame.copy()
    before = len(out)
    out['report_date'] = out['report_date'].map(_day)
    invalid_dates = int(out.report_date.isna().sum())
    out = out[out.report_date.notna()].copy()
    days = sorted({day for value in calendar if (day := _day(value)) is not None})
    reports = sorted(set(out.report_date).union(
        day for value in report_dates if (day := _day(value)) is not None))

    def entry(day):
        index = bisect.bisect_right(days, day)
        return days[index] if index < len(days) and days[0] <= day else None

    entry_by_report = {day: entry(day) for day in reports}
    if 'entry_date' in out.columns:
        for day, group in out.groupby('report_date'):
            supplied = {_day(v) for v in group.entry_date if pd.notna(v)} - {None}
            if len(supplied) == 1:
                candidate = supplied.pop()
                if candidate > day:
                    entry_by_report[day] = candidate
    keys = {day: entry_by_report[day] or 'unresolved:' + day for day in reports}
    latest = {}
    for day in reports:
        latest[keys[day]] = day
    keep = {day for day in reports if latest[keys[day]] == day}
    out = out[out.report_date.isin(keep)].copy()
    out['entry_date'] = out.report_date.map(entry_by_report)
    if 'code' in out.columns:
        out['code'] = out.code.astype(str).str.replace(r'\.0$', '', regex=True).str.split('.').str[0].str.zfill(6)
        out = out.drop_duplicates(['report_date', 'code'], keep='last')
    out = out.sort_values('report_date', kind='stable').reset_index(drop=True)
    out.attrs['decision_coverage'] = {
        'input_rows': before, 'selected_rows': len(out),
        'superseded_or_duplicate_rows': before - invalid_dates - len(out),
        'invalid_report_date_rows': invalid_dates,
        'unresolved_entry_rows': int(out.entry_date.isna().sum()),
        'decision_days': len(keep),
        'empty_decision_days': len(keep - set(out.report_date)),
        'selection': 'last complete report per next entry; whole-report replacement before outcomes',
        'calendar_verified': bool(days) and not out.entry_date.isna().any(),
    }
    return out
