"""强势反转早期样本的日终热点，仅用对应交易日的东财板块及成员。"""
from __future__ import annotations

import re
import sqlite3
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from scripts import reversal_hot as hot


ROOT = Path(__file__).resolve().parents[1] / 'results/reversal_oos_20270101'
START, END = '20230911', '20241231'
FIELDS = {
    'moneyflow_ind_dc': 'trade_date,content_type,ts_code,name,pct_change,net_amount',
    'dc_index': 'trade_date,ts_code,name,pct_change,idx_type',
    'dc_member': 'trade_date,ts_code,con_code',
}


def trading_days():
    with closing(sqlite3.connect(hot.DB.as_uri()+'?mode=ro', uri=True)) as db:
        return [d for d, in db.execute("""SELECT DISTINCT trade_date FROM market_daily
            WHERE ts_code='000300.SH' AND trade_date BETWEEN ? AND ? AND close>0
            ORDER BY trade_date""", (START, END))]


def batch(cache, api, dates, code=None):
    """区间查到上限时二分重查，避免将截断日的部分结果视为完整。"""
    first, last = dates[0], dates[-1]
    probe = api == 'dc_member' and code is None
    path = cache / api / f'{code or "all"}_{first}_{last}.json.gz'
    if path.exists():
        return hot.read(path)
    mid = len(dates)//2
    if not probe and mid and (cache / api / f'{code or "all"}_{first}_{dates[mid-1]}.json.gz').exists():
        return batch(cache, api, dates[:mid], code) + batch(cache, api, dates[mid:], code)
    params = dict(start_date=first, end_date=last, fields=FIELDS[api])
    if code:
        params['ts_code'] = code+'.DC'
    limit = 1 if probe else (hot.PAGE if code else 2000)
    rows = hot.query(api, limit=limit, **params)
    if any(not first <= row['trade_date'] <= last or
           (code and row['ts_code'] != params['ts_code']) for row in rows):
        raise ValueError(f'{api} 返回越界日期或错误板块')
    if len(rows) >= limit and not probe:
        if len(dates) == 1:
            raise ValueError(f'{api} {first} 达到单日上限')
        rows = batch(cache, api, dates[:mid], code) + batch(cache, api, dates[mid:], code)
    for row in rows:
        if api != 'dc_member':
            row['pct_change'] = hot._number(row.get('pct_change'))
            row['net_amount'] = hot._number(row.get('net_amount'))
    hot.save(path, rows)
    return rows


def rankings(cache, days):
    data = defaultdict(list)
    allowed = set(days)
    for api, size in [('moneyflow_ind_dc', 20), ('dc_index', 60)]:
        for i in range(0, len(days), size):
            for row in batch(cache, api, days[i:i+size]):
                if row['trade_date'] not in allowed:
                    continue
                if api == 'dc_index':
                    if row['idx_type'] != '概念板块':
                        continue
                    row = dict(row, content_type='概念', net_amount=None)
                data[row['trade_date']].append(row)
    return {d: hot.ranking(d, data[d]) for d in days}


def available(cache, dates):
    """先全市场探测空区间。仅非空窗口查具体板块，不逐股逐日重试无历史的年份。"""
    if not dates or not batch(cache, 'dc_member', dates):
        return []
    if len(dates) <= 10:
        return dates
    k = len(dates)//2
    return available(cache, dates[:k]) + available(cache, dates[k:])


def constituents(cache, groups, days):
    targets = defaultdict(set)
    members = defaultdict(dict)
    for d, buckets in groups.items():
        for b in hot.choose(buckets):
            if d in days:
                targets[b['code']].add(d)
            else:
                members[b['code']][d] = []
        if d in days:
            for b in buckets['概念'][7:10]:
                targets[b['code']].add(d)

    def collect(code):
        dates = sorted(targets[code])
        records = {d: set() for d in dates}
        for row in batch(cache, 'dc_member', dates, code):
            stock = str(row['con_code']).split('.')[0]
            if row['trade_date'] in records and re.fullmatch(r'\d{6}', stock):
                records[row['trade_date']].add(stock)
        members[code].update({d: sorted(values) for d, values in records.items()})

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(collect, targets))
        for pos in range(10, 16):
            targets.clear()
            for d in days:
                buckets = groups[d]
                choices = hot.choose(buckets) + buckets['概念'][7:pos]
                count = len({b['code'] for b in choices if members[b['code']].get(d)})
                if count < 10 and len(buckets['概念']) > pos:
                    targets[buckets['概念'][pos]['code']].add(d)
            if not targets:
                break
            list(pool.map(collect, targets))
    return members


def snapshot(day, buckets, members):
    source = []
    if buckets['行业']:
        source.append('moneyflow_ind_dc')
    if buckets['概念']:
        source.append('dc_index')
    boards = [dict(b, stocks=members[b['code']].get(day, [])) for b in hot.choose(buckets)]
    if any(b['stocks'] for b in boards):
        source.append('dc_member')
    elif boards:
        source.append('missing_members')
    original = hot.output(day, '+'.join(source) or 'missing', boards)
    if original['complete']:
        return original, original
    keep = {b['code']: b for b in boards if b['stocks']}
    for b in buckets['概念'][7:16]:
        stocks = members[b['code']].get(day)
        if stocks and len(keep) < 10:
            keep[b['code']] = dict(b, stocks=stocks)
    if len(keep) < 10:
        return original, original
    ranked = sorted(keep.values(), key=hot.strength, reverse=True)
    final = hot.output(day, original['source']+'+concept_fill',
                       [dict(b, rank=i) for i, b in enumerate(ranked, 1)])
    return original, final


def build(root=ROOT):
    cache = root / 'hot_cache'
    days = trading_days()
    if not days:
        raise ValueError('无沪深 300 交易日')
    groups = rankings(cache, days)
    candidates = set()
    for i in range(0, len(days), 60):
        candidates.update(available(cache, days[i:i+60]))
    print('交易日', len(days), '待查成分窗口', len(candidates), flush=True)
    members = constituents(cache, groups, candidates)
    originals, final, coverage = {}, {}, []
    for day in days:
        before, after = snapshot(day, groups[day], members)
        originals[day], final[day] = before, after
        coverage.append(dict(day=after['day'], source=after['source'],
                             industries=len(groups[day]['行业']), concepts=len(groups[day]['概念']),
                             original_boards=sum(bool(b['stocks']) for b in before['boards']),
                             final_boards=sum(bool(b['stocks']) for b in after['boards']),
                             original_complete=before['complete'], complete=after['complete']))
    summary = dict(days=len(days), sources=Counter(r['source'] for r in coverage),
                   original_complete=sum(r['original_complete'] for r in coverage),
                   complete=sum(r['complete'] for r in coverage),
                   first_complete=next((r['day'] for r in coverage if r['complete']), None),
                   first_original_complete=next((r['day'] for r in coverage if r['original_complete']), None))
    hot.save(cache/'original.jsonl.gz', originals.values(), lines=True)
    hot.save(cache/'gaps.jsonl.gz', hot.original_gaps(groups, originals, members), lines=True)
    hot.save(cache/'coverage.jsonl.gz', coverage, lines=True)
    hot.save(cache/'summary.json.gz', summary)
    hot.save(root/'hot.jsonl.gz', final.values(), lines=True)
    print(summary, flush=True)


if __name__ == '__main__':
    build()
