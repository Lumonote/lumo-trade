"""跨周期工作台只读归档，测试不接触真实研究文件或用户账户。"""
import gzip
import json

import pytest

from webui.services import cycle_research as service


@pytest.fixture
def archive(tmp_path, monkeypatch):
    path = tmp_path.resolve() / 'review.json.gz'
    monkeypatch.setattr(service, '_ARCHIVE', path)
    yield path
    service._read.cache_clear()


def _write(path, data):
    with gzip.open(path, 'wt', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=False)


def sample():
    names = dict(base='原组合', rank='排序', low_vol='低波动', leader='回调', mix='组合',
                 adapt='市场切换', rolling='逐年选择')
    styles = ['强势反转', '低波动稳健', '龙头回调']
    candidates = [dict(code=f'{i:06}', name=f'样本{i}', industry='制造', style=styles[(i-1) % 3],
                       score=None if i == 1 else 100-i, reason='观察规则') for i in range(1, 9)]
    summaries, days = [], []
    for year in range(2023, 2027):
        source = '资金分项' if year < 2025 else '东财'
        for key in names:
            metrics = dict(n=0, win_rate=None, account_return=0., max_dd=0., end_value=100000.,
                           capital_utilization=0.)
            summaries.append(dict(year=str(year), source=source, plan=key, train_end=f'{year-1}-12-31',
                                  params='年度规则', summary=metrics))
        plans = {key: dict(params='按原榜' if key == 'base' else '相对排序',
                          candidates=[] if key == 'base' and year > 2023 else candidates) for key in names}
        days.append(dict(day=f'{year}-01-05', source=source, regime='neutral', plans=plans))
    return dict(names=names, years=summaries, days=days[::-1])


def test_archive_drives_periods_and_preserves_combined_order(archive):
    data = sample()
    _write(archive, data)
    latest = service.review()
    assert latest['available'] and latest['day'] == '2026-01-05'
    assert latest['dates'] == [row['day'] for row in data['days']]
    assert latest['names'] == data['names']
    assert len(latest['years']) == 28 and latest['years'][0]['summary']['win_rate'] is None
    assert latest['source'] == '东财'
    assert latest['previous']['base'] == '2023-01-05'
    assert latest['previous']['rolling'] == '2025-01-05'
    assert latest['plans']['base']['candidates'] == []
    stocks = latest['plans']['rolling']['candidates']
    assert [s['rank'] for s in stocks] == list(range(1, 9))
    assert [s['style_rank'] for s in stocks] == [1, 1, 1, 2, 2, 2, 3, 3]
    assert [s['code'] for s in stocks[:5]] == [f'{i:06}' for i in range(1, 6)]
    assert stocks[0]['score'] is None and stocks[1]['score'] == 98
    oldest = service.review('2023-01-05')
    assert oldest['source'] == '资金分项' and oldest['previous'] == {}
    assert len(oldest['plans']['base']['candidates']) == 8


@pytest.mark.parametrize('day', ['../outside', '2025-02-29', '2025-01-05T10:45', '20250105', '2026-01-06'])
def test_bad_date_never_falls_back_to_latest_or_another_path(archive, day):
    _write(archive, sample())
    with pytest.raises(ValueError):
        service.review(day)


def test_archive_unavailable_and_atomic_refresh(archive):
    assert 'scripts.portfolio_cycles' in service.review()['message']
    archive.write_bytes(b'not-gzip')
    assert service.review()['available'] is False
    data = sample()
    _write(archive, data)
    assert service.review()['available']
    next_file = archive.with_name('new.json.gz')
    data['days'][0]['day'] = '2026-01-06'
    _write(next_file, data)
    next_file.replace(archive)
    assert service.review()['day'] == '2026-01-06'


@pytest.mark.parametrize('mutate', [
    lambda data: data['days'].append(data['days'][0]),
    lambda data: data['years'].append(data['years'][0]),
    lambda data: data['years'].pop(),
    lambda data: data['days'][0]['plans'].pop('rolling'),
    lambda data: data['days'][0]['plans']['rolling']['candidates'][0].update(code='600000,600001'),
])
def test_inconsistent_or_invalid_inputs_not_displayed(archive, mutate):
    data = sample()
    mutate(data)
    _write(archive, data)
    assert service.review()['available'] is False


def test_symlinks_do_not_redirect_archive(archive):
    elsewhere = archive.with_name('other.json.gz')
    _write(elsewhere, sample())
    try:
        archive.symlink_to(elsewhere)
    except OSError:
        pytest.skip('文件系统不支持符号链接')
    assert not service.review()['available']
