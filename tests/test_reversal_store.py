"""离线行业排名与热点查询库。测试文件仅写入临时目录。"""
from contextlib import closing
import gzip
import json
import sqlite3

import pytest

from scripts import reversal_store


DAY = '2025-01-02'


def peer(day=DAY, archive=False):
    sw = {'000001': ['申万行业', -1.12, 657.6, .97]}
    old = {'000001': ['旧行业', .3, -126.2, .48]}
    coverage = dict(day=day, market=5010, funds=5300, valid=4700, original=int(archive),
                    sw=1, used=1, industry='archive' if archive else 'SW2', signals=0, uniform=1)
    return dict(coverage=coverage, ranked=old if archive else sw, sw=sw if archive else None)


def hot(day=DAY):
    return dict(day=day, source='archive', complete=True, created_at=day+'T20:02:00',
                boards=[dict(code=f'BK{i:04d}', name='板块'+str(i), rank=i, pct=1.2,
                             net=None if i == 1 else -810000, stocks=['600001','000001'])
                        for i in range(1,11)])


def seed(path, rankings, snapshots):
    (path / 'peers').mkdir(exist_ok=True)
    for item in rankings:
        name = item['coverage']['day'].replace('-','') + '.json.gz'
        with gzip.open(path / 'peers' / name, 'wt', encoding='utf-8') as f:
            json.dump(item, f)
    with gzip.open(path / 'hot.jsonl.gz', 'wt', encoding='utf-8') as f:
        for row in snapshots:
            f.write(json.dumps(row)+'\n')


def test_days_and_sources_and_reject_overwrite(tmp_path, capsys):
    other = '2025-01-03'
    partial = dict(hot(other), source='补建来源', boards=hot(other)['boards'][:2], complete=False)
    partial['boards'][0]['stocks'] = []
    samples = [peer(), peer(other, archive=True)]
    seed(tmp_path, samples, [hot(), partial])
    with gzip.open(tmp_path / 'manifest.json.gz', 'wt') as f:
        json.dump({'days':[row['coverage'] for row in samples]}, f)
    reversal_store.main(['-i', str(tmp_path), '-o', '实验.sqlite', '--expected-days', '2'])
    report = json.loads(capsys.readouterr().out)
    assert (report['days'],report['ranks'],report['hot_complete'],report['members']) == (2,3,1,22)
    path = tmp_path / '实验.sqlite'
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)) as db:
        assert db.execute("""SELECT day,code,industry,source,net_wan FROM peer_ranks
                             WHERE selected=1 ORDER BY day""").fetchall() == [
            (DAY,'000001','申万行业','SW2',657.6),(other,'000001','旧行业','archive',-126.2)]
        assert db.execute("SELECT COUNT(*) FROM peer_ranks WHERE source='SW2'").fetchone() == (2,)
        assert db.execute("""SELECT name,net_yuan,seq FROM hot_stocks WHERE code='000001'
                             AND complete=1 ORDER BY rank LIMIT 2""").fetchall() == [
            ('板块1',None,2),('板块2',-810000.,2)]
        assert db.execute('SELECT gap FROM hot_days WHERE complete=0').fetchone()[0].endswith('缺成分股')
        assert json.loads(db.execute('SELECT extra_json FROM hot_days WHERE complete=1').fetchone()[0]) == {
            'created_at':DAY+'T20:02:00'}
        assert db.execute("SELECT COUNT(*) FROM notes").fetchone()[0] > 3
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        reversal_store.build(tmp_path, path)
    assert path.read_bytes() == before


@pytest.mark.parametrize('case', ['missing_day','missing_rank','bad_rank','bad_number','bad_code',
                                  'missing_board','missing_member','duplicate_stock','duplicate_board',
                                  'duplicate_day','wrong_day','manifest','expected'])
def test_invalid_or_partial_sources_do_not_publish(tmp_path, case):
    ranking = peer()
    snapshot = hot()
    boards = snapshot['boards']
    snapshots = [snapshot]
    if case == 'missing_day':
        snapshots.clear()
    elif case == 'missing_rank':
        ranking['ranked'].clear()
    elif case == 'bad_rank':
        ranking['ranked']['000001'][3] = 2
    elif case == 'bad_number':
        boards[0]['net'] = float('inf')
    elif case == 'bad_code':
        boards[0]['stocks'][0] = '00000A'
    elif case == 'missing_board':
        boards.pop()
    elif case == 'missing_member':
        boards[0]['stocks'].clear()
    elif case == 'duplicate_stock':
        boards[0]['stocks'].append('600001')
    elif case == 'duplicate_board':
        boards[0]['rank'] = 2
    elif case == 'duplicate_day':
        snapshots.append(snapshot)
    elif case == 'wrong_day':
        snapshot['day'] = '2025-01-03'
    elif case == 'manifest':
        with gzip.open(tmp_path / 'manifest.json.gz','wt') as f:
            json.dump(dict(days=[]), f)
    seed(tmp_path, [ranking], snapshots)
    with pytest.raises((ValueError, sqlite3.IntegrityError)):
        reversal_store.build(tmp_path, expected_days=2 if case=='expected' else 1)
    assert not (tmp_path / '组合历史.sqlite').exists()
    assert not list(tmp_path.glob('.reversal-*'))
