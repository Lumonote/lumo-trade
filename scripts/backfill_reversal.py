"""分日缓存组合研究缺失的日线、资金和板块数据。只读桌面数据库。"""
from __future__ import annotations

import argparse
import concurrent.futures as futures
import gzip
import json
import os
from pathlib import Path
import sqlite3
import threading
import time

from data_store import tushare_client


DEFAULT = Path('results/reversal_history_20270101')
DATABASE = Path('~/Library/Application Support/com.lumo.trade/data/lumo_data.sqlite').expanduser()
FIELDS = {
    'moneyflow_ind_dc': 'trade_date,content_type,ts_code,name,pct_change,net_amount',
    'daily': 'trade_date,ts_code,open,high,low,close,pre_close,pct_chg,vol,amount',
    'moneyflow_dc': 'trade_date,ts_code,name,pct_change,close,net_amount,net_amount_rate',
}
_lock = threading.Lock()
_last = {}


def open_db(path):
    db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA query_only=ON')
    db.execute('BEGIN')
    return db


def load(path):
    with gzip.open(path, 'rt', encoding='utf8') as f:
        return json.load(f)


def store(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f'.{os.getpid()}.part')
    with gzip.open(tmp, 'wt', encoding='utf8', compresslevel=1) as f:
        json.dump(rows, f, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    tmp.replace(path)


def fetch(method, fields, limit, **params):
    pro = tushare_client.get_pro()
    if pro is None:
        raise RuntimeError('未找到本机 TuShare 配置')
    for attempt in range(5):
        with _lock:
            now = time.monotonic()
            start = max(now, _last.get(method, 0.) + .26)
            _last[method] = start
        time.sleep(start-now)
        try:
            frame = pro.query(method, **params, fields=fields, limit=limit)
            return json.loads(frame.to_json(orient='records', force_ascii=False, double_precision=12))
        except Exception as exc:
            if attempt == 4:
                raise ValueError(f'{method} 请求失败 {type(exc).__name__}') from None
            time.sleep(12 * (attempt+1) if '分钟' in str(exc) else 2**attempt)


def daily(root, method, day):
    out = root / method / (day + '.json.gz')
    if out.exists():
        return
    rows = []
    limit = 4000
    for offset in (0, limit, limit*2):
        batch = fetch(method, FIELDS[method], limit, trade_date=day, offset=offset)
        rows.extend(batch)
        if len(batch) < limit:
            break
    else:
        raise ValueError('分页超过预期')
    if len(rows) < (10 if method == 'moneyflow_ind_dc' else 5000):
        raise ValueError(f'仅 {len(rows)} 行')
    if any(r.get('trade_date') != day or not r.get('ts_code') for r in rows):
        raise ValueError('日期或代码不匹配')
    if len({r['ts_code'] for r in rows}) != len(rows):
        if method != 'moneyflow_ind_dc':
            raise ValueError('分页重复')
        # 行业分类切换日可能同时含两套定义，冲突代码整组隔离，保留原始数据供审计。
        from collections import Counter
        counts = Counter(r['ts_code'] for r in rows)
        store(root/'conflicts'/out.name, [r for r in rows if counts[r['ts_code']] > 1])
        rows = [r for r in rows if counts[r['ts_code']] == 1]
        if len(rows) < 10:
            raise ValueError('剔除冲突代码后不足十个板块')
    store(out, rows)


def dates(db):
    return [r[0] for r in db.execute("""SELECT trade_date FROM market_daily
        WHERE ts_code='000300.SH' AND trade_date BETWEEN '20241120' AND '20261231'
        AND close>0 ORDER BY trade_date""")]


def industries(root):
    path = root / 'index_member_all.json.gz'
    if path.exists():
        return
    rows = []
    fields = 'ts_code,l1_code,l1_name,l2_code,l2_name,l3_code,l3_name,in_date,out_date'
    for is_new in ('Y', 'N'):
        seen = set()
        for offset in range(0, 100000, 2000):
            batch = fetch('index_member_all', fields, 2000, is_new=is_new, offset=offset)
            key = tuple((r['ts_code'], r['in_date'], r['l3_code']) for r in batch)
            if key in seen:
                raise ValueError('行业成分分页重复')
            seen.add(key)
            rows.extend(batch)
            if len(batch) < 2000:
                break
        else:
            raise ValueError('行业历史分页超过预期')
        print('申万', is_new, sum(map(len, seen)), flush=True)
    if len({r['ts_code'] for r in rows if not r['out_date']}) < 4500 or not any(r['out_date'] for r in rows):
        raise ValueError('行业成分不完整')
    store(path, rows)


def missing(db, days, method):
    if method == 'moneyflow_ind_dc':
        return [d for d in days if d >= '20250101']
    if method == 'daily':
        sql = """SELECT trade_date FROM market_daily WHERE trade_date >= '20241120'
                 AND vol>0 AND close>0 AND open>0 AND pre_close>0
                 GROUP BY trade_date HAVING COUNT(*)>=5000"""
    else:
        sql = """SELECT replace(trade_date,'-','') FROM moneyflow_dc
                 WHERE top_n=0 AND net_amount IS NOT NULL AND close>0
                 GROUP BY trade_date HAVING COUNT(*)>=5000"""
    existing = {r[0] for r in db.execute(sql)}
    return [d for d in days if d not in existing and (method == 'daily' or d >= '20250101')]


def fill(root, method, days):
    jobs = [d for d in days if not (root / method / (d+'.json.gz')).exists()]
    print(method, '缺失', len(days), '待下载', len(jobs), flush=True)
    if not jobs:
        return
    with futures.ThreadPoolExecutor(max_workers=3) as pool:
        pending = {pool.submit(daily, root, method, day): day for day in jobs}
        for i, job in enumerate(futures.as_completed(pending), 1):
            if job.exception():
                print(method, pending[job], job.exception(), flush=True)
            if i % 60 == 0 or i == len(jobs):
                print(method, i, '/', len(jobs), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=DATABASE)
    parser.add_argument('--out', type=Path, default=DEFAULT)
    parser.add_argument('--only', choices=[*FIELDS, 'industry'])
    args = parser.parse_args()
    if args.only in (None, 'industry'):
        industries(args.out / 'source')
    if args.only == 'industry':
        return
    db = open_db(args.db)
    try:
        days = dates(db)
        print('日历', len(days), days[0], days[-1], flush=True)
        with futures.ThreadPoolExecutor(max_workers=3) as pool:
            tasks = [pool.submit(fill, args.out/'source', m, missing(db, days, m))
                     for m in FIELDS if not args.only or m == args.only]
            for task in tasks:
                task.result()
    finally:
        db.close()


if __name__ == '__main__':
    main()
