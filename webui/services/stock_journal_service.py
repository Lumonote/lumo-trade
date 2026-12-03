"""Local decision journal with immutable, server-captured market evidence.

Mention search never performs a network request. Quotes are optional and bounded;
missing data does not prevent writing. Every observation retains its own date.
"""
from __future__ import annotations

from contextlib import contextmanager
from calendar import monthrange
from datetime import date, datetime, timedelta
import hashlib
import json
import logging
import math
from pathlib import Path
import re
import sqlite3
import threading
import time
import unicodedata
from uuid import uuid4
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)
_TZ = ZoneInfo("Asia/Shanghai")
_KINDS = {"observation", "research", "decision", "trade", "review"}
_CODE = re.compile(r"\d{6}\Z")
_ID = re.compile(r"[A-Za-z0-9_-]{8,80}\Z")
_INDICATORS = ("MA5", "MA10", "MA20", "MA60", "RSI14", "MACD_DIF", "MACD_DEA",
               "MACD_HIST", "KDJ_K", "KDJ_D", "KDJ_J", "ATR14", "BOLL_UPPER", "BOLL_MIDDLE", "BOLL_LOWER")


class JournalConflict(ValueError):
    """A request ID already belongs to different content."""


class JournalNotFound(ValueError):
    """The requested entry does not exist."""


def _num(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (ValueError, TypeError):
        return None


def _day(value):
    text = str(value or "")
    if re.fullmatch(r"\d{8}", text):
        text = f"{text[:4]}-{text[4:6]}-{text[6:]}"
    return text[:10] or None


def _text(value, label, maximum, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"{label}必须为文本")
    value = value.strip()
    if len(value) > maximum:
        raise ValueError(f"{label}不能超过 {maximum} 字")
    if required and not value:
        raise ValueError(f"请填写{label}")
    return value


def _identifier(value=None):
    value = value or str(uuid4())
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("无效的记录标识")
    return value


def _code(value):
    text = str(value or "").strip().upper()
    text = re.sub(r"^(SH|SZ|BJ)", "", text)
    text = re.sub(r"\.(SH|SZ|BJ)$", "", text)
    if not _CODE.fullmatch(text):
        raise ValueError("请输入有效的六位 A 股代码")
    return text


def _dump(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)


def _date_text(value, label):
    value = _text(value, label, 10, required=True)
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError:
        raise ValueError(f"{label}格式应为 YYYY-MM-DD") from None
    return value


def _search_text(value):
    return unicodedata.normalize("NFKC", value).casefold() if isinstance(value, str) else ""


def _search_terms(value, label):
    # instr() treats SQL wildcard characters as ordinary text. Normalize both
    # sides, so pasted full-width codes and mixed-case names behave consistently.
    return list(dict.fromkeys(_search_text(_text(value, label, 100)).split()))


def _search_json_text(raw, section):
    """Only user-authored decisions or saved sector names are searchable.

    Searching raw JSON would incorrectly match keys, timestamps, data sources,
    and indicator parameters in nearly every entry.
    """
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return ""
    if not isinstance(value, dict):
        return ""
    if section == "decision":
        values = [value.get(key) for key in ("thesis", "evidence", "counterevidence", "plan")]
    else:
        sector = value.get("sector")
        if not isinstance(sector, dict):
            return ""
        values = [sector.get("name")]
        boards = sector.get("boards")
        if isinstance(boards, list):
            values.extend(board.get("name") if isinstance(board, dict) else board for board in boards)
    return "\n".join(_search_text(value) for value in values if isinstance(value, str))


class StockJournalService:
    def __init__(self, db_path, *, watchlist_service=None, connection_provider=None,
                 universe_provider=None, quote_provider=None, clock=None, quote_timeout=3.0):
        self.db_path = Path(db_path)
        self._watchlist = watchlist_service
        self._connection_provider = connection_provider
        self._universe_provider = universe_provider
        self._quote_provider = quote_provider or (self._default_quotes if watchlist_service else None)
        self._clock = clock or (lambda: datetime.now(_TZ))
        self._quote_timeout = max(0, min(float(quote_timeout), 5.0))
        self._quote_slots = threading.BoundedSemaphore(4)
        self._catalog = []
        self._catalog_at = 0.0
        self._catalog_lock = threading.Lock()

    def _now(self):
        now = self._clock()
        return now.replace(tzinfo=_TZ) if now.tzinfo is None else now.astimezone(_TZ)

    @contextmanager
    def _connect(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            conn.create_function("journal_text", 1, _search_text, deterministic=True)
            conn.create_function("journal_json_text", 2, _search_json_text, deterministic=True)
            conn.execute("PRAGMA foreign_keys=ON")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS journal_entries (
                    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, title TEXT NOT NULL,
                    body TEXT NOT NULL, kind TEXT NOT NULL, review_on TEXT NOT NULL,
                    decision_json TEXT NOT NULL, request_hash TEXT NOT NULL,
                    journal_date TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS journal_snapshots (
                    id TEXT PRIMARY KEY, code TEXT NOT NULL, name TEXT NOT NULL,
                    captured_at TEXT NOT NULL, payload_json TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS journal_entry_snapshots (
                    entry_id TEXT NOT NULL REFERENCES journal_entries(id),
                    snapshot_id TEXT NOT NULL REFERENCES journal_snapshots(id),
                    position INTEGER NOT NULL, PRIMARY KEY(entry_id, snapshot_id));
                CREATE TABLE IF NOT EXISTS journal_reviews (
                    id TEXT PRIMARY KEY, entry_id TEXT NOT NULL REFERENCES journal_entries(id),
                    created_at TEXT NOT NULL, body TEXT NOT NULL, process TEXT NOT NULL,
                    outcome TEXT NOT NULL, request_hash TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS journal_entry_date ON journal_entries(created_at DESC);
                CREATE INDEX IF NOT EXISTS journal_snapshot_code ON journal_snapshots(code,captured_at DESC);
                CREATE INDEX IF NOT EXISTS journal_review_entry ON journal_reviews(entry_id,created_at);
            """)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(journal_entries)")}
            if "journal_date" not in columns:
                # Serialize the schema change across processes and recheck after the
                # lock; another desktop instance may have migrated in the meantime.
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    columns = {row[1] for row in conn.execute("PRAGMA table_info(journal_entries)")}
                    if "journal_date" not in columns:
                        conn.execute("ALTER TABLE journal_entries ADD COLUMN journal_date TEXT NOT NULL DEFAULT ''")
                        conn.execute("UPDATE journal_entries SET journal_date=substr(created_at,1,10)")
            conn.execute("CREATE INDEX IF NOT EXISTS journal_entry_calendar ON journal_entries(journal_date,created_at DESC)")
            with conn:
                yield conn
        finally:
            conn.close()

    def _data(self, sql, params=()):
        try:
            if self._connection_provider is not None:
                conn = self._connection_provider()
            else:
                from data_store.connection import get_conn
                conn = get_conn()
            return [dict(row) for row in conn.execute(sql, params).fetchall()]
        except sqlite3.Error as exc:
            logger.debug("Journal local data unavailable: %s", exc)
            return []

    @staticmethod
    def _stock(row):
        code = str(row.get("code") or row.get("stock_code") or "")
        if not _CODE.fullmatch(code):
            return None
        return {"code": code, "name": str(row.get("name") or row.get("stock_name") or ""),
                "sector": str(row.get("industry") or row.get("sector") or ""),
                "price": _num(row.get("price", row.get("latest_close"))),
                "change_pct": _num(row.get("change_pct", row.get("latest_change_pct"))),
                "as_of": _day(row.get("trade_date") or row.get("as_of") or row.get("snapshot_date")),
                "pinyin": str(row.get("pinyin") or ""), "initials": str(row.get("initials") or "")}

    def _local_catalog(self):
        with self._catalog_lock:
            if self._catalog_at and time.monotonic() - self._catalog_at < 60:
                return self._catalog
            if self._universe_provider:
                rows = self._universe_provider() or []
            else:
                today = self._now().date().isoformat()
                rows = self._data("""SELECT code,name,industry,price,change_pct,trade_date
                    FROM quant_radar_stock_daily WHERE trade_date=(
                    SELECT MAX(trade_date) FROM quant_radar_stock_daily WHERE trade_date<=?)""", (today,))
                # Existing pattern library complements stocks not in the radar snapshot.
                pattern_path = self.db_path.parent / "pattern_fingerprints.db"
                if pattern_path.is_file():
                    try:
                        with sqlite3.connect(pattern_path.resolve().as_uri() + "?mode=ro", uri=True) as conn:
                            conn.row_factory = sqlite3.Row
                            rows += [dict(r) for r in conn.execute("""SELECT stock_code,stock_name,industry,
                                latest_close,latest_change_pct,snapshot_date FROM pattern_fingerprints""")]
                    except sqlite3.Error:
                        pass
                rows += self._data("""SELECT s.code,s.name,s.price,s.change_pct,h.trade_date
                    FROM hot_sector_stock s JOIN hot_sector_snapshot h ON h.id=s.snapshot_id
                    WHERE h.id=(SELECT id FROM hot_sector_snapshot WHERE trade_date<=?
                    ORDER BY trade_date DESC,id DESC LIMIT 1)""", (today,))
            seen = {}
            for row in rows:
                item = self._stock(row)
                if item and item["code"] not in seen:
                    seen[item["code"]] = item
            self._catalog = list(seen.values())
            self._catalog_at = time.monotonic()
            return self._catalog

    def search_stocks(self, query="", limit=12):
        query = _text(query, "搜索内容", 80).lstrip("@＠").casefold()
        try:
            limit = max(1, min(int(limit or 12), 30))
        except (TypeError, ValueError):
            raise ValueError("无效的搜索数量") from None
        with self._connect() as conn:
            recent = [json.loads(row[0]) for row in conn.execute(
                "SELECT payload_json FROM journal_snapshots ORDER BY captured_at DESC,rowid DESC LIMIT 80")]
        favorites = self._watchlist.list_items() if self._watchlist else []
        catalog = self._local_catalog()
        by_code = {row["code"]: row for row in catalog}
        ordered, seen = [], set()
        for raw in favorites + [{**row, "price": row["quote"].get("price"),
                                  "change_pct": row["quote"].get("change_pct"),
                                  "sector": row["sector"].get("name"),
                                  "as_of": row["quote"].get("as_of")} for row in recent] + catalog:
            item = self._stock(raw)
            if item and item["code"] not in seen:
                seen.add(item["code"])
                base = by_code.get(item["code"], {})
                ordered.append({**item, **base, **{k: v for k, v in item.items() if v not in (None, "")}})
        code_query = re.sub(r"^(sh|sz|bj)|\.(sh|sz|bj)$", "", query)
        if query:
            ranked = []
            for pos, item in enumerate(ordered):
                name = item["name"].casefold()
                if code_query == item["code"] or query == name:
                    rank = 0
                elif item["code"].startswith(code_query) or name.startswith(query):
                    rank = 1
                elif any(query in str(item.get(key, "")).casefold() for key in ("name", "sector", "pinyin", "initials")):
                    rank = 2
                else:
                    continue
                ranked.append((rank, pos, item))
            ordered = [item for _, _, item in sorted(ranked, key=lambda row: row[:2])]
            if not ordered and _CODE.fullmatch(code_query):
                ordered = [{"code": code_query, "name": "", "sector": "", "price": None,
                            "change_pct": None, "as_of": None, "unverified": True}]
        return {"stocks": ordered[:limit], "count": len(ordered[:limit]), "query": query,
                "source": "local", "catalog_count": len(catalog)}

    def _quote(self, code):
        if not self._quote_provider or not self._quote_slots.acquire(blocking=False):
            return {}
        ready, result = threading.Event(), {}

        def run():
            try:
                result.update((self._quote_provider([code]) or {}).get(code) or {})
            except Exception as exc:  # Network failure must never block journal writing.
                logger.debug("Journal quote unavailable: %s", exc)
            finally:
                self._quote_slots.release()
                ready.set()

        threading.Thread(target=run, daemon=True, name="journal-quote").start()
        return result.copy() if ready.wait(self._quote_timeout) else {}

    def _default_quotes(self, codes):
        # Tencent's small quote response is usually quicker than the full Eastmoney
        # request. Retain the shared provider's fallbacks, within our overall budget.
        quick = getattr(self._watchlist, "_quotes_tencent", None)
        if quick:
            try:
                quotes = quick(codes)
                if quotes:
                    return quotes
            except Exception:
                pass
        return self._watchlist.quotes(codes)

    def _market_cache(self, key):
        rows = self._data("SELECT payload FROM kv_cache WHERE namespace='market_health' AND key=?", (key,))
        try:
            payload = json.loads(rows[0]["payload"]) if rows else {}
            return payload if isinstance(payload, dict) else {}
        except (TypeError, ValueError):
            return {}

    def _bars(self, code, last_day):
        """Use one price basis only; never splice adjusted and unadjusted prices."""
        rows = self._data("""SELECT ts AS date,open,high,low,close,volume,amount,
            source,adjustment,batch_id FROM ohlcv WHERE code=? AND frequency='1d'
            AND substr(ts,1,10)<=? ORDER BY ts DESC LIMIT 200""", (code, last_day))
        basis = {(row.get("source"), row.get("adjustment"), row.get("batch_id")) for row in rows}
        if rows and len(basis) == 1 and rows[0].get("source") and rows[0].get("adjustment") in {"qfq", "hfq", "none"}:
            return list(reversed(rows)), rows[0]["source"], rows[0]["adjustment"]
        suffix = "SH" if code.startswith("6") else "BJ" if code.startswith(("4", "8", "9")) else "SZ"
        rows = self._data("""SELECT trade_date AS date,open,high,low,close,vol AS volume,amount
            FROM market_daily WHERE ts_code=? AND replace(trade_date,'-','')<=?
            ORDER BY trade_date DESC LIMIT 200""", (f"{code}.{suffix}", last_day.replace("-", "")))
        return list(reversed(rows)), "market_daily" if rows else None, "none" if rows else "unknown"

    @staticmethod
    def _technical(rows, source, adjustment):
        result = {"period": "1d", "adjustment": adjustment, "source": source,
                  "as_of": _day(rows[-1].get("date")) if rows else None, "bars_count": len(rows),
                  "indicators": dict.fromkeys(_INDICATORS),
                  "parameters": {"MA": [5, 10, 20, 60], "RSI": {"period": 14, "method": "simple"},
                                 "MACD": {"fast": 12, "slow": 26, "signal": 9, "histogram_multiplier": 1},
                                 "KDJ": [9, 3, 3], "ATR": {"period": 14, "method": "simple"},
                                 "BOLL": {"period": 20, "std": 2, "ddof": 1}}}
        if not rows:
            return result
        import pandas as pd
        from analysis.technical_analysis import TechnicalAnalysis as TA
        df = pd.DataFrame(rows)
        for key in ("open", "high", "low", "close"):
            df[key] = pd.to_numeric(df[key], errors="coerce")
        prices = df[["open", "high", "low", "close"]]
        if (prices.isna().any().any() or (prices <= 0).any().any()
                or (df.high < prices.max(axis=1)).any() or (df.low > prices.min(axis=1)).any()):
            result["unavailable_reason"] = "日线含缺失或无效价格，未计算技术指标"
            return result
        out = result["indicators"]
        for period in (5, 10, 20, 60):
            out[f"MA{period}"] = _num(TA.calculate_ma(df.close, period).iloc[-1])
        if len(df) >= 15:
            out["RSI14"] = _num(TA.calculate_rsi(df.close).iloc[-1])
            out["ATR14"] = _num(TA.calculate_atr(df.high, df.low, df.close).iloc[-1])
        if len(df) >= 35:
            for key, series in zip(("MACD_DIF", "MACD_DEA", "MACD_HIST"), TA.calculate_macd(df.close)):
                out[key] = _num(series.iloc[-1])
        if len(df) >= 9:
            for key, series in zip(("KDJ_K", "KDJ_D", "KDJ_J"), TA.calculate_kdj(df.high, df.low, df.close)):
                out[key] = _num(series.iloc[-1])
        if len(df) >= 20:
            for key, series in zip(("BOLL_UPPER", "BOLL_MIDDLE", "BOLL_LOWER"), TA.calculate_bollinger_bands(df.close)):
                out[key] = _num(series.iloc[-1])
        return result

    def _sector(self, code, as_of):
        info = self._data("""SELECT industry,trade_date FROM quant_radar_stock_daily
            WHERE code=? AND industry<>'' AND trade_date<=? ORDER BY trade_date DESC LIMIT 1""", (code, as_of))
        boards = self._data("""SELECT b.board_name AS name,b.board_type AS type,b.change_pct,
            h.trade_date AS as_of,h.source FROM hot_sector_stock s
            JOIN hot_sector_board b ON b.snapshot_id=s.snapshot_id AND b.board_code=s.board_code
            JOIN hot_sector_snapshot h ON h.id=s.snapshot_id WHERE s.code=? AND h.id=(
            SELECT s2.snapshot_id FROM hot_sector_stock s2 JOIN hot_sector_snapshot h2 ON h2.id=s2.snapshot_id
            WHERE s2.code=? AND h2.trade_date<=? ORDER BY h2.trade_date DESC,h2.id DESC LIMIT 1)
            ORDER BY b.board_rank LIMIT 12""", (code, code, as_of))
        result = {"name": info[0]["industry"] if info else "", "boards": boards,
                  "as_of": info[0]["trade_date"] if info else None, "source": "quant_radar_stock_daily" if info else None}
        if result["name"]:
            daily = self._data("""SELECT trade_date,pct_chg_mean,breadth,member_count,provisional
                FROM sector_daily_metrics WHERE sector=? AND sector_type='行业' AND trade_date<=?
                ORDER BY trade_date DESC LIMIT 1""", (result["name"], as_of))
            if daily:
                row = daily[0]
                result.update(change_pct=row["pct_chg_mean"], breadth=row["breadth"],
                              member_count=row["member_count"], as_of=row["trade_date"],
                              source="sector_daily_metrics（成分股等权涨跌幅）", provisional=bool(row["provisional"]))
        elif boards:
            industry = next((b for b in boards if b.get("type") == "行业"), None)
            if industry:
                result.update(name=industry["name"], as_of=industry["as_of"], source=industry.get("source"))
        return result

    def _market(self, last_day):
        indices = []
        saved = self._market_cache("snapshot")
        live = self._market_cache("live_quotes")
        now = self._now()
        for code, name in (("sh000001", "上证指数"), ("sz399001", "深证成指"),
                           ("sh000300", "沪深300"), ("sz399006", "创业板指")):
            rows = self._data("""SELECT source,ts,close FROM provider_bar
                WHERE symbol=? AND frequency='1d' AND provisional=0 AND substr(ts,1,10)<=?
                AND close>0 ORDER BY ts DESC LIMIT 8""", (code, last_day))
            cached_rows = [r for r in (saved.get("bars") or {}).get(code, [])
                           if isinstance(r, dict) and _day(r.get("date") or r.get("day"))
                           and _day(r.get("date") or r.get("day")) <= last_day
                           and not r.get("provisional") and (_num(r.get("close")) or 0) > 0]
            cached_rows.sort(key=lambda r: str(r.get("date") or r.get("day")), reverse=True)
            if cached_rows and (not rows or _day(cached_rows[0].get("date") or cached_rows[0].get("day")) > _day(rows[0]["ts"])):
                rows = [{"ts": r.get("date") or r.get("day"), "close": _num(r["close"]),
                         "source": saved.get("source") or "market_health:已保存大盘快照"} for r in cached_rows[:2]]
            if rows:
                source = rows[0]["source"]
                series = [r for r in rows if r["source"] == source]
                latest = series[0]
                previous = series[1]["close"] if len(series) > 1 else None
                indices.append({"code": code, "name": name, "value": _num(latest["close"]),
                                "change_pct": (latest["close"] / previous - 1) * 100 if previous else None,
                                "as_of": _day(latest["ts"]), "source": source, "kind": "daily_close"})
            else:
                indices.append({"code": code, "name": name, "value": None, "change_pct": None,
                                "as_of": None, "source": None, "kind": "unavailable"})
            quote = (live.get("quotes") or {}).get(code) or {}
            try:
                stamp = datetime.fromisoformat(str(quote.get("quote_at") or ""))
                stamp = stamp.replace(tzinfo=_TZ) if stamp.tzinfo is None else stamp.astimezone(_TZ)
            except ValueError:
                stamp = None
            price, previous = _num(quote.get("price")), _num(quote.get("previous_close"))
            if (stamp and stamp <= now and price and price > 0
                    and stamp.date().isoformat() >= (indices[-1]["as_of"] or "")):
                indices[-1].update(value=price, change_pct=(price / previous - 1) * 100 if previous and previous > 0 else None,
                                   as_of=stamp.isoformat(timespec="seconds"), source=quote.get("source"),
                                   kind="cached_quote", fetched_at=live.get("fetched_at"))
        dates = self._data("SELECT MAX(trade_date) AS day FROM market_daily WHERE replace(trade_date,'-','')<=?", (last_day.replace("-", ""),))
        day = dates[0].get("day") if dates else None
        breadth = None
        if day:
            rows = self._data("""SELECT SUM(pct_chg>0) AS up,SUM(pct_chg<0) AS down,
                SUM(pct_chg=0) AS flat,COUNT(pct_chg) AS total FROM market_daily WHERE trade_date=?""", (day,))
            if rows and rows[0]["total"]:
                breadth = {**rows[0], "as_of": _day(day), "source": "market_daily（本地已覆盖股票）"}
        return {"indices": indices, "breadth": breadth}

    def capture_snapshot(self, body):
        code = _code(body.get("code"))
        name = _text(body.get("name"), "股票名称", 80)
        now = self._now()
        today = now.date().isoformat()
        # Intraday incomplete candles must not masquerade as a completed daily indicator.
        closed_day = (now.date() - timedelta(days=1)).isoformat() if now.hour < 15 else today
        warnings = []
        rows, source, adjustment = self._bars(code, closed_day)
        raw = self._quote(code)
        cached = self._data("""SELECT name,price,change_pct,turnover,volume_ratio,amplitude,main_net_inflow,trade_date
            FROM quant_radar_stock_daily WHERE code=? AND trade_date<=? ORDER BY trade_date DESC LIMIT 1""", (code, today))
        suffix = "SH" if code.startswith("6") else "BJ" if code.startswith(("4", "8", "9")) else "SZ"
        daily = self._data("""SELECT close AS price,pct_chg AS change_pct,trade_date
            FROM market_daily WHERE ts_code=? AND replace(trade_date,'-','')<=?
            AND close>0 ORDER BY trade_date DESC LIMIT 1""", (f"{code}.{suffix}", closed_day.replace("-", "")))
        local_quotes = [{**r, "source": "market_daily", "kind": "daily_close"} for r in daily]
        local_quotes += [{**r, "source": "quant_radar_stock_daily", "kind": "cached_quote"} for r in cached]
        local_quotes = [r for r in local_quotes if (_num(r.get("price")) or 0) > 0]
        local_quotes.sort(key=lambda r: _day(r["trade_date"]) or "", reverse=True)
        quote = {"price": None, "change_pct": None, "as_of": None, "source": None, "kind": "unavailable"}
        if _num(raw.get("price")) is not None and _num(raw["price"]) > 0:
            quote.update(price=_num(raw["price"]), change_pct=_num(raw.get("change_pct")),
                         as_of=raw.get("quote_time") or raw.get("quote_date"),
                         source=raw.get("source") or "自选股行情服务（东财 / 腾讯）", kind="quote")
            name = str(raw.get("name") or name)
            if not quote["as_of"]:
                warnings.append("报价源未提供行情时点；抓取时间不等于成交时间。")
        elif local_quotes:
            last = local_quotes[0]
            quote.update(price=_num(last["price"]), change_pct=_num(last.get("change_pct")),
                         as_of=_day(last["trade_date"]), source=last["source"], kind=last["kind"])
            warnings.append("实时报价不可用，价格为本地已保存行情，请按行情时点解读。")
        else:
            warnings.append("行情暂不可用，已保留股票关联；缺失数值不会填为零。")
        quote["fetched_at"] = now.isoformat(timespec="seconds")
        if rows:
            quote["daily_bar"] = {k: rows[-1].get(k) for k in ("date", "open", "high", "low", "close", "volume", "amount")}
            quote["daily_bar"].update(source=source, adjustment=adjustment,
                                      volume_unit="手" if source == "market_daily" else "unknown",
                                      amount_unit="千元" if source == "market_daily" else "unknown")
        if cached:
            quote["daily_metrics"] = {**cached[0], "as_of": cached[0]["trade_date"], "source": "quant_radar_stock_daily",
                                      "main_net_inflow_unit": "元"}
            name = name or cached[0]["name"]
        sector, market = self._sector(code, today), self._market(closed_day)
        technical = self._technical(rows, source, adjustment)
        if not sector["name"] and not sector["boards"]:
            warnings.append("本地尚无该股板块信息。")
        if not any(item["value"] is not None for item in market["indices"]):
            warnings.append("本地尚无大盘指数日线。")
        if len(rows) < 60:
            warnings.append(f"可用完整日线 {len(rows)} 根；样本不足的指标保留为空。")
        if adjustment == "none" and rows:
            warnings.append("技术指标使用不复权日线，除权除息可能影响跨日比较。")
        if technical.get("unavailable_reason"):
            warnings.append(technical["unavailable_reason"])
        if quote["as_of"] and _day(quote["as_of"]) != today:
            warnings.append("报价日期早于记录日期，请按行情时点解读。")
        snapshot = {"id": str(uuid4()), "code": code, "name": name or code,
                    "captured_at": now.isoformat(timespec="seconds"), "quote": quote,
                    "sector": sector, "market": market, "technical": technical, "warnings": warnings}
        with self._connect() as conn:
            conn.execute("INSERT INTO journal_snapshots VALUES(?,?,?,?,?)",
                         (snapshot["id"], code, snapshot["name"], snapshot["captured_at"], _dump(snapshot)))
        return {"snapshot": snapshot}

    def _entry(self, conn, entry_id):
        row = conn.execute("SELECT * FROM journal_entries WHERE id=?", (entry_id,)).fetchone()
        if row is None:
            raise JournalNotFound("日记不存在")
        entry = dict(row)
        entry.pop("request_hash")
        entry["decision"] = json.loads(entry.pop("decision_json"))
        entry["snapshots"] = [json.loads(r[0]) for r in conn.execute("""SELECT s.payload_json
            FROM journal_entry_snapshots es JOIN journal_snapshots s ON s.id=es.snapshot_id
            WHERE es.entry_id=? ORDER BY es.position""", (entry_id,))]
        entry["reviews"] = [dict(r) for r in conn.execute("""SELECT id,created_at,body,process,outcome
            FROM journal_reviews WHERE entry_id=? ORDER BY created_at,rowid""", (entry_id,))]
        return entry

    def get_entry(self, entry_id):
        with self._connect() as conn:
            return {"entry": self._entry(conn, _identifier(entry_id))}

    def list_entries(self, query="", code="", limit=100, offset=0, day="", stock="", sector=""):
        terms = _search_terms(query, "搜索内容")
        stock_terms = _search_terms(stock, "股票筛选")
        sector_terms = _search_terms(sector, "板块筛选")
        code = _code(code) if code else ""
        day = _date_text(day, "日记日期") if day else ""
        try:
            limit, offset = max(1, min(int(limit or 100), 200)), max(0, int(offset or 0))
        except (TypeError, ValueError):
            raise ValueError("无效的分页参数") from None
        where, params = [], []
        snapshots = "SELECT 1 FROM journal_entry_snapshots es JOIN journal_snapshots s ON s.id=es.snapshot_id WHERE es.entry_id=e.id"
        stock_match = "instr(journal_text(s.name),?)>0 OR instr(journal_text(s.code),?)>0"
        sector_match = "instr(journal_json_text(s.payload_json,'sector'),?)>0"
        for term in terms:
            where.append("(" + " OR ".join((
                "instr(journal_text(e.title),?)>0",
                "instr(journal_text(e.body),?)>0",
                "instr(journal_json_text(e.decision_json,'decision'),?)>0",
                "EXISTS (SELECT 1 FROM journal_reviews r WHERE r.entry_id=e.id AND "
                "(instr(journal_text(r.body),?)>0 OR instr(journal_text(r.process),?)>0 OR instr(journal_text(r.outcome),?)>0))",
                f"EXISTS ({snapshots} AND ({stock_match} OR {sector_match}))",
            )) + ")")
            params.extend([term] * 9)
        for term in stock_terms:
            where.append(f"EXISTS ({snapshots} AND ({stock_match}))")
            params.extend([term] * 2)
        for term in sector_terms:
            where.append(f"EXISTS ({snapshots} AND {sector_match})")
            params.append(term)
        if code:
            where.append(f"EXISTS ({snapshots} AND s.code=?)")
            params.append(code)
        if day:
            where.append("e.journal_date=?")
            params.append(day)
        clause = " WHERE " + " AND ".join(where) if where else ""
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM journal_entries e" + clause, params).fetchone()[0]
            ids = conn.execute("SELECT e.id FROM journal_entries e" + clause + " ORDER BY e.created_at DESC,e.rowid DESC LIMIT ? OFFSET ?", (*params, limit, offset)).fetchall()
            return {"entries": [self._entry(conn, r[0]) for r in ids], "total": total,
                    "has_more": total > offset + limit, "offset": offset}

    def calendar(self, month=""):
        month = self._now().strftime("%Y-%m") if month in (None, "") else _text(month, "月份", 7)
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            raise ValueError("月份格式应为 YYYY-MM")
        try:
            first = date.fromisoformat(month + "-01")
            last = first.replace(day=monthrange(first.year, first.month)[1])
        except ValueError:
            raise ValueError("月份格式应为 YYYY-MM") from None
        with self._connect() as conn:
            rows = conn.execute("""SELECT id,title,kind,journal_date,day_count FROM (
                SELECT id,title,kind,journal_date,
                       COUNT(*) OVER (PARTITION BY journal_date) AS day_count,
                       ROW_NUMBER() OVER (PARTITION BY journal_date ORDER BY created_at DESC,rowid DESC) AS position
                FROM journal_entries WHERE journal_date BETWEEN ? AND ?)
                WHERE position<=3 ORDER BY journal_date,position""", (first.isoformat(), last.isoformat())).fetchall()
        days = {}
        for row in rows:
            bucket = days.setdefault(row["journal_date"], {"date": row["journal_date"], "count": row["day_count"], "entries": []})
            bucket["entries"].append({key: row[key] for key in ("id", "title", "kind")})
        return {"month": month, "days": list(days.values())}

    def create_entry(self, body):
        if not isinstance(body, dict):
            raise ValueError("日记格式错误")
        entry_id = _identifier(body.get("id"))
        content = _text(body.get("body"), "日记正文", 100000)
        title = _text(body.get("title"), "标题", 200) or content.split("\n", 1)[0][:60]
        decision_raw = body.get("decision", {})
        if not isinstance(decision_raw, dict):
            raise ValueError("决策内容格式错误")
        decision = {key: _text(decision_raw.get(key), "决策内容", 10000)
                    for key in ("thesis", "evidence", "counterevidence", "plan")}
        confidence = decision_raw.get("confidence")
        if confidence in ("low", "medium", "high"):
            pass
        elif confidence not in (None, ""):
            confidence = _num(confidence)
            if confidence is None or not 0 <= confidence <= 100:
                raise ValueError("信心程度必须在 0 到 100 之间")
        else:
            confidence = None
        decision["confidence"] = confidence
        if not content and not any(decision[k] for k in ("thesis", "evidence", "counterevidence", "plan")):
            raise ValueError("请先写下日记正文或决策判断")
        title = title or decision["thesis"][:60] or "投资记录"
        kind = body.get("kind") or "observation"
        if kind not in _KINDS:
            raise ValueError("无效的日记类型")
        journal_date = _date_text(body["journal_date"], "日记日期") if "journal_date" in body else None
        review_on = _text(body.get("review_on"), "复盘日期", 10)
        if review_on:
            try:
                if date.fromisoformat(review_on).isoformat() != review_on:
                    raise ValueError
            except ValueError:
                raise ValueError("复盘日期格式应为 YYYY-MM-DD") from None
        snapshot_ids = body.get("snapshot_ids", [])
        if not isinstance(snapshot_ids, list) or len(snapshot_ids) > 20:
            raise ValueError("每篇日记最多关联 20 份股票快照")
        snapshot_ids = list(dict.fromkeys(_identifier(value) for value in snapshot_ids))
        canonical = {"title": title, "body": content, "kind": kind, "review_on": review_on,
                     "decision": decision, "snapshot_ids": snapshot_ids}
        legacy_digest = hashlib.sha256(_dump(canonical).encode()).hexdigest()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT request_hash,journal_date FROM journal_entries WHERE id=?", (entry_id,)).fetchone()
            # An omitted day stays the original default on idempotent retries,
            # including requests retried after midnight or an application upgrade.
            journal_date = journal_date or (existing["journal_date"] if existing else self._now().date().isoformat())
            canonical["journal_date"] = journal_date
            digest = hashlib.sha256(_dump(canonical).encode()).hexdigest()
            if existing:
                if existing["journal_date"] != journal_date or existing["request_hash"] not in (digest, legacy_digest):
                    raise JournalConflict("此日记已保存，原始判断不可覆盖；请追加复盘。")
                return {"entry": self._entry(conn, entry_id), "created": False}
            for snapshot_id in snapshot_ids:
                if conn.execute("SELECT 1 FROM journal_snapshots WHERE id=?", (snapshot_id,)).fetchone() is None:
                    raise ValueError("关联行情快照不存在，请重新获取后保存")
            conn.execute("""INSERT INTO journal_entries
                         (id,created_at,title,body,kind,review_on,decision_json,request_hash,journal_date)
                         VALUES(?,?,?,?,?,?,?,?,?)""",
                         (entry_id, self._now().isoformat(timespec="seconds"), title, content, kind,
                          review_on, _dump(decision), digest, journal_date))
            conn.executemany("INSERT INTO journal_entry_snapshots VALUES(?,?,?)",
                             [(entry_id, snapshot_id, i) for i, snapshot_id in enumerate(snapshot_ids)])
            return {"entry": self._entry(conn, entry_id), "created": True}

    def add_review(self, entry_id, body):
        entry_id = _identifier(entry_id)
        review_id = _identifier(body.get("id"))
        content = _text(body.get("body"), "复盘内容", 20000, required=True)
        process = _text(body.get("process"), "决策过程评价", 2000)
        outcome = _text(body.get("outcome"), "实际结果", 2000)
        digest = hashlib.sha256(_dump([entry_id, content, process, outcome]).encode()).hexdigest()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._entry(conn, entry_id)
            existing = conn.execute("SELECT request_hash FROM journal_reviews WHERE id=?", (review_id,)).fetchone()
            if existing and existing[0] != digest:
                raise JournalConflict("此复盘标识已使用，请重新打开日记追加。")
            if not existing:
                conn.execute("INSERT INTO journal_reviews VALUES(?,?,?,?,?,?,?)",
                             (review_id, entry_id, self._now().isoformat(timespec="seconds"), content, process, outcome, digest))
            return {"entry": self._entry(conn, entry_id), "created": not bool(existing)}
