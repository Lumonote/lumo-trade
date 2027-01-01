"""把留出样本的日线、同日资金和历史行业变为有序信号。缺失成分不回填。"""
import argparse
from contextlib import closing
from datetime import date
import math
import time

from analysis.screener_portfolio import Quote
from data_store import screener_history as market
from scripts.backfill_reversal import DEFAULT, DATABASE, load, open_db, store
from scripts.reversal_inputs import classification, picks
from scripts.reversal_oos_source import ROOT, DC_GAP, DC_START, START, check
from scripts.validate_reversal import LEG
from webui.services import screener_replay as replay


def read_rows(root, method, day, wait):
    path = root/method/(day+'.json.gz')
    until = time.monotonic()+wait
    while not path.exists() and time.monotonic() < until:
        time.sleep(2)
    rows = load(path)
    check('stock_st' if method == 'st_verified' else method, day, rows)
    return {row['ts_code']: row for row in rows if market.a_share(row['ts_code'])}


def historical_names(events, day):
    """采用当日已生效、未到期且没有晚于当日公告的名称，未知名称只显示代码。"""
    names = {}
    for event in events:
        if (event['start_date'] <= day <= (event['end_date'] or '99991231')
                and (event['ann_date'] or '') <= day and event['name']):
            key = event['ts_code']
            if key not in names or names[key][0] < event['start_date']:
                names[key] = event['start_date'], event['name']
    return {k: v[1] for k, v in names.items()}


def proxy_flow(flow, bars, names, st):
    """大单与特大单的买入减卖出，金额单位万元。任何一个分项缺失都不代填。"""
    result = {}
    for key in flow.keys() & bars.keys():
        row = flow[key]
        amounts = [row.get(field) for field in ('buy_lg_amount', 'sell_lg_amount',
                                                'buy_elg_amount', 'sell_elg_amount')]
        if not all(type(x) in (int, float) and math.isfinite(x) and x >= 0 for x in amounts):
            continue
        name = st[key]['name'] if key in st else names.get(key, key[:6])
        net = round(amounts[0]-amounts[1]+amounts[2]-amounts[3], 2)
        result[key] = dict(name=name, net_amount=net, close=bars[key]['close'],
                           pct_change=bars[key]['pct_chg'])
    return result


def build(db, root, method, wait=0):
    raw = root/'source'
    start = START if method == 'moneyflow' else DC_START
    index = load(raw/'index.json.gz')
    dates = sorted(index)
    first = next(i for i, day in enumerate(dates) if day >= start)
    dates = dates[max(first-43, 0):]
    output = root/method
    members = load(DEFAULT/'source/index_member_all.json.gz')
    events = load(raw/'names.json.gz')
    hist = market.History(db, date.fromisoformat(dates[0]).isoformat(), '2024-12-31',
                          lambda: None, official_only=True)
    records, tracked = [], {}
    cond = LEG['conditions']
    for i, d in enumerate(dates):
        day = date.fromisoformat(d).isoformat()
        bars = read_rows(raw, 'daily', d, wait)
        if d < start:
            hist.read(day, day+'T23:59:59', inputs=({}, bars))
            continue
        paused = method == 'moneyflow_dc' and d == DC_GAP and not (raw/method/(d+'.json.gz')).exists()
        flows = {} if paused else read_rows(raw, method, d, wait)
        st = read_rows(raw, 'st_verified', d, wait)
        limits = read_rows(raw, 'stk_limit', d, wait)
        names = historical_names(events, d)
        if method == 'moneyflow':
            funds = proxy_flow(flows, bars, names, st)
        else:
            # 与前次主对照相同，收盘价不匹配的个股由 History.read 标为无效。
            funds = {k: row for k, row in flows.items() if k in bars}
        if not paused and len(funds) < len(bars)*.85:
            raise ValueError(f'{day} 个股资金覆盖过低 {len(funds)}/{len(bars)}')
        quotes, _ = hist.read(day, day+'T23:59:59', inputs=(funds, bars))
        valid, capped = {}, 0
        for key in bars:
            code = key[:6]
            q = quotes.get(code)
            if not q:
                continue
            limit = limits.get(key)
            if limit and limit['up_limit'] and limit['down_limit']:
                q.upper, q.lower = limit['up_limit'], limit['down_limit']
                capped += 1
            if q.valid and len(hist.history[code]) >= 21:
                valid[code] = q
        sw = classification(members, d)
        peers = replay.peers(valid, sw)
        if not paused and not peers:
            raise ValueError('当日同行覆盖不足 '+day)
        chosen = picks(valid, hist, peers, cond, {})
        frame = replay._frame(day, index[d], {'peers': peers}, quotes, hist, [chosen],
                              {code: valid[code].net for code in chosen}, [cond], valid,
                              [index[m] for m in dates[i-20:i+1]], tracked)
        if frame['available'][0] == paused:
            raise ValueError('当日信号不可用 '+day)
        frame['signals'].append(frame['signals'][0])
        frame['sw'] = {k: sw[k][1] for k in frame['quotes'] if k in sw}
        frame['quotes'] = {k: [getattr(q, field) for field in Quote.__slots__]
                           for k, q in frame['quotes'].items()}
        coverage = dict(day=day, market=len(bars), funds=len(flows), matched=len(funds),
                        valid=len(valid), original=0, sw=len(peers), used=len(peers), industry='SW2',
                        signals=len(chosen), uniform=len(chosen), st=len(st), limits=capped,
                        equal_close=sum(f['close'] == bars[k]['close'] for k, f in funds.items()),
                        source=method)
        records.append(coverage)
        store(output/'frames'/(d+'.json.gz'), dict(frame, coverage=coverage))
        store(output/'peers'/(d+'.json.gz'), dict(coverage=coverage, ranked=peers, sw=None))
        if len(records) % 50 == 0 or i+1 == len(dates):
            print(method, len(records), day, len(valid), len(chosen), flush=True)
    if len(records) != sum(d >= start for d in index):
        raise ValueError('交易日缺失')
    store(output/'manifest.json.gz', dict(days=records, leg=LEG, quote_fields=list(Quote.__slots__)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('method', choices=['moneyflow', 'moneyflow_dc'])
    parser.add_argument('--wait', type=int, default=0)
    args = parser.parse_args()
    with closing(open_db(DATABASE)) as db:
        build(db, ROOT, args.method, args.wait)
