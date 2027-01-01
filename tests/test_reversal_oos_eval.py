"""双方案独立账本、历史一致性和自然月边界。"""
import datetime as dt
import io
import json
from copy import deepcopy
from dataclasses import replace

import pytest

from analysis.screener_portfolio import Quote
from scripts import reversal_oos_eval as study


def _data(start, end):
    first, last = map(dt.date.fromisoformat, (start, end))
    data = []
    for i in range((last-first).days+1):
        day = first + dt.timedelta(days=i)
        if day.weekday() >= 5:
            continue
        px = 10 + .01*(len(data) % 20)
        prev = data[-1]['quotes']['a'].close if data else 10.
        q = Quote('样本', px, 100*(px/prev-1), prev, prev*1.1, prev*.9,
                  20, 1, True, open=px-.05, volume=5000,
                  industry='同行', theme='行业主题', returns=(-4., 4.)*10)
        data.append(dict(day=day.isoformat(), index=100., quotes={'a':q}, signals=[{'a':'反转'}],
                         available=[True], regime='neutral'))
    return data


def test_two_fixed_accounts_execution_and_budget():
    frames = _data('2025-09-16', '2025-10-31')
    original = deepcopy(frames)
    rows = study.evaluate(iter(frames))
    assert [r['name'] for r in rows] == ['6日收买开卖', '10日收买收卖']
    for row, period, side in zip(rows, (6, 10), ('open', 'close')):
        assert (row['period'], row['buy'], row['sell']) == (period, 'close', side)
        assert row['checked']['passed']
        trade = row['report']['trades'][-1]
        assert trade['buy'] == frames[1]['day'] and trade['entry'] == frames[1]['quotes']['a'].close
        assert trade['sell'] == frames[1+period]['day']
        assert trade['exit'] == getattr(frames[1+period]['quotes']['a'], side)
    assert frames == original and study.LEG['period'] == 5
    assert rows[0]['report']['trades'][-1]['qty'] == rows[1]['report']['trades'][-1]['qty']
    assert study.evaluate(frames, risk_period=10)[1]['report']['trades'][-1]['qty'] < rows[1]['report']['trades'][-1]['qty']
    json.dumps(rows, allow_nan=False)


def test_missing_theme_exposure_can_be_stressed_without_changing_defaults():
    frames = _data('2025-09-16', '2025-09-17')
    for row in frames:
        quote = row['quotes']['a']
        row['quotes'] = {k: replace(quote, industry=k, theme='', returns=()) for k in 'abcde'}
        row['signals'] = [{k: '反转' for k in row['quotes']}]
    original = study.evaluate(frames)
    assert [r['checked']['total']['max_positions'] for r in original] == [3, 3]
    relaxed = study.evaluate(frames, theme_cap=100)
    assert [r['checked']['total']['max_positions'] for r in relaxed] == [5, 5]
    assert study.evaluate(frames, theme_cap=None) == original
    assert study.RULES['theme_cap'] == 30
    with pytest.raises(ValueError):
        study.evaluate(frames, theme_cap=101)


def test_partial_years_restart_at_first_signal_and_forward_cost():
    frames = _data('2024-09-16', '2025-01-31')
    years = study.evaluate_years(frames, fee=.5)
    assert list(years) == ['2024', '2025']
    for year, results in years.items():
        subset = [f for f in frames if f['day'].startswith(year)]
        assert results == study.evaluate(subset, fee=.5)
        for row in results:
            assert row['report']['curve'][0]['cash'] == study.CAPITAL
            assert row['report']['curve'][0]['positions'] == 0
            assert row['report']['trades'][-1]['signal'] == subset[0]['day']


def test_rolling_calendar_and_closed_sample_boundaries():
    frames = _data('2024-12-01', '2025-12-31')
    windows = study.rolling(frames)
    assert [(w['start'], w['end']) for w in windows] == [
        ('2024-12-02', '2025-11-28'), ('2025-01-01', '2025-12-31')]
    assert len(windows[0]['rows']) == 2
    expected = study.evaluate([f for f in frames if f['day'].startswith('2025')])
    for row, full in zip(windows[1]['rows'], expected):
        assert set(row) == {'period', 'name', 'n', 'wins', 'win_rate', 'account_return', 'max_dd'}
        for key in ('n', 'wins', 'win_rate', 'account_return', 'max_dd'):
            assert row[key] == full['checked']['total'][key]
    assert study.rolling([f for f in frames if f['day'][:7] != '2025-06']) == []
    assert study.rolling(frames, 14) == []
    assert study.rolling([]) == []
    with pytest.raises(ValueError):
        study.rolling(frames, True)
    with pytest.raises(ValueError):
        study.evaluate_years(frames[::-1])


@pytest.mark.parametrize('field', ['trades', 'curve', 'summary'])
def test_prior_matches_content_not_names_or_order(monkeypatch, field):
    rows = study.evaluate(_data('2025-01-01', '2025-01-31'))
    archive = dict(details=[dict(row, name='旧标题') for row in reversed(deepcopy(rows))])

    def opened(path, *args, **kwargs):
        assert path.as_posix() == 'history/horizon/main.json.gz'
        return io.StringIO(json.dumps(archive))

    monkeypatch.setattr(study.gzip, 'open', opened)
    assert study.verify_prior(rows, 'history') is True
    archive['details'][0]['report'][field] = None
    with pytest.raises(ValueError, match=field):
        study.verify_prior(rows, 'history')
    archive['details'].append(archive['details'][0])
    with pytest.raises(ValueError, match='重复'):
        study.verify_prior(rows, 'history')
