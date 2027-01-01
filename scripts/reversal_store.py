"""从本地历史研究缓存生成独立查询库，绝不连接或修改桌面数据库。

python -B -m scripts.reversal_store
python -B -m scripts.reversal_store --input-dir 研究目录 --output 另存.sqlite --expected-days 485
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date
import gzip
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import tempfile


DEFAULT_DIR = Path(__file__).resolve().parents[1] / 'results' / 'reversal_history_20270101'
COUNTS = ('market', 'funds', 'valid', 'original', 'sw', 'used', 'signals', 'uniform')
CODE = re.compile(r'[0-9]{6}')

# 高频表的日期和行业用整数键。股票代码保留前导零，按日期或代码查询都能走索引。
SCHEMA = """
CREATE TABLE notes (
    topic TEXT PRIMARY KEY, description TEXT NOT NULL
) WITHOUT ROWID;
CREATE TABLE coverage (
    id INTEGER PRIMARY KEY, day TEXT NOT NULL UNIQUE,
    market INTEGER NOT NULL, funds INTEGER NOT NULL, valid INTEGER NOT NULL,
    original INTEGER NOT NULL, sw INTEGER NOT NULL, used INTEGER NOT NULL,
    signals INTEGER NOT NULL, uniform INTEGER NOT NULL,
    industry TEXT NOT NULL CHECK(industry IN ('archive','SW2')),
    extra_json TEXT,
    CHECK(market>=0 AND funds>=0 AND valid>=0 AND original>=0 AND sw>=0 AND used>=0
          AND signals>=0 AND uniform>=0)
);
CREATE TABLE industries (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE peer_data (
    day_id INTEGER NOT NULL REFERENCES coverage(id),
    code TEXT NOT NULL CHECK(length(code)=6 AND code NOT GLOB '*[^0-9]*'),
    sw2 INTEGER NOT NULL CHECK(sw2 IN (0,1)),
    industry_id INTEGER NOT NULL REFERENCES industries(id),
    pct REAL NOT NULL, net_wan REAL NOT NULL, percentile REAL NOT NULL CHECK(percentile BETWEEN 0 AND 1),
    PRIMARY KEY(day_id,code,sw2)
) WITHOUT ROWID;
CREATE VIEW peer_ranks AS
    SELECT d.day, p.code, CASE p.sw2 WHEN 1 THEN 'SW2' ELSE 'archive' END AS source,
           i.name AS industry, p.pct, p.net_wan, p.percentile, p.sw2=(d.industry='SW2') AS selected
    FROM peer_data p JOIN coverage d ON d.id=p.day_id JOIN industries i ON i.id=p.industry_id;
CREATE TABLE hot_days (
    day TEXT PRIMARY KEY REFERENCES coverage(day), source TEXT NOT NULL,
    complete INTEGER NOT NULL CHECK(complete IN (0,1)),
    board_count INTEGER NOT NULL CHECK(board_count BETWEEN 0 AND 10),
    member_count INTEGER NOT NULL CHECK(member_count>=0), gap TEXT, extra_json TEXT,
    CHECK(complete=0 OR (board_count=10 AND member_count>=10 AND gap IS NULL))
) WITHOUT ROWID;
CREATE TABLE hot_boards (
    day TEXT NOT NULL REFERENCES hot_days(day), board TEXT NOT NULL,
    name TEXT NOT NULL, rank INTEGER NOT NULL CHECK(rank BETWEEN 1 AND 10),
    pct REAL, net_yuan REAL, extra_json TEXT, PRIMARY KEY(day,board), UNIQUE(day,rank)
) WITHOUT ROWID;
CREATE TABLE hot_members (
    day TEXT NOT NULL, board TEXT NOT NULL,
    code TEXT NOT NULL CHECK(length(code)=6 AND code NOT GLOB '*[^0-9]*'),
    seq INTEGER NOT NULL CHECK(seq>0),
    PRIMARY KEY(day,board,code), FOREIGN KEY(day,board) REFERENCES hot_boards(day,board)
) WITHOUT ROWID;
CREATE VIEW hot_stocks AS
    SELECT m.day,m.code,m.board,b.name,b.rank,b.pct,b.net_yuan,m.seq,h.source,h.complete
    FROM hot_members m JOIN hot_boards b USING(day,board) JOIN hot_days h USING(day);
"""

NOTES = {
    '用途': '离线研究查询库。交易日取自源缓存，不向桌面原库写入，不把补建数据标成原始归档。',
    '交易日': 'day 是排名或热点所属交易日，不是数据首次发布时间。源中额外字段原值放入 extra_json，缺失时间戳不补造。',
    '行业来源': 'archive 采用当日归档行业标签重算排名。SW2 采用申万二级口径补建。后者不能证明当时已可获取。',
    '行业查询': "SELECT * FROM peer_ranks WHERE code='000001' AND selected=1 ORDER BY day",
    '行业字段': 'selected=1 为当日主口径。source=SW2 为统一申万二级对照，两者重合时只存一份。pct 为剔除本股的行业均涨幅（%），net_wan 为剔除本股的行业净额（万元），percentile 为同行排名分位（0 到 1）。',
    '覆盖': 'coverage 的 market、funds、valid 为行情、资金、有效样本数。original、sw、used 为原行业、申万二级和实际采用的排名数。signals、uniform 为主口径和统一申万口径信号数。',
    '热点来源': 'hot_days.source=archive 表示原归档，其余来源为重建。complete=0 的记录保留已有数据及 gap 说明，不可当作完整前十。',
    '热点查询': "SELECT * FROM hot_stocks WHERE day='2026-12-25' AND complete=1 ORDER BY rank,seq",
    '热点字段': 'rank 为板块名次，pct 为板块涨幅（%），net_yuan 为板块净额（元），空值表示未知。seq 为名单原顺序。member_count 按股票与板块的关系计数，跨板块不去重。',
}


def _unique(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError(f'重复 JSON 键 {key}')
        data[key] = value
    return data


def _extra(row, known):
    extra = {k: v for k, v in row.items() if k not in known}
    return json.dumps(extra, ensure_ascii=False, allow_nan=False) if extra else None


def _day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError(f'无效交易日 {value}')
    return value


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _label(value):
    return isinstance(value, str) and bool(value.strip())


def _peers(db, path, labels):
    with gzip.open(path, 'rt', encoding='utf-8') as f:
        data = json.load(f, object_pairs_hook=_unique)
    info, ranked, sw = data['coverage'], data['ranked'], data['sw']
    day = _day(info['day'])
    stamp = day.replace('-', '')
    source = info['industry']
    if path.name != stamp + '.json.gz' or source not in ('archive', 'SW2'):
        raise ValueError(f'{path.name} 交易日或行业来源不符')
    if any(type(info[k]) is not int or info[k] < 0 for k in COUNTS):
        raise ValueError(f'{day} 行业覆盖计数无效')
    if (not isinstance(ranked, dict) or len(ranked) != info['used']
            or (source == 'SW2' and (sw is not None or info['sw'] != len(ranked)))
            or (source == 'archive' and (not isinstance(sw, dict) or len(sw) != info['sw']
                                         or info['original'] != len(ranked)))):
        raise ValueError(f'{day} 行业排名行数与覆盖计数不符')
    db.execute('INSERT INTO coverage VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
               (int(stamp), day, *(info[k] for k in COUNTS), source,
                _extra(info, ('day','industry',*COUNTS))))
    rows = []
    new_labels = []
    for values, is_sw in ((ranked, source == 'SW2'), (sw or {}, True)):
        for code, entry in values.items():
            if not CODE.fullmatch(code) or not isinstance(entry, list) or len(entry) != 4:
                raise ValueError(f'{day} 行业排名结构无效 {code}')
            name, pct, net, rank = entry
            if not _label(name) or not all(map(_number, (pct,net,rank))) or not 0 <= rank <= 1:
                raise ValueError(f'{day} 行业排名数值无效 {code}')
            if name not in labels:
                labels[name] = len(labels)+1
                new_labels.append((labels[name], name))
            rows.append((int(stamp), code, is_sw, labels[name], pct, net, rank))
    db.executemany('INSERT INTO industries VALUES (?,?)', new_labels)
    db.executemany('INSERT INTO peer_data VALUES (?,?,?,?,?,?,?)', sorted(rows))
    return info


def _hot(db, row):
    day = _day(row['day'])
    boards, complete = row['boards'], row['complete']
    if not _label(row['source']) or not isinstance(boards, list) or type(complete) is not bool:
        raise ValueError(f'{day} 热点快照结构无效')
    gaps = []
    if len(boards) != 10:
        gaps.append(f'板块数 {len(boards)}/10')
    board_rows, members = [], []
    for b in boards:
        code, stocks = b['code'], b['stocks']
        if (not _label(code) or not _label(b['name']) or type(b['rank']) is not int
                or not isinstance(stocks, list) or (b['net'] is not None and not _number(b['net']))):
            raise ValueError(f'{day} 板块字段无效 {code}')
        if not stocks:
            gaps.append(f'{code} 缺成分股')
        if b['pct'] is None:
            gaps.append(f'{code} 缺涨幅')
        elif not _number(b['pct']):
            raise ValueError(f'{day} 板块涨幅无效 {code}')
        board_rows.append((day, code, b['name'], b['rank'], b['pct'], b['net'],
                           _extra(b, ('code','stocks','name','rank','pct','net'))))
        for i, stock in enumerate(stocks, 1):
            if not isinstance(stock, str) or not CODE.fullmatch(stock):
                raise ValueError(f'{day} 板块 {code} 成分股代码无效 {stock}')
            members.append((day, code, stock, i))
    if complete and gaps:
        raise ValueError(f'{day} 热点快照标为完整但缺数据：{"，".join(gaps)}')
    gap = None if complete else '，'.join(gaps) or '源缓存标为不完整'
    db.execute('INSERT INTO hot_days VALUES (?,?,?,?,?,?,?)',
               (day, row['source'], complete, len(boards), len(members), gap,
                _extra(row, ('day','source','boards','complete'))))
    db.executemany('INSERT INTO hot_boards VALUES (?,?,?,?,?,?,?)', board_rows)
    db.executemany('INSERT INTO hot_members VALUES (?,?,?,?)', members)


def _load(db, root, expected_days):
    files = sorted((root / 'peers').glob('*.json.gz'))
    if not files or (expected_days is not None and len(files) != expected_days):
        raise ValueError(f'行业缓存交易日数不符，实际 {len(files)}，预期 {expected_days or "非空"}')
    db.execute('PRAGMA foreign_keys=ON')
    db.executescript(SCHEMA)
    db.executemany('INSERT INTO notes VALUES (?,?)', NOTES.items())
    labels = {}
    coverage = [_peers(db, path, labels) for path in files]
    manifest = root / 'manifest.json.gz'
    if manifest.is_file():
        with gzip.open(manifest, 'rt', encoding='utf-8') as f:
            days = json.load(f, object_pairs_hook=_unique)['days']
        if sorted(days, key=lambda d: d['day']) != coverage:
            raise ValueError('交易日清单与行业覆盖记录不一致')
    with gzip.open(root / 'hot.jsonl.gz', 'rt', encoding='utf-8') as f:
        for line in f:
            _hot(db, json.loads(line, object_pairs_hook=_unique))
    missing = db.execute('SELECT day FROM coverage EXCEPT SELECT day FROM hot_days').fetchall()
    if missing:
        raise ValueError(f'缺少 {len(missing)} 天热点快照，首日 {missing[0][0]}')
    db.execute('CREATE INDEX peer_code ON peer_data(code,day_id)')
    db.execute('CREATE INDEX member_code ON hot_members(code,day)')
    db.execute('ANALYZE')
    db.commit()
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)] or db.execute('PRAGMA foreign_key_check').fetchone():
        raise ValueError('SQLite 完整性核验失败')
    return dict(days=len(files), ranks=db.execute('SELECT COUNT(*) FROM peer_data').fetchone()[0],
                hot_complete=db.execute('SELECT SUM(complete) FROM hot_days').fetchone()[0],
                members=db.execute('SELECT COUNT(*) FROM hot_members').fetchone()[0])


def build(input_dir=DEFAULT_DIR, output='组合历史.sqlite', expected_days=None):
    """从只读压缩缓存一次生成。先完成校验，发布时拒绝覆盖任何已有路径。"""
    root, dest = Path(input_dir), Path(output)
    if dest.parent == Path('.'):
        dest = root / dest
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(f'输出已存在，请换用新的文件名 {dest}')
    if not (root / 'hot.jsonl.gz').is_file():
        raise FileNotFoundError(root / 'hot.jsonl.gz')
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix='.reversal-') as folder:
        tmp = Path(folder) / 'research.sqlite'
        with closing(sqlite3.connect(tmp)) as db:
            summary = _load(db, root, expected_days)
        os.link(tmp, dest)
    return dict(path=str(dest), **summary)


def main(argv=None):
    parser = argparse.ArgumentParser(description='从本地行业、热点压缩缓存生成独立 SQLite 研究库，不覆盖现有文件。')
    parser.add_argument('--input-dir', '-i', type=Path, default=DEFAULT_DIR)
    parser.add_argument('--output', '-o', type=Path, default=Path('组合历史.sqlite'),
                        help='默认在输入目录创建组合历史.sqlite；可指定其他文件路径')
    parser.add_argument('--expected-days', type=int, help='预期交易日数量，项目默认缓存为 485 日')
    args = parser.parse_args(argv)
    expected = args.expected_days
    if expected is None and args.input_dir.resolve() == DEFAULT_DIR.resolve():
        expected = 485
    print(json.dumps(build(args.input_dir, args.output, expected), ensure_ascii=False))


if __name__ == '__main__':
    main()
