"""机会分期研究使用收盘快照。只读取本地记录，不在页面请求中采集行情。"""
from __future__ import annotations

import bisect
import json
import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from analysis.horizon_ranking import build_board, number
from data_store.connection import get_conn

logger = logging.getLogger(__name__)
NAMESPACE = 'opportunity_eod'


def _read(conn, namespace, key):
    hit = conn.execute('SELECT payload FROM kv_cache WHERE namespace=? AND key=?',
                       (namespace, key)).fetchone()
    return json.loads(hit[0]) if hit else None


def partition(conn, day):
    """复用大盘体检全市场日线与复权因子，也接受机会挖掘自行保存的配对数据。"""
    cached = _read(conn, NAMESPACE, day)
    if cached:
        return cached
    bars = _read(conn, 'market_capital', 'raw:daily:'+day)
    if not bars:
        return {}
    factors = _read(conn, 'market_capital', 'raw:adj_factor:'+day)
    if not factors:
        return {}
    stamp = day.replace('-', '')
    adj = {r['ts_code']: number(r.get('adj_factor')) for r in factors if r.get('trade_date') == stamp}
    return {r['ts_code']: [number(r.get('close')), number(r.get('vol')), number(r.get('amount')),
                           number(r.get('pct_chg')), adj.get(r['ts_code'])]
            for r in bars if r.get('trade_date') == stamp}


def collect_close(pro, stamp):
    """后台挖掘调用。复用已有截面，按日保存量价与因子，不写入桌面体检的缓存。"""
    from data_store import kv_repo
    day = datetime.strptime(stamp, '%Y%m%d').date().isoformat()
    cached = partition(get_conn(), day)
    if cached:
        return cached
    daily = pro.daily(trade_date=stamp, fields='ts_code,trade_date,close,vol,amount,pct_chg')
    if daily is None or daily.empty:
        return {}
    factors = pro.adj_factor(trade_date=stamp, fields='ts_code,trade_date,adj_factor')
    if factors is None or factors.empty:
        return {}
    adj = {r.ts_code: number(r.adj_factor) for r in factors.itertuples() if r.trade_date == stamp}
    rows = {r.ts_code: [number(r.close), number(r.vol), number(r.amount), number(r.pct_chg), adj.get(r.ts_code)]
            for r in daily.itertuples() if r.trade_date == stamp}
    if len(rows) >= 4000 and sum(bool(v[-1]) for v in rows.values()) >= len(rows)*.95:
        kv_repo.set_(NAMESPACE, day, rows)
    return rows


def _pool(items):
    rows = []
    for i, item in enumerate(items, 1):
        score = number(item.get('total_score'))
        if not score or score <= 0 or item.get('degraded'):
            continue
        signals = item.get('signals') or json.loads(item.get('signals_json') or '{}')
        if (signals.get('passed') is False or signals.get('skip_reason')
                or '超大市值过滤' in (signals.get('exclusions') or [])):
            continue
        rows.append(dict(code=item['code'], name=item.get('name'), source=item.get('source'),
                         rank=item.get('item_rank') or i, score=score, signals=signals,
                         scores=item.get('scores') or json.loads(item.get('scores_json') or '{}')))
    return rows[:30]


def close_evidence(conn, expected):
    """只用与指数日期一致的收盘体检，缺失或错日均不沿用旧压力。"""
    if not expected:
        return {}
    try:
        from analysis.market_health import build_health
        from analysis.market_health_fusion import build_fusion
        state = _read(conn, 'market_health', 'snapshot')
        if state and expected:
            health = build_health(state)
            if health['as_of'] == expected:
                cross = _read(conn, 'market_health', 'cross:'+expected) or {}
                fusion = build_fusion(health, cross, state.get('bars', {}).get('sh000001', []))
                return dict(stage=health['stage'], pressure=fusion['pressure'], pressure_as_of=expected)
    except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
        logger.warning('大盘收盘证据不可用: %s', exc)
    return {}


def _market(conn, expected, prices, regime):
    fresh = bool(expected and prices.get(expected))
    market = dict(fresh=fresh, regime=regime, stage=None, pressure=None, breadth=None, as_of=expected)
    moves = [move for _, move in prices.get(expected, {}).values() if move is not None]
    if moves:
        market['breadth'] = round(sum(x>0 for x in moves)*100/len(moves), 1)
    market.update(close_evidence(conn, expected))
    if not fresh:
        market['restriction'] = '收盘数据待更新，仅供观察'
    elif regime == 'risk_off' or (market['pressure'] or 0) >= 65:
        market['restriction'] = '风险收缩，暂停新增候选'
    elif regime not in ('neutral', 'risk_on', 'caution'):
        market['restriction'] = '风格未确认，仅供观察'
    else:
        market['restriction'] = None
    return market


def research(conn, meta, items):
    cutoff = datetime.fromisoformat(meta['run_at'])
    # 只采用报告时已经收盘的交易日。入场日按真实交易日历确定，周末重跑整份替换。
    through = cutoff.date() - timedelta(days=int(cutoff.hour < 15))
    dates = [datetime.strptime(str(r[0]), '%Y%m%d').date().isoformat()
             for r in conn.execute('SELECT cal_date FROM trade_calendar WHERE is_open=1 '
                                   'AND cal_date<=? ORDER BY cal_date DESC LIMIT 140',
                                   (through.strftime('%Y%m%d'),))][::-1]
    expected = dates[-1] if dates and (through-date.fromisoformat(dates[-1])).days <= 4 else None
    prices = {}
    for day in dates:
        raw = partition(conn, day)
        if not raw:
            continue
        prices[day] = {symbol.split('.')[0]: (close*factor, move)
                       for symbol,(close,vol,amount,move,factor) in raw.items()
                       if all(x and x>0 for x in (close,vol,amount,factor))}
    context = meta.get('extra') or json.loads(meta.get('extra_json') or '{}')
    market = _market(conn, expected, prices, context.get('market_regime', 'unknown'))
    while dates and not prices.get(dates[-1]):
        dates.pop()
    runs = {}
    if dates and meta.get('mode') == 'market_scan':
        for rid, day, stamp, extra in conn.execute("""
            SELECT id,run_date,run_at,extra_json FROM opportunity_run
            WHERE mode='market_scan' AND source=? AND ruleset_version=? AND config_hash IS ?
              AND run_date>=? AND run_date<? ORDER BY run_at,id
        """, (meta.get('source'), meta.get('ruleset_version'), meta.get('config_hash'),
              dates[0], dates[-1])):
            index = bisect.bisect_right(dates, day)
            runs[index] = (day, rid, stamp, json.loads(extra or '{}'))
    history, frozen = [], []
    for e,(day, rid, stamp, extra) in sorted(runs.items()):
        board = extra.get('horizons') or {}
        if board.get('version') == 1 and board.get('periods'):
            frozen.append((e, board['periods'], extra.get('recommended_codes') or []))
        if dates[e-1] == day and datetime.fromisoformat(stamp).hour < 15:
            continue  # 盘中发布的名单可以跟踪，但不能用当天收盘价构造当时的特征。
        rows = conn.execute('SELECT code,item_rank,total_score,degraded,scores_json,signals_json '
                            'FROM opportunity_item WHERE run_id=? ORDER BY item_rank LIMIT 50', (rid,))
        pool = _pool([dict(r) for r in rows])
        if len(pool) >= 10:
            history.append((day, e, pool))
    board = build_board(history, _pool(items), dates, prices, market, frozen)
    board.update(report_date=cutoff.date().isoformat(), version=1)
    return board


def plan_snapshot():
    """操作复核取最新全市场扫描，同日重跑不拼接各次的最高分。"""
    conn = get_conn()
    run = conn.execute("SELECT id,run_date,extra_json FROM opportunity_run WHERE mode='market_scan' "
                       "ORDER BY run_at DESC,id DESC LIMIT 1").fetchone()
    if not run:
        return {}
    rows = [dict(r) for r in conn.execute(
        'SELECT * FROM opportunity_item WHERE run_id=? ORDER BY item_rank LIMIT 50', (run['id'],))]
    by_code = {item['code']: item for item in rows}
    return dict(run_id=run['id'], date=run['run_date'],
                items=[by_code[row['code']] for row in _pool(rows)],
                horizons=json.loads(run['extra_json'] or '{}').get('horizons') or {})


def latest():
    conn = get_conn()
    run = conn.execute("SELECT * FROM opportunity_run WHERE mode='market_scan' "
                       "ORDER BY run_at DESC,id DESC LIMIT 1").fetchone()
    if not run:
        return {'available': False, 'message': '暂无全市场挖掘记录'}
    meta = dict(run)
    board = json.loads(meta.get('extra_json') or '{}').get('horizons')
    archived = bool(board)
    if not archived:
        rows = conn.execute('SELECT * FROM opportunity_item WHERE run_id=? ORDER BY item_rank LIMIT 50',
                            (meta['id'],))
        board = research(conn, meta, [dict(r) for r in rows])
    return dict(board, available=True, run_id=meta['id'], archived=archived,
                stale=(datetime.now(ZoneInfo('Asia/Shanghai')).date() -
                       date.fromisoformat(meta['run_date'])).days > 4)
