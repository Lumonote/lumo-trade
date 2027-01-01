"""历史热点补数，使用离线接口和独立临时库。"""
import gzip
import json
import sqlite3

import pytest

from scripts import reversal_hot as hot


def _row(n, pct, group='概念', day='20250102', net=None):
    return dict(trade_date=day, ts_code=f'BK{n:04}.DC', name=f'板块{n}', pct_change=pct,
                net_amount=net, content_type=group)


def test_two_sources_share_day_rank_and_quota():
    rows = [_row(n, n) for n in range(1, 11)]
    rows += [_row(n, n, '行业') for n in range(11, 16)]
    rows += [_row(16, 100, '地域'), _row(17, 90, day='20250103'), _row(18, None),
             _row(19, 10, net=1)]
    selected = hot.choose(hot.ranking('20250102', rows))
    assert [r['code'] for r in selected] == [f'BK{n:04}' for n in (15, 14, 13, 19, 10, 9, 8, 7, 6, 5)]
    assert [r['rank'] for r in selected] == list(range(1, 11))
    assert selected[-1]['net'] is None


def test_truncated_oldest_date_is_fetched_again_and_cache_reused(tmp_path, monkeypatch):
    monkeypatch.setattr(hot, 'CACHE', tmp_path)
    monkeypatch.setattr(hot, 'PAGE', 3)
    calls = []
    dates = ['20250102', '20250103', '20250106']

    def fetch(_name, **kwargs):
        calls.append(kwargs['end_date'])
        return [dict(trade_date=d, con_code=f'{n}.SH', ts_code=kwargs['ts_code'])
                for d, n in [(dates[2], 600003), ('20250104', 600004), (dates[1], 600002),
                             (dates[1], 600001)] if d <= calls[-1]][:3]

    result = hot.members('BK0001', dates, fetch)
    assert result == {'20250106': ['600003'], '20250103': ['600001', '600002'], '20250102': []}
    assert result == hot.members('BK0001', dates, fetch)
    assert calls == ['20250106', '20250103']


def test_wrong_member_day_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(hot, 'CACHE', tmp_path)
    with pytest.raises(ValueError, match='越界'):
        hot.members('BK0001', ['20250102'], lambda *a, **kw: [
            dict(trade_date='20260102', con_code='600111.SH', ts_code=kw['ts_code'])])


def test_build_preserves_archive_and_keeps_industry_gaps_separate(tmp_path, monkeypatch):
    monkeypatch.setattr(hot, 'ROOT', tmp_path)
    monkeypatch.setattr(hot, 'CACHE', tmp_path/'hot_cache')
    monkeypatch.setattr(hot, 'DB', tmp_path/'test.sqlite')
    with sqlite3.connect(hot.DB) as db:
        db.executescript("""
            CREATE TABLE market_daily(ts_code,trade_date,close);
            INSERT INTO market_daily VALUES ('000300.SH','20250102',1),('000300.SH','20250103',2);
            CREATE TABLE hot_sector_snapshot(id,trade_date,created_at,board_count,stock_count);
            INSERT INTO hot_sector_snapshot VALUES (1,'20250102','2025-01-02T15:00',10,1);
            INSERT INTO hot_sector_snapshot VALUES (2,'2025-01-02','2025-01-03T09:15',10,1);
            CREATE TABLE hot_sector_board(snapshot_id,board_code,board_name,board_rank,change_pct,main_net_inflow);
            CREATE TABLE hot_sector_stock(snapshot_id,board_code,code,stock_rank);
            INSERT INTO hot_sector_stock VALUES (1,'BK0001','600111',1);
        """)
        db.executemany('INSERT INTO hot_sector_board VALUES (1,?,?,?,?,?)',
                       [(f'BK{n:04}', f'主题{n}', n, 1, 1) for n in range(1, 11)])
    source = tmp_path/'source/moneyflow_ind_dc/20250103.json.gz'
    hot.save(source, [_row(n, n, '行业', day='20250103') for n in range(11, 14)])
    monkeypatch.setattr(hot, 'query', lambda *a, **kw: [
        dict(_row(n, n, day='20250103'), idx_type='概念板块') for n in range(1, 11)])

    def collect(requests, cache):
        for code, dates in requests.items():
            assert dates == {'20250103'}
            cache[code]['20250103'] = ['600123'] if int(code[2:]) <= 10 else []
        return []

    monkeypatch.setattr(hot, 'collect', collect)
    hot.build()
    with gzip.open(hot.ROOT/'hot.jsonl.gz') as file:
        first, second = map(json.loads, file)
    assert first['source'] == 'archive' and not first['complete']
    assert first['boards'][0]['stocks'] == ['600111']
    assert second['source'] == 'moneyflow_ind_dc+dc_index+dc_member+concept_fill'
    assert second['complete'] and all(b['net'] is None for b in second['boards'])
    with gzip.open(hot.CACHE/'original.jsonl.gz') as file:
        _, before = map(json.loads, file)
    assert not before['complete']
    assert [b['code'] for b in before['boards'] if not b['stocks']] == ['BK0013', 'BK0012', 'BK0011']
    summary = hot.read(hot.CACHE/'summary.json.gz')
    assert summary['missing_members'] == {'archive_empty': 9, 'no_dated_members': 3}
    assert summary['missing_types'] == {'archive': 9, '行业': 3}
