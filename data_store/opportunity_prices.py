"""股票池入选后估值：仅单批次可验证复权价格进入正式涨幅。

交易日缺失、旧缓存复权不明和原始价只返回诊断状态，日线估值不代表成交。
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence
from datetime import datetime, timedelta
import math
from zoneinfo import ZoneInfo

import pandas as pd

from data_store import connection

# 个股行过滤:market_daily 同时存着 analysis/market_regime 写入的指数日 K
# (000001.SH 上证指数 / 399303.SZ 国证2000 等),其 6 位前缀会和真实个股代码
# 撞车(000001.SZ 是平安银行),取价时必须只认个股 ts_code。
STOCK_TS_CODE_FILTER = (
    "(ts_code LIKE '6%.SH' OR ts_code LIKE '0%.SZ' OR ts_code LIKE '3%.SZ' "
    " OR ts_code LIKE '%.BJ') AND ts_code NOT LIKE '39%.SZ'"
)

# 单日全市场行数下限:低于该值说明这天只有零星指数行/抓取被截断,不能当价格面用。
_MIN_ROWS_PER_DAY = 1000


def _iso(compact: str) -> str:
    s = str(compact or "")
    return f"{s[:4]}-{s[4:6]}-{s[6:]}" if len(s) == 8 and s.isdigit() else s


def _compact(iso: str) -> str:
    return str(iso or "").replace("-", "")


def _market_stock_dates(conn) -> List[str]:
    """market_daily 中「有全市场个股行」的交易日(YYYYMMDD 升序)。"""
    rows = conn.execute(
        f"""
        SELECT trade_date FROM market_daily
        WHERE {STOCK_TS_CODE_FILTER}
        GROUP BY trade_date HAVING COUNT(*) >= ?
        ORDER BY trade_date ASC
        """,
        (_MIN_ROWS_PER_DAY,),
    ).fetchall()
    return [str(r[0]) for r in rows]


def _market_prices_on(conn, trade_date: str, codes: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """某交易日全市场日线 → ``{code: {open, close}}``(只保留 ``codes`` 里的股票)。"""
    wanted = set(codes)
    if not wanted:
        return {}
    rows = conn.execute(
        f"""
        SELECT SUBSTR(ts_code, 1, 6) AS code, open, close FROM market_daily
        WHERE trade_date = ? AND {STOCK_TS_CODE_FILTER}
        """,
        (str(trade_date),),
    ).fetchall()
    return {
        str(r[0]): {"open": r[1], "close": r[2]}
        for r in rows
        if str(r[0]) in wanted
    }


def _ohlcv_entry_and_latest(conn, first_dates: Mapping[str, str], calendar: Sequence[str],
                            completed: str) -> Dict[str, Dict[str, Any]]:
    """Require the exact next session and every session through the valuation date."""
    from data_store.price_provenance import price_basis_status
    from scripts.analyze_installed_opportunities import _valid_bar, entry_untradeable
    out: Dict[str, Dict[str, Any]] = {}
    for code, first_date in first_dates.items():
        expected = [day for day in calendar if first_date < day <= completed]
        if not calendar or calendar[0] > first_date or not expected:
            continue
        frame = pd.read_sql_query(
            "SELECT substr(ts,1,10) AS day,open,high,low,close,volume,source,adjustment,batch_id,fetched_at "
            "FROM ohlcv WHERE code=? AND frequency='1d' AND substr(ts,1,10)>=? AND substr(ts,1,10)<=? ORDER BY ts",
            conn, params=(code, expected[0], expected[-1]))
        if frame.empty or frame.day.tolist() != expected:
            continue
        metadata = frame[['source', 'adjustment', 'batch_id', 'fetched_at']].drop_duplicates()
        frame.attrs['price_provenance'] = metadata.iloc[0].to_dict() if len(metadata) == 1 else {'mixed': True}
        if not price_basis_status(frame)['verified']:
            continue
        bars = frame.to_dict(orient='records')
        if not all(_valid_bar(bar) for bar in bars):
            continue
        prior = conn.execute("SELECT close FROM ohlcv WHERE code=? AND frequency='1d' AND substr(ts,1,10)<? "
                             "ORDER BY ts DESC LIMIT 1", (code, expected[0])).fetchone()
        bars[0]['pre_close'] = prior[0] if prior else None
        if entry_untradeable(bars):
            continue
        first, last = bars[0], bars[-1]
        previous = bars[-2]['close'] if len(bars) > 1 else first.get('pre_close')
        volume = last.get('volume')
        locked = previous is not None and last['high'] == last['low'] and last['open'] < previous
        blocked = locked or volume is None or not math.isfinite(float(volume)) or float(volume) <= 0
        out[code] = {
            "entry_date": expected[0], "entry_open": first['open'],
            "price_date": expected[-1], "latest_close": last['close'],
            "price_source": "ohlcv",
            "price_basis_status": 'verified_' + metadata.iloc[0]['adjustment'],
            "execution_status": 'exit_unresolved' if blocked else 'daily_bar_fill_unverified',
            "post_select_return_pct": _pct(first['open'], last['close']),
        }
    return out


def _pct(entry_open, latest_close) -> Optional[float]:
    try:
        entry = float(entry_open)
        close = float(latest_close)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(entry) or not math.isfinite(close) or entry <= 0 or close <= 0:
        return None
    return round((close - entry) / entry * 100, 2)


def post_selection_returns(first_dates: Mapping[str, str]) -> Dict[str, Dict[str, Any]]:
    """``{code: 首次入选日}`` → ``{code: {entry_date, entry_open, price_date,
    latest_close, post_select_return_pct, price_source}}``。

    没有可用价格的股票不出现在返回值里(调用方按 ``None`` 处理)。
    """
    clean = {
        str(code): str(day)
        for code, day in (first_dates or {}).items()
        if code and day
    }
    if not clean:
        return {}

    conn = connection.get_conn()
    from data_store.backtest_recommendation_repo import decision_calendar
    calendar = sorted({_iso(day) for day in decision_calendar(conn)})
    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    completed = (now.date() if now.hour >= 15 else now.date() - timedelta(days=1)).isoformat()
    out: Dict[str, Dict[str, Any]] = {}
    market_dates = [day for day in _market_stock_dates(conn) if _iso(day) <= completed]
    if market_dates:
        latest_date = market_dates[-1]
        latest = _market_prices_on(conn, latest_date, list(clean))
        # 买入基准日 = 首次入选之后第一个有全市场行情的交易日;同一基准日的
        # 股票合并成一次查询(全市场日线按 trade_date 建索引,逐日取最省)。
        by_entry_date: Dict[str, List[str]] = {}
        for code, first_date in clean.items():
            if code not in latest:
                continue  # 现价缺失(退市/停牌/北交所未覆盖)→ 交给 ohlcv 兜底
            entry_iso = next((d for d in calendar if d > first_date), None)
            entry_date = _compact(entry_iso) if entry_iso else None
            if calendar and calendar[0] <= first_date and entry_date in market_dates:
                by_entry_date.setdefault(entry_date, []).append(code)
        for entry_date, codes in by_entry_date.items():
            opens = _market_prices_on(conn, entry_date, codes)
            for code, px in opens.items():
                pct = _pct(px.get("open"), latest[code].get("close"))
                if pct is None:
                    continue
                out[code] = {
                    "entry_date": _iso(entry_date),
                    "entry_open": px.get("open"),
                    "price_date": _iso(latest_date),
                    "latest_close": latest[code].get("close"),
                    "post_select_return_pct": None,
                    "diagnostic_return_pct": pct,
                    "price_source": "market_daily",
                    "price_basis_status": "raw_unadjusted",
                    "execution_status": "unverified",
                }

    out.update(_ohlcv_entry_and_latest(conn, clean, calendar, completed))
    for code in clean:
        out.setdefault(code, {'post_select_return_pct': None, 'price_basis_status': 'missing_or_unverified_path',
                              'execution_status': 'unverified'})
    return out
