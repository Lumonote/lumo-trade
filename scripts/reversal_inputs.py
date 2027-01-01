"""构建逐日同行排名和信号。只用已缓存行情，不向用户数据库写入历史记录。"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
from pathlib import Path
import time

from analysis.screener_portfolio import Quote
from data_store import screener_history as source
from scripts.backfill_reversal import DATABASE, DEFAULT, dates, load, open_db, store
from webui.services import screener_replay as replay


def classification(members, day):
    """日期使用 YYYYMMDD。剔除日及之后不可用，重叠且冲突的标签不参与排名。"""
    groups = {}
    conflict = set()
    for r in members:
        if not r.get('in_date') or not r.get('l2_name') or not source.a_share(r['ts_code']):
            continue
        if r['in_date'] <= day < (r['out_date'] or '99991231'):
            code = r['ts_code'][:6]
            if code in groups and groups[code][1] != r['l2_name']:
                conflict.add(code)
            groups[code] = (r['in_date'], r['l2_name'])
    return {k: v for k, v in groups.items() if k not in conflict}


def _downloaded(path, day):
    rows = load(path)
    if not rows or any(r['trade_date'] != day for r in rows):
        raise ValueError('行情文件日期不符 ' + str(path))
    result = {r['ts_code']: r for r in rows if source.a_share(r['ts_code'])}
    if len(result) < source.MIN_MARKET:
        raise ValueError('全市场数据不足 ' + str(path))
    return result


def get_rows(db, root, day, wait):
    compact = day.replace('-', '')
    filename = compact + '.json.gz'
    daily = root/'daily'/filename
    funds = root/'moneyflow_dc'/filename
    flows, bars = ({}, {}) if daily.exists() and (funds.exists() or compact < '20250101') else source._source_rows(db, day)
    for method, path, current in [('daily', daily, bars), ('moneyflow_dc', funds, flows)]:
        if method == 'moneyflow_dc' and compact < '20250101':
            continue
        end = time.monotonic() + wait
        if not path.exists() and len(current) < source.MIN_MARKET:
            while time.monotonic() < end and not path.exists():
                time.sleep(1)
        if path.exists():
            current.clear()
            current.update(_downloaded(path, compact))
    if sum(bool(b.get('vol') and b.get('close') and b.get('open')) for b in bars.values()) < source.MIN_MARKET:
        raise ValueError('日线覆盖不足 ' + day)
    if compact >= '20250101' and sum(map(source._flow_ready, flows.values())) < source.MIN_MARKET:
        raise ValueError('资金覆盖不足 ' + day)
    return flows, bars


def picks(valid, history, peers, conditions, cache):
    signals = {}
    for code, q in valid.items():
        if code not in peers:
            continue
        hits = replay._filters(code, q, conditions, {'peers': peers}, {})
        if hits is None or hits is False:
            continue
        feat = replay._match(conditions, code, history.history[code], hits, False, cache)
        if feat is not None and feat is not False:
            signals[code] = ' · '.join(hits)
    return signals


def reconcile(flows, bars):
    """仅用于敏感性检验。用正式涨跌额与资金表收盘复核涨跌幅，原文件不变。"""
    result = dict(flows)
    count = 0
    for key in flows.keys() & bars.keys():
        row, bar = flows[key], bars[key]
        price = row.get('close')
        official = bar.get('close')
        if not (source._flow_ready(row) and source._positive(official)
                and source._positive(bar.get('pre_close')) and price != official):
            continue
        change = round(official - bar['pre_close'], 2)
        if change == 0 or price <= change:
            continue
        if abs(change / (price - change) * 100 - row['pct_change']) <= .00500001:
            result[key] = dict(row, close=official)
            count += 1
    return result, count


def build(db, root, wait, align=False):
    calendar = [date.fromisoformat(d).isoformat() for d in dates(db)]
    _, index = source.calendar(db, calendar[0], calendar[-1])
    hist = source.History(db, calendar[0], calendar[-1], lambda: None, official_only=True)
    leg = next(plan for plan in replay.builtins() if plan['id'] == 'reversal')['legs'][0]
    if leg['period'] != 5 or leg['conditions'].get('sector') != 'peers':
        raise ValueError('内置方案与复核条件不一致')
    cond = leg['conditions']
    members = load(root/'source'/'index_member_all.json.gz')
    output = root/'aligned' if align else root
    records, tracked = [], {}
    for i, day in enumerate(calendar):
        compact = day.replace('-', '')
        cutoff = calendar[i+1]+'T09:15' if i+1 < len(calendar) else day+'T23:59:59'
        inputs = get_rows(db, root/'source', day, wait)
        additional = 0
        if align and day >= '2025-01-01':
            extra, additional = reconcile(*inputs)
            inputs = extra, inputs[1]
        quotes, flows = hist.read(day, cutoff, inputs=inputs)
        if day < '2025-01-01':
            continue
        valid = {code: q for code, q in quotes.items() if q.valid and len(hist.history[code]) >= 21}
        if not valid:
            raise ValueError('当日无连续行情 ' + day)
        sw = classification(members, compact)
        sw_peers = replay.peers(valid, sw)
        native = replay.peers(valid, hist.industry) if hist.industry else {}
        if not sw_peers:
            raise ValueError('申万同行不足 ' + day)
        selected = native or sw_peers
        cache = {}
        primary = picks(valid, hist, selected, cond, cache)
        unified = picks(valid, hist, sw_peers, cond, cache) if native else primary
        ranked = replay._frame(day, index[day], {'peers': selected}, quotes, hist, [primary, unified],
                               {k: valid[k].net for k in primary.keys() | unified.keys()}, [cond, cond],
                               valid, [index.get(d) for d in calendar[i-20:i+1]], tracked)
        ranked['sw'] = {k: sw[k][1] for k in ranked['quotes'] if k in sw}
        ranked['quotes'] = {code: [getattr(q, k) for k in Quote.__slots__] for code, q in ranked['quotes'].items()}
        coverage = dict(day=day, market=len(inputs[1]), funds=len(flows), valid=len(valid),
                        original=len(native), sw=len(sw_peers), used=len(selected),
                        industry='archive' if native else 'SW2', signals=len(primary), uniform=len(unified))
        records.append(coverage)
        if align:
            coverage['reconciled'] = additional
        store(output/'peers'/(compact+'.json.gz'), dict(coverage=coverage, ranked=selected,
                                                      sw=sw_peers if native else None))
        store(output/'frames'/(compact+'.json.gz'), dict(ranked, coverage=coverage))
        if len(records) % 40 == 0:
            print(len(records), day, coverage['industry'], len(valid), len(primary), flush=True)
    if len(records) < 450:
        raise ValueError('缺少完整的两年交易日历')
    store(output/'manifest.json.gz', dict(days=records, leg=leg, quote_fields=list(Quote.__slots__)))
    print('完成',len(records), Counter(x['industry'] for x in records), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=DATABASE)
    parser.add_argument('--out', type=Path, default=DEFAULT)
    parser.add_argument('--wait', type=int, default=0)
    parser.add_argument('--align', action='store_true', help='单独生成收盘价不一致时的涨跌额复核对照')
    args = parser.parse_args()
    db = open_db(args.db)
    try:
        build(db, args.out, args.wait, args.align)
    finally:
        db.close()


if __name__ == '__main__':
    main()
