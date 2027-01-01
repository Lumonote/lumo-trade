"""工作台的历史名单接口只使用临时归档，不读本机研究数据。"""
import gzip
import json

import pytest

from webui.services import reversal_opportunity as service


@pytest.fixture
def archive(tmp_path, monkeypatch):
    path = tmp_path.resolve() / 'opportunities.json.gz'
    monkeypatch.setattr(service, '_ARCHIVE', path)
    yield path
    service._read.cache_clear()


def _write(path, *days):
    with gzip.open(path, 'wt', encoding='utf-8') as stream:
        json.dump({'days': list(days)}, stream, ensure_ascii=False)


def _day(day, *qualified):
    plans = []
    for period in (6, 10):
        picks = []
        if period in qualified:
            picks.append(dict(code='000001', name='样本甲', status='入选', reasons=['20日上涨']))
        plans.append(dict(period=period, qualified=len(picks), n=len(picks), candidates=picks))
    return dict(day=day, plans=plans, regime='neutral', level=1, source='离线测试', index=3000.)


def test_latest_keeps_empty_signals_and_period_specific_previous_dates(archive):
    oldest = _day('2025-01-02', 10)
    middle = _day('2025-01-03', 6)
    latest = _day('2025-01-06')
    _write(archive, middle, latest, oldest)
    result = service.review()
    assert result['available'] and result['day'] == latest['day']
    assert result['dates'] == [latest['day'], middle['day'], oldest['day']]
    assert result['plans'] == latest['plans']
    assert result['previous'] == {'6': middle['day'], '10': oldest['day']}
    assert result['previous_feedback'] == {}
    selected = service.review(middle['day'])
    assert selected['day'] == middle['day'] and selected['plans'] == middle['plans']
    assert selected['previous'] == {'10': oldest['day']}
    assert service.review(oldest['day'])['previous'] == {}


def test_previous_observation_uses_period_and_original_candidates(archive):
    six = _day('2025-01-02', 6)
    ten = _day('2025-01-03', 10)
    for i, row in enumerate([six, ten]):
        plan = row['plans'][i]
        plan.update(feedback_ok=True, feedback_return=.012, market_ok=False, qualified=0)
        plan['candidates'][0]['status'] = '市场过滤'
    empty = _day('2025-01-06')
    empty['plans'][0].update(feedback_ok=True, feedback_return=.10)
    _write(archive, ten, six, empty, _day('2025-01-07'))
    result = service.review()
    assert result['previous'] == {}
    assert result['previous_feedback'] == {'6': six['day'], '10': ten['day']}
    assert service.review(ten['day'])['previous_feedback'] == {'6': six['day']}
    assert service.review(six['day'])['previous_feedback'] == {}


@pytest.mark.parametrize('regime,ok,change', [
    ('halt', True, .1), ('neutral', False, .1), ('neutral', True, None),
    ('neutral', True, -.1), ('neutral', True, 0), ('neutral', True, '0.2'),
])
def test_observation_fail_closed_does_not_change_standard_selection(archive, regime, ok, change):
    row = _day('2025-01-02', 6)
    row['regime'] = regime
    row['plans'][0].update(feedback_ok=ok, feedback_return=change)
    _write(archive, row, _day('2025-01-03'))
    result = service.review()
    assert result['previous_feedback'] == {}
    assert result['previous'] == {'6': row['day']}


@pytest.mark.parametrize('day', ['../data', '20250102', '2025-02-29', '2025-01-02T12:00', '2025-01-04'])
def test_invalid_or_absent_date_does_not_fall_back_to_latest(archive, day):
    _write(archive, _day('2025-01-02', 6))
    with pytest.raises(ValueError):
        service.review(day)


def test_missing_corrupt_and_replaced_archives(archive):
    missing = service.review()
    assert not missing['available'] and 'scripts.reversal_walkforward' in missing['message']
    archive.write_bytes(b'broken gzip')
    assert not service.review()['available']
    _write(archive, _day('2025-01-02', 6))
    assert service.review()['day'] == '2025-01-02'
    updated = archive.with_name('updated.json.gz')
    _write(updated, _day('2025-01-03', 6))
    updated.replace(archive)
    assert service.review()['day'] == '2025-01-03'


@pytest.mark.parametrize('days', [
    [],
    [_day('2025-01-02'), _day('2025-01-02')],
    [_day('2025-02-29')],
    [dict(_day('2025-01-02'), plans=[])],
    [dict(_day('2025-01-02'), plans=[dict(period=6, candidates=[])] * 2)],
])
def test_reject_ambiguous_or_incomplete_snapshots(archive, days):
    _write(archive, *days)
    assert not service.review()['available']


def test_archive_symlink_cannot_redirect_reader(archive):
    other = archive.with_name('other.json.gz')
    _write(other, _day('2025-01-02', 6))
    try:
        archive.symlink_to(other)
    except OSError:
        pytest.skip('当前文件系统不支持符号链接')
    assert not service.review()['available']
