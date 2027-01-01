"""条件选股逐日数据。只读取安装版已有的交易日、资金、日线和当日归档。"""
from __future__ import annotations

import datetime as dt
import json
import math
from collections import Counter, defaultdict

from analysis.market_limits import a_share
from analysis.screener_portfolio import Quote
from data_store.tushare_client import yyyymmdd_to_iso as iso

# 全市场快照的完整性下限，只用于拒绝榜单和截断分片，不限制参与计算的股票数。
MIN_MARKET = 5000


def _raw(db, namespace, key, default):
    row = db.execute('SELECT payload FROM kv_cache WHERE namespace=? AND key=?', (namespace, key)).fetchone()
    if row:
        try:
            obj = json.loads(row[0])
            if isinstance(obj, type(default)):
                return obj
        except (ValueError, TypeError):
            pass
    return default


def _number(value):
    return value if isinstance(value, (int, float)) and math.isfinite(value) else None


def _positive(value):
    return (_number(value) or 0) > 0


def _dated_rows(db, name, day):
    rows = _raw(db, 'market_capital', 'raw:' + name + ':' + day, [])
    return {r['ts_code']: r for r in rows if isinstance(r, dict)
            and iso(r.get('trade_date')) == day and a_share(r.get('ts_code'))}


def _flow_ready(row):
    return (bool(row.get('name')) and _positive(row.get('close'))
            and _number(row.get('net_amount')) is not None and _number(row.get('pct_change')) is not None)


def _valid_batch(name, rows, day):
    if (len(rows) < MIN_MARKET or any(not isinstance(r, dict) or not r.get('ts_code')
            or iso(r.get('trade_date')) != day for r in rows)
            or len({r['ts_code'] for r in rows}) != len(rows)):
        return False
    if name == 'daily':
        return sum(a_share(r['ts_code']) and _positive(r.get('vol')) and _positive(r.get('pre_close'))
                   and _number(r.get('pct_chg')) is not None and _positive(r.get('low'))
                   and all(_positive(r.get(k)) and r['low'] <= r[k] <= (r.get('high') or 0)
                           for k in ('open', 'close')) for r in rows) >= MIN_MARKET
    if name == 'moneyflow_dc':
        return sum(a_share(r['ts_code']) and _flow_ready(r) for r in rows) >= MIN_MARKET
    return sum(a_share(r['ts_code']) and _number(r.get('turnover_rate')) is not None for r in rows) >= MIN_MARKET


def calendar(db, start, end):
    # 沪深300正式日线可补本机交易日历尚未覆盖的旧年度，不以单股有无报价判断开市。
    first = (dt.date.fromisoformat(start) - dt.timedelta(days=230)).strftime('%Y%m%d')
    last = (dt.date.fromisoformat(end) + dt.timedelta(days=20)).strftime('%Y%m%d')
    days = {iso(d) for d, in db.execute('''SELECT cal_date FROM trade_calendar
            WHERE is_open=1 AND cal_date BETWEEN ? AND ?''', (first, last))}
    index = {iso(d): px for d, px in db.execute('''SELECT trade_date,close FROM market_daily
             WHERE ts_code='000300.SH' AND trade_date BETWEEN ? AND ?''', (first, last)) if _positive(px)}
    return sorted(days | index.keys()), index


def fill_missing(db, start, end, legs, progress):
    """仅在用户请求补数时运行。逐日提交，失败不覆盖原缓存，不补造板块快照。"""
    from data_store import calendar_repo, daily_basic_repo, market_snapshot_repo, moneyflow_repo
    from webui.services.sector_depth_service import _records

    first = (dt.date.fromisoformat(start) - dt.timedelta(days=230)).strftime('%Y%m%d')
    last = end.replace('-', '')
    failed, filled = set(), Counter()
    progress(1, '核对交易日历')
    try:
        rows = _records('trade_cal', exchange='SSE', start_date=first, end_date=last, is_open='1')
        dates = [dt.date.fromisoformat(iso(r['cal_date'])).strftime('%Y%m%d') for r in rows
                 if str(r.get('is_open')) in ('1', '1.0')]
        calendar_repo.upsert([d for d in dates if first <= d <= last])
    except Exception:
        failed.add('交易日历')
    days, index = calendar(db, start, end)
    dates = [d for d in days if d < start][-119:] + [d for d in days if start <= d <= end]
    if not dates:
        return ['交易日历不可用，请检查软件数据源配置']
    import pandas as pd

    if any(d not in index for d in dates if d >= start):
        try:
            rows = _records('index_daily', ts_code='000300.SH', start_date=start.replace('-', ''), end_date=last)
            valid = [dict(r, trade_date=iso(r['trade_date']).replace('-', '')) for r in rows
                     if r['ts_code'] == '000300.SH' and start <= iso(r['trade_date']) <= end
                     and _positive(r.get('close')) and iso(r['trade_date']) not in index]
            if valid:
                market_snapshot_repo.upsert_daily_df(pd.DataFrame(valid))
        except Exception:
            failed.add('沪深300')
    first = dates[0].replace('-', '')
    daily = {iso(d) for d, in db.execute('''SELECT trade_date FROM market_daily
        WHERE trade_date BETWEEN ? AND ? AND open>0 AND high>=low AND vol>0 AND close>0 AND pct_chg IS NOT NULL
        GROUP BY trade_date HAVING COUNT(*)>=?''', (first, last, MIN_MARKET))}
    money = {d for d, in db.execute('''SELECT trade_date FROM moneyflow_dc WHERE top_n=0
        AND trade_date BETWEEN ? AND ? AND close>0 AND net_amount IS NOT NULL AND pct_change IS NOT NULL
        GROUP BY trade_date HAVING COUNT(*)>=?''', (dates[0], end, MIN_MARKET))}
    sources = [('daily', daily, market_snapshot_repo.upsert_daily_df),
               ('moneyflow_dc', money, lambda frame: moneyflow_repo.upsert_df(frame, top_n=0))]
    if any('turnover_min' in leg['conditions'].get('market', {}) for leg in legs):
        basic = {iso(d) for d, in db.execute('''SELECT trade_date FROM daily_basic WHERE turnover_rate IS NOT NULL
            GROUP BY trade_date HAVING COUNT(*)>=?''', (MIN_MARKET,))}
        sources.append(('daily_basic', basic, daily_basic_repo.upsert_df))
    rejected = Counter()
    for i, day in enumerate(reversed(dates)):
        progress(2 + int(i*37/len(dates)), '补齐全市场数据 ' + day)
        for name, ready, upsert in sources:
            if day in ready or name in failed or (name == 'daily_basic' and day < start):
                continue
            if name == 'moneyflow_dc' and sum(map(_flow_ready, _dated_rows(db, name, day).values())) >= MIN_MARKET:
                continue
            progress(2 + int(i*37/len(dates)), '补齐 ' + day + ' · ' + name)
            try:
                rows = _records(name, trade_date=day.replace('-', ''))
                if not _valid_batch(name, rows, day):
                    rejected[name] += 1
                    continue
                for row in rows:
                    row['trade_date'] = day.replace('-', '')
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    upsert(pd.DataFrame(rows))
                filled[name] += 1
            except Exception:
                failed.add(name)
    notes = ['已补齐 ' + name + ' ' + str(count) + ' 日' for name, count in filled.items()]
    notes.extend(f'{name} 有 {count} 日数据不完整或日期不符，保留原记录' for name, count in rejected.items())
    if failed:
        notes.append('部分数据源不可用，沿用本机有效记录（' + '、'.join(sorted(failed)) + '）')
    return notes


def sectors(db, day, cutoff):
    record = db.execute('''SELECT id FROM hot_sector_snapshot WHERE trade_date IN (?,?)
        AND board_count=10 AND stock_count>0 AND created_at>=? AND created_at<?
        ORDER BY created_at DESC,id DESC LIMIT 1''', (day, day.replace('-', ''), day+'T15:00', cutoff)).fetchone()
    hits = defaultdict(list)
    if record:
        for code, title, rank, amount in db.execute('''SELECT s.code,b.board_name,b.board_rank,b.main_net_inflow
                FROM hot_sector_stock s JOIN hot_sector_board b USING(snapshot_id,board_code)
                WHERE s.snapshot_id=? AND b.change_pct>0 AND b.board_rank BETWEEN 1 AND 10
                ORDER BY b.board_rank''', (record[0],)):
            hits[code].append((title, rank, amount))
    return bool(record), hits


def _bars(db, first, last, check):
    # 单次扫描供应商表，逐日释放已用的行，避免按交易日重复全表扫描。
    extras = defaultdict(lambda: defaultdict(list))
    for i, (source, symbol, day, o, h, l, c, v) in enumerate(db.execute('''SELECT source,symbol,ts,open,high,low,close,volume
            FROM provider_bar WHERE source IN ('sina','tencent') AND provisional=0 AND frequency='1d'
            AND ts BETWEEN ? AND ?''', (first, last))):
        if i % 10000 == 0:
            check()
        divisor = 100 if source == 'sina' or symbol.startswith('sh68') else 1
        extras[day][symbol[-6:]].append((o, h, l, c, v, divisor))
    for i, (code, raw) in enumerate(db.execute("SELECT key,payload FROM kv_cache WHERE namespace='screener_kline'")):
        if i % 100 == 0:
            check()
        try:
            bars = json.loads(raw)
        except (TypeError, ValueError):
            continue
        for b in bars if isinstance(bars, list) else []:
            if isinstance(b, dict) and first <= str(b.get('date')) <= last:
                extras[b['date']][code].append((b.get('open'), b.get('high'), b.get('low'),
                                               b.get('close'), b.get('volume'), None))
    return extras


def _merge_bar(day, px, daily, extra, units):
    original_vol = daily.get('vol')
    volume = original_vol if _positive(original_vol) else None
    prices, price_conflict, volume_conflict = None, False, False
    if daily.get('open'):
        extra = [(daily['open'], daily.get('high'), daily.get('low'), px, original_vol, 1), *extra]
    for o, h, l, c, v, divisor in extra:
        if (c != px or not all(_positive(x) and abs(x-round(x, 2)) < 1e-6 for x in (o, h, l))
                or not l <= min(o,c) <= max(o,c) <= h):
            continue
        if prices is None:
            prices = (o,h,l)
        elif prices != (o,h,l) and not daily.get('open'):
            price_conflict = True
        if not _positive(v):
            continue
        if divisor is None:
            # 未标单位的选股缓存，至少五次可核对的同日记录后才补量。
            if volume:
                ratio = v/volume
                units[1 if .99 <= ratio <= 1.01 else 100 if 99 <= ratio <= 101 else 0] += 1
            divisor = next(iter(units)) if len(units) == 1 and sum(units.values()) >= 5 else 0
        if divisor:
            if volume is None:
                volume = v/divisor
            elif not original_vol and abs(volume-v/divisor) > max(1., volume*.01):
                volume_conflict = True
    o, h, l = prices if prices and not price_conflict else (None, None, None)
    amount = daily.get('amount')
    return dict(date=day, close=px, open=o, high=h, low=l,
                volume=None if volume_conflict or (price_conflict and not original_vol) else volume,
                amount=amount*1000 if _positive(amount) else None)


def flow_rows(db, day):
    flows = _dated_rows(db, 'moneyflow_dc', day)
    if sum(map(_flow_ready, flows.values())) < MIN_MARKET:
        for r in db.execute('''SELECT ts_code,name,close,pct_change,net_amount,net_amount_rate,buy_elg_amount,
                 buy_elg_amount_rate,buy_lg_amount,buy_lg_amount_rate,buy_md_amount,buy_md_amount_rate,
                 buy_sm_amount,buy_sm_amount_rate,amount_unit FROM moneyflow_dc WHERE trade_date=? AND top_n=0''', (day,)):
            if a_share(r[0]) and not _flow_ready(flows.get(r[0], {})):
                item = dict(r)
                flows[r[0]] = item
    for item in flows.values():
        if item.get('amount_unit') == '元':
            for key in item:
                if key.endswith('amount') and item[key] is not None:
                    item[key] /= 10000
            item['amount_unit'] = '万元'
    return flows


def _source_rows(db, day):
    compact = day.replace('-', '')
    flows = flow_rows(db, day)
    bars = _dated_rows(db, 'daily', day)
    for r in db.execute('''SELECT ts_code,open,high,low,close,pre_close,pct_chg,vol,amount
                           FROM market_daily WHERE trade_date=?''', (compact,)):
        if a_share(r[0]):
            bars[r[0]] = dict(r)
    return flows, bars


class History:
    def __init__(self, db, first, last, check, *, official_only=False):
        self.db = db
        self.extras = {} if official_only else _bars(db, first, last, check)
        self.units = defaultdict(Counter)
        self.industry = {}
        self.last_price = {}
        self.previous = {}
        self.history = {}
        self.rejected = 0
        # 同一行业关系按最早可见时点更新，不能把今天的行业名单回填过去。
        self.labels = iter(db.execute('''SELECT code,industry,trade_date,updated_at FROM quant_radar_stock_daily
            WHERE trade_date<=? AND industry NOT IN ('','--','其他','次新股','未知','未分类')
            AND updated_at IS NOT NULL ORDER BY updated_at,trade_date''', (last,)))
        self.label = next(self.labels, None)

    def read(self, day, cutoff, *, inputs=None):
        while self.label and self.label[3] < cutoff:
            code, label, asof, _ = self.label
            if self.industry.get(code, ('', ''))[0] <= asof <= day:
                self.industry[code] = asof, label
            self.label = next(self.labels, None)
        flows, bars = inputs if inputs is not None else _source_rows(self.db, day)
        limits = _raw(self.db, 'market_limits_v1', 'day:'+day, {})
        events = {e.get('ts_code'): e for e in limits.get('events', []) if e.get('date') == day}
        quotes, extra = {}, self.extras.pop(day, {})
        full = len(bars) >= MIN_MARKET
        for key in flows.keys() | bars.keys():
            f, b = flows.get(key, {}), bars.get(key, {})
            if (full and not b) or (b and not _positive(b.get('vol'))):
                continue
            px, pct = (b.get('close'), b.get('pct_chg')) if b else (f.get('close'), f.get('pct_change'))
            if not _positive(px) or _number(pct) is None or pct <= -100:
                continue
            if not b and pct == 0 and f.get('net_amount') == 0 and not any(f.get(k) for k in (
                    'buy_elg_amount','buy_lg_amount','buy_md_amount','buy_sm_amount')):
                continue
            code = key[:6]
            prev = self.last_price.get(code)
            ref = b.get('pre_close') or round(px/(1+pct/100), 2)
            if prev and code in self.previous and abs((px/prev-1)*100-pct) <= .0051:
                ref = prev
            if not _positive(ref):
                continue
            self.last_price[code] = px
            name = str(f.get('name') or '')
            cap = 30 if key.endswith('.BJ') else 20 if code.startswith(('30', '68')) else 10
            if 'ST' in name.upper() and cap == 10:
                cap = 5
            event = events.get(key, {})
            cents = round(ref*100)
            up = event.get('up_limit') or (cents*(100+cap)+50)//100/100
            down = event.get('down_limit') or (cents*(100-cap)+50)//100/100
            net = _number(f.get('net_amount'))
            valid = bool(name and '退' not in name and f.get('close') == px and net is not None)
            self.rejected += int(not valid)
            q = Quote(name, px, pct, ref, up, down, net, _number(f.get('net_amount_rate')), valid)
            if valid and net > 0:
                q.streak = 1 + (self.previous[code].streak if code in self.previous else 0)
            quotes[code] = q
            history = self.history.setdefault(code, [])
            if prev and prev != ref and history:
                for bar in history:
                    for col in ('open','high','low','close'):
                        if bar[col] is not None:
                            bar[col] *= ref/prev
            rows = extra.get(code, [])
            if event:
                rows.append((event.get('open'), event.get('high'), event.get('low'), event.get('close'), None, 0))
            bar = _merge_bar(day, px, b, rows, self.units[code])
            history.append(bar)
            q.open, q.high, q.low, q.volume = (bar[k] for k in ('open', 'high', 'low', 'volume'))
            q.industry = self.industry.get(code, ('', ''))[1]
            if len(history) > 120:
                history.pop(0)
        for code in self.previous.keys() - quotes.keys():
            self.history.pop(code, None)
        self.previous = quotes
        return quotes, flows
