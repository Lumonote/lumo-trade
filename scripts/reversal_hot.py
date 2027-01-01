"""强势反转研究用的历史热点板块。只读安装库，按信号日抓取并缓存成分。"""
from __future__ import annotations

import gzip
import json
import math
import re
import sqlite3
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from pathlib import Path

from data_store.tushare_client import get_pro


ROOT = Path(__file__).resolve().parents[1] / 'results/reversal_history_20270101'
CACHE = ROOT / 'hot_cache'
DB = Path.home() / 'Library/Application Support/com.lumo.trade/data/lumo_data.sqlite'
PAGE = 8000
_lock = threading.Lock()
_last_request = 0.


def read(path):
    with gzip.open(path, 'rt', encoding='utf-8') as file:
        return json.load(file)


def save(path, data, lines=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    with gzip.open(tmp, 'wt', encoding='utf-8', compresslevel=3) as file:
        for row in data if lines else [data]:
            file.write(json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n')
    tmp.replace(path)


def query(name, **kwargs):
    global _last_request
    pro = get_pro()
    if pro is None:
        raise RuntimeError('未找到可用的 TuShare 配置')
    for attempt in range(5):
        # 各工作线程共享速率上限，网络等待可以重叠。
        with _lock:
            time.sleep(max(0., _last_request + .36 - time.monotonic()))
            _last_request = time.monotonic()
        try:
            frame = getattr(pro, name)(**kwargs)
            return frame.to_dict('records')
        except Exception as exc:
            if attempt == 4:
                raise RuntimeError(f'{name} {type(exc).__name__} 多次重试失败') from None
            time.sleep(3 * 2 ** attempt)


def iso(day):
    return f'{day[:4]}-{day[4:6]}-{day[6:]}'


def archive(db, day, cutoff):
    """以原回放的时间界限选最后一次日终快照，保留原始空板块。"""
    row = db.execute('''SELECT id FROM hot_sector_snapshot WHERE trade_date IN (?,?)
        AND board_count=10 AND stock_count>0 AND created_at>=? AND created_at<?
        ORDER BY created_at DESC,id DESC LIMIT 1''', (iso(day), day, iso(day)+'T15:00', cutoff)).fetchone()
    if not row:
        return None
    stocks = defaultdict(list)
    for key, code in db.execute('''SELECT board_code,code FROM hot_sector_stock
                                   WHERE snapshot_id=? ORDER BY stock_rank,code''', row):
        if re.fullmatch(r'\d{6}', code):
            stocks[key].append(code)
    return [dict(code=code, name=name, rank=rank, pct=pct, net=net, stocks=stocks[code])
            for code, name, rank, pct, net in db.execute('''SELECT board_code,board_name,board_rank,
                change_pct,main_net_inflow FROM hot_sector_board WHERE snapshot_id=? ORDER BY board_rank''', row)]


def _number(v):
    return v if isinstance(v, (int, float)) and math.isfinite(v) else None


def fill_indexes(days):
    """仅资金榜没有概念的日期需要补概念涨幅。拆分直至结果低于分页上限。"""
    missing = [d for d in days if not (CACHE / 'index' / (d+'.json.gz')).exists()]
    if not missing:
        return
    if len(missing) > 7:
        for i in range(0, len(missing), 7):
            fill_indexes(missing[i:i+7])
        return
    rows = query('dc_index', start_date=missing[0], end_date=missing[-1],
                 fields='trade_date,ts_code,name,pct_change,idx_type', limit=5000)
    if len(rows) >= 5000:
        if len(missing) == 1:
            raise RuntimeError('概念列表超过单日上限')
        k = len(missing)//2
        fill_indexes(missing[:k])
        fill_indexes(missing[k:])
        return
    for day in missing:
        candidates = [dict(r, content_type='概念', net_amount=None) for r in rows
                      if r['trade_date'] == day and r['idx_type'] == '概念板块'
                      and _number(r.get('pct_change')) is not None]
        if candidates:
            save(CACHE / 'index' / (day+'.json.gz'), candidates)


def ranking(day, rows):
    buckets = {'行业': {}, '概念': {}}
    for row in rows:
        code = str(row.get('ts_code') or '').split('.')[0]
        group = row.get('content_type')
        pct = _number(row.get('pct_change'))
        if (row['trade_date'] != day or group not in buckets or not re.fullmatch('BK[0-9]+', code)
                or pct is None or not row.get('name')):
            continue
        buckets[group][code] = dict(code=code, name=row['name'], pct=pct, net=_number(row.get('net_amount')))
    return {group: sorted(b.values(), key=strength, reverse=True) for group, b in buckets.items()}


def strength(board):
    return board['pct'], board['net'] or 0


def choose(groups):
    concepts, industries = groups['概念'], groups['行业']
    selected = concepts[:7]
    selected += industries[:10-len(selected)]
    selected += concepts[7:7+10-len(selected)]
    return [dict(b, rank=i) for i, b in enumerate(sorted(selected, key=strength, reverse=True), 1)]


def members(code, dates, fetch=query):
    """按板块合并日期查询。截断页最早日期可能只返回部分成员，必须重取该日期。"""
    path = CACHE / 'members' / (code+'.json.gz')
    known = read(path) if path.exists() else {}
    pending = sorted(set(dates) - known.keys())
    while pending:
        first, last = pending[0], pending[-1]
        rows = fetch('dc_member', ts_code=code+'.DC', start_date=first, end_date=last,
                     fields='trade_date,ts_code,con_code', limit=PAGE)
        if any(r['ts_code'] != code+'.DC' or not first <= r['trade_date'] <= last for r in rows):
            raise ValueError(f'{code} 成分接口返回其他板块或越界日期')
        if len(rows) >= PAGE:
            if any(a['trade_date'] < b['trade_date'] for a, b in zip(rows, rows[1:])):
                raise ValueError(f'{code} 成分页未按日期逆序')
            boundary = rows[-1]['trade_date']
            if boundary == last:
                raise ValueError(f'{code} {last} 单日达到 {PAGE} 条，不能确认完整性')
            done = {d for d in pending if d > boundary}
        else:
            done = set(pending)
        values = {d: set() for d in done}
        for r in rows:
            d = r['trade_date']
            stock = str(r['con_code']).split('.')[0]
            if d in done and re.fullmatch(r'\d{6}', stock):
                values[d].add(stock)
        known.update({d: sorted(stocks) for d, stocks in values.items()})
        save(path, known)
        pending = [d for d in pending if d not in done]
    return {d: known[d] for d in dates}


def collect(requests, cache):
    failures = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {pool.submit(members, code, dates): code for code, dates in requests.items()}
        for i, job in enumerate(as_completed(jobs), 1):
            code = jobs[job]
            try:
                cache[code].update(job.result())
            except (ValueError, RuntimeError) as exc:
                failures.append(code)
                print(code, exc, flush=True)
            if i % 40 == 0 or i == len(jobs):
                print(f'板块 {i}/{len(jobs)}，当前取得 {sum(map(len, cache.values()))} 个板块日', flush=True)
    return failures


def output(day, source, boards):
    complete = len(boards) == 10 and all(b['stocks'] and b['pct'] is not None for b in boards)
    return dict(day=iso(day), source=source, boards=boards, complete=complete)


def original_gaps(groups, originals, cache):
    """保留被替换的板块和缺口原因，以便重做严格同口径的对照。"""
    for day, record in originals.items():
        if record['complete']:
            continue
        if not record['boards']:
            yield dict(day=iso(day), reason='missing_ranking')
        for board in record['boards']:
            if board['stocks']:
                continue
            code = board['code']
            if record['source'] == 'archive':
                group, reason = None, 'archive_empty'
            else:
                group = next(t for t, bucket in groups[day].items() if any(b['code'] == code for b in bucket))
                reason = 'no_dated_members' if day in cache[code] else 'query_failed'
            yield dict(day=iso(day), code=code, name=board['name'], rank=board['rank'], type=group, reason=reason)


def build():
    source = ROOT / 'source/moneyflow_ind_dc'
    with closing(sqlite3.connect(DB.as_uri()+'?mode=ro', uri=True)) as db:
        days = [d for d, in db.execute("""SELECT DISTINCT trade_date FROM market_daily
            WHERE ts_code='000300.SH' AND trade_date BETWEEN '20250101' AND '20261231'
            AND close>0 ORDER BY trade_date""")]
        archived = {}
        for i, day in enumerate(days):
            cutoff = iso(days[i+1])+'T09:15' if i+1 < len(days) else iso(day)+'T23:59:59'
            boards = archive(db, day, cutoff)
            if boards is not None:
                archived[day] = output(day, 'archive', boards)
    print(f'交易日 {len(days)}，保留日终归档 {len(archived)}', flush=True)
    groups, sources = {}, {}
    missing = []
    for day in days:
        if day in archived:
            continue
        file = source / (day+'.json.gz')
        rows = read(file) if file.exists() else []
        groups[day] = ranking(day, rows)
        sources[day] = 'moneyflow_ind_dc+dc_member' if rows else 'missing'
        if rows and not groups[day]['概念']:
            missing.append(day)
    fill_indexes(missing)
    for day in missing:
        path = CACHE / 'index' / (day+'.json.gz')
        if path.exists():
            groups[day]['概念'] = ranking(day, read(path))['概念']
            sources[day] = 'moneyflow_ind_dc+dc_index+dc_member'
    requests = defaultdict(set)
    for day, buckets in groups.items():
        for b in choose(buckets):
            requests[b['code']].add(day)
    print(f'补概念 {len(missing)} 日；待查 {len(requests)} 板块 {sum(map(len, requests.values()))} 板块日', flush=True)
    cache = defaultdict(dict)
    failures = collect(requests, cache)
    originals = dict(archived)
    for day, buckets in groups.items():
        boards = [dict(b, stocks=cache[b['code']].get(day, [])) for b in choose(buckets)]
        originals[day] = output(day, sources[day], boards)
    save(CACHE / 'original.jsonl.gz', [originals[d] for d in days], lines=True)
    final = dict(originals)
    # 行业历史缺口只用同日下一名可用概念补足，不冒充原始行业成分。
    for pos in range(7, 16):
        additional = defaultdict(set)
        for d, buckets in groups.items():
            if not final[d]['complete'] and len(buckets['概念']) > pos:
                code = buckets['概念'][pos]['code']
                if d not in cache[code]:
                    additional[code].add(d)
        if additional:
            failures += collect(additional, cache)
        for d, buckets in groups.items():
            if final[d]['complete']:
                continue
            present = [b for b in originals[d]['boards'] if b['stocks']]
            skip = {b['code'] for b in present}
            for b in buckets['概念'][7:pos+1]:
                stocks = cache[b['code']].get(d)
                if b['code'] not in skip and stocks and len(present) < 10:
                    present.append(dict(b, stocks=stocks))
            if len(present) == 10:
                boards = [dict(b, rank=i) for i, b in enumerate(sorted(present, key=strength, reverse=True), 1)]
                final[d] = output(d, sources[d]+'+concept_fill', boards)
    save(ROOT / 'hot.jsonl.gz', [final[d] for d in days], lines=True)
    gaps = list(original_gaps(groups, originals, cache))
    save(CACHE / 'gaps.jsonl.gz', gaps, lines=True)
    summary = dict(days=len(days), sources=Counter(r['source'] for r in final.values()),
                   original_complete=sum(r['complete'] for r in originals.values()),
                   missing_members=Counter(g['reason'] for g in gaps),
                   missing_types=Counter(g['type'] or 'archive' for g in gaps if 'type' in g),
                   no_positive_days=sum(not any((b['pct'] or 0) > 0 for b in r['boards']) for r in final.values()),
                   complete=sum(r['complete'] for r in final.values()), failed_codes=sorted(set(failures)),
                   gaps=[d for d in days if not final[d]['complete']])
    save(CACHE / 'summary.json.gz', summary)
    print(summary, flush=True)


if __name__ == '__main__':
    build()
