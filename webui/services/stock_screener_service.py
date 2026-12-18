"""条件选股(Stock Screener)服务 —— 组合既有数据接口做全市场筛选,输出命中列表。

零新抓取原则:全部维度复用项目既有数据面——
- 行情基座: 大盘云图全市场快照(路由注入 ``market_rows_fn`` → webui.core._market_cloud_payload,
  覆盖度择优 东财/Tushare/新浪,~5500只);为空时回退本地 moneyflow_dc 最新日全市场行。
- 资金: 本地 ``moneyflow_dc``(主力净流入/净流入率/连续净流入天数,哨兵 top_n=0 全市场)。
- 盘口异动/量化活跃: 本地 ``quant_radar_stock_daily`` 最新交易日(活跃度/方向/异动笔数)。
- 吸筹: :func:`quant_radar_service.accumulation_payload`(kv 快照+TTL,窗口 20/40/60)。
- 龙虎榜: 本地 ``dragon_tiger_list``(近N日上榜聚合) + ``dragon_tiger_inst`` 量化席位。
- 机会分: 本地 ``opportunity_run/item`` 最新一次挖掘评分。
- 牛股挖掘: 本地 ``moneyflow_dc`` 61 个交易日全市场面板 → :mod:`analysis.bull_stock_factors`
  (底部埋伏 稳健/均衡/进攻 三档:低位未启动 + 主力逆势承接排序;按最近收盘日计算,
  规则与参数的证据见 ``scripts/research_bottom_factors.py``,回测与实盘同一份代码)。
- 技术形态: 路由注入 ``kline_fetcher``(STOCK_KLINE_SERVICE,60s TTL);候选 ≤ TECH_CAP
  才评估(全市场逐股拉日K不可行),超出按当前排序截前 TECH_CAP 只并在 notes 说明。

条件全部可选,激活的维度之间 AND;缺数据的股票在激活维度上按「不命中」处理,
维度级缺数据(整表空)记入 notes。所有条件评估为纯函数,数据源可注入离线单测。
"""
from __future__ import annotations

import datetime as _dt
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FuturesTimeout
from typing import Any, Callable, Dict, Iterable, List, Optional

from analysis.screener_patterns import PATTERN_NAMES, close_mean, pattern_features

TECH_CAP = 300          # 技术/量化模型条件最多评估的候选数(逐股日K成本约束)
ENRICH_CAP = 60         # 未启用日K维度时,仅回填前N只的形态/量能列(纯展示用)
FLOW_STREAK_WINDOW = 10  # 连续净流入天数的回看窗口(交易日)

# 日K维度提速:并发数、单次K线根数、默认时间预算(秒)。
# 预算内未评估完的候选按「未命中」处理并在 notes 说明,保证请求不会被
# WebView 的网络层掐断(macOS WKWebView 单个请求约 60s 就报 "Load failed")。
KLINE_WORKERS = 16
KLINE_BARS = 120        # MA60 + 60日回撤 + 60日涨幅,120 根足够,少传省带宽
SCREEN_BUDGET_SECONDS = 45.0

# 进程内特征缓存:code → (写入时间戳, features)。磁盘层在 screener_cache_repo,
# 这里只挡同一进程内的重复反序列化(一次选股 300 条 JSON 解析也要几十毫秒)。
_FEATURE_MEMORY: Dict[str, tuple] = {}
_FEATURE_MEMORY_MAX = 8000
_DISK_CACHE = None
_DISK_CACHE_READY = False
_FEATURE_VERSION = 6


def _disk_cache():
    """惰性拿选股缓存仓储;不可用 / 被 ``LUMO_SCREENER_CACHE=0`` 关闭时返回 None。"""
    global _DISK_CACHE, _DISK_CACHE_READY
    if not _DISK_CACHE_READY:
        if str(os.environ.get("LUMO_SCREENER_CACHE", "")).strip() == "0":
            _DISK_CACHE = None
        else:
            try:
                from data_store import screener_cache_repo

                _DISK_CACHE = screener_cache_repo
            except Exception:  # noqa: BLE001 — 缓存是加速项,缺失不应影响选股
                _DISK_CACHE = None
        _DISK_CACHE_READY = True
    return _DISK_CACHE


def _cache_ttl() -> int:
    """缓存有效期:盘中 2 分钟(当日 bar 仍在变),其余 6 小时。"""
    cache = _disk_cache()
    if cache:
        try:
            return int(cache.ttl_seconds())
        except Exception:  # noqa: BLE001
            pass
    now = _dt.datetime.now()
    if now.weekday() >= 5:
        return 6 * 3600
    minutes = now.hour * 60 + now.minute
    return 120 if 9 * 60 + 10 <= minutes <= 15 * 60 + 10 else 6 * 3600


def cached_features(code: str) -> Optional[Dict[str, Any]]:
    """形态特征:内存 → SQLite 未过期条目 → None(需要重新取日K)。"""
    ttl = _cache_ttl()
    hit = _FEATURE_MEMORY.get(code)
    if hit and hit[1].get("_version") == _FEATURE_VERSION \
            and (ttl <= 0 or time.time() - hit[0] <= ttl):
        return hit[1]
    cache = _disk_cache()
    if not cache:
        return None
    feat = cache.get_feature(code, ttl or None)
    if feat and feat.get("_version") == _FEATURE_VERSION:
        _remember_feature(code, feat)
        return feat
    return None


def _remember_feature(code: str, feat: Dict[str, Any]) -> None:
    if len(_FEATURE_MEMORY) >= _FEATURE_MEMORY_MAX:
        _FEATURE_MEMORY.clear()
    _FEATURE_MEMORY[code] = (time.time(), feat)


def _persist_features(rows: List[tuple], ttl: Optional[int] = None) -> int:
    """主线程批量写回 (code, bars, features),单事务,避免 worker 争写锁。"""
    cache = _disk_cache()
    if not cache or not rows:
        return 0
    try:
        return cache.put_many(rows, ttl=ttl)
    except Exception:  # noqa: BLE001
        return 0


SORT_KEYS = {"main_net_wan", "change_pct", "activity", "accum_score", "opp_score",
             "dragon_net_wan", "turnover", "quant_buy", "rsi",
             # 牛股挖掘因子(资金流面板口径)
             "ambush_score", "pos60", "dip60", "elasticity",
             # 形态列表新增排序键(见 FEATURE_KEYS)
             "ma20_dev", "ret5", "ret20", "ret60", "vol_energy", "vol_ratio",
             "vol_step", "vol_peak_ratio", "amount_ma5_yi", "limit_up_20", "dist_pct"}

# 服务端下发给前端列表的形态字段(缺值为 None → 表格显示 --)
FEATURE_KEYS = ("ma5", "ma10", "ma20", "ma60", "open", "high", "low",
                "ma20_dev", "ret5", "ret20", "ret60",
                "vol_energy", "vol_step", "vol_peak_ratio", "amount_ma5_yi",
                "limit_up_20", "max_gain_60", "drawdown_60",
                "dist_pct", "touch_pct", "line_ref")

# 预设形态标签(与前端标签页一一对应;未知 key 一律忽略)
PRESET_KEYS = ("vol_burst", "break_ma20", "oversold_rebound", "new_high_n",
               "new_low_n", "vol_spike", "yang_through", "ma_bull_align",
               "ma_golden", "vol_dod", "ma_support", "ma_trend",
               "vol_shrink", "pair_bottom", "halve_double", "recent_20cm",
               "ma_trend_combo", "first_above_ma20", *PATTERN_NAMES)

# 预设参数默认值:用于发现候选;成交额缺失常见,默认不启用金额门槛。
PRESET_DEFAULTS = {"vol_mult": 1.5, "ret5_min": 5.0, "amount_min": 0.0,
                   "break_mult": 1.3, "high_n": 20, "low_n": 20, "spike_mult": 1.5,
                   "dod_mult": 1.2, "shrink_ratio": 0.5, "surge_days": 10}

BOARD_PREFIX = {
    "main": ("60", "00"),      # 沪深主板
    "chinext": ("30",),        # 创业板
    "star": ("688", "689"),    # 科创板
    "bse": ("4", "8", "920"),  # 北交所
}
_LIMIT_UP_PCT = {"chinext": 19.8, "star": 19.8, "bse": 29.8, "main": 9.8}


def _num(v: Any, ndigits: Optional[int] = 2) -> Optional[float]:
    try:
        if v in (None, "", "-"):
            return None
        value = float(v)
        if not math.isfinite(value):
            return None
        return value if ndigits is None else round(value, ndigits)
    except (TypeError, ValueError, OverflowError):
        return None


def _conditions_error(cond: Dict[str, Any]) -> Optional[str]:
    if not isinstance(cond, dict):
        return "选股条件必须为对象"
    for dim in ("market", "flow", "radar", "accum", "dragon", "opportunity", "tech", "quant",
                "preset", "bull"):
        if cond.get(dim) is not None and not isinstance(cond[dim], dict):
            return f"{dim} 条件必须为对象"
    for dim, lo, hi, label in (
        ("market", "pct_min", "pct_max", "涨跌幅"),
        ("market", "price_min", "price_max", "现价"),
        ("tech", "rsi_min", "rsi_max", "RSI"),
    ):
        values = cond.get(dim) or {}
        lower, upper = _num(values.get(lo)), _num(values.get(hi))
        for key in (lo, hi):
            if values.get(key) not in (None, "") and _num(values[key]) is None:
                return f"{label}条件必须为有限数值"
        if lower is not None and upper is not None and lower > upper:
            return f"{label}下限不能大于上限"
    preset = cond.get("preset") or {}
    if preset.get("mode", "all") not in ("all", "any"):
        return "形态标签组合方式必须为全部满足或满足任一"
    bull = cond.get("bull") or {}
    if bull.get("mode", "any") not in ("all", "any"):
        return "牛股挖掘组合方式必须为全部满足或满足任一"
    if bull.get("strategies") is not None and not isinstance(bull["strategies"], list):
        return "牛股挖掘策略必须为列表"
    for key in PRESET_DEFAULTS:
        raw = preset.get(key)
        if raw in (None, ""):
            continue
        value = _num(raw, None)
        if value is None:
            return "形态参数必须为有限数值"
        if key in ("high_n", "low_n") and (not float(raw).is_integer() or not 5 <= value <= KLINE_BARS):
            return f"新高/新低天数必须为 5 至 {KLINE_BARS} 的整数"
        if key == "surge_days" and (not float(raw).is_integer() or not 1 <= value < KLINE_BARS):
            return f"近期20cm天数必须为 1 至 {KLINE_BARS - 1} 的整数"
        if key in ("vol_mult", "break_mult", "spike_mult", "dod_mult", "amount_min") and value < 0:
            return "量能倍数和成交额不能为负数"
        if key == "shrink_ratio" and not 0 <= value <= 1:
            return "峰值缩量比例必须在 0 至 1 之间"
    return None


def _code6(value: Any) -> str:
    """'600000.SH'/'sh600000'/'600000' → 6位代码;非法 → ''。"""
    s = str(value or "").strip()
    if "." in s:
        s = s.split(".")[0]
    s = s.lstrip("shzbj").lstrip("SHZBJ") if not s[:1].isdigit() else s
    return s if len(s) == 6 and s.isdigit() else ""


def _board_of(code: str) -> str:
    for board, prefixes in BOARD_PREFIX.items():
        if any(code.startswith(p) for p in prefixes):
            return board
    return "main"


def _active(cond: Any) -> bool:
    """维度条件是否激活:dict 且至少一个非空/非False值。"""
    if not isinstance(cond, dict):
        return False
    return any(v not in (None, "", False, []) for v in cond.values())


# ----------------------------- 默认数据源(全部可注入) -----------------------------

def _default_flow_window(days: int) -> List[Dict[str, Any]]:
    """moneyflow_dc 近N交易日全市场行(升序)。失败 → []。"""
    try:
        from data_store import moneyflow_repo

        end = moneyflow_repo.latest_date(top_n=0)
        if not end:
            return []
        df = moneyflow_repo.get_market_window(str(end), days, snapshot_top_n=0)
        if df is None or df.empty:
            return []
        return df.to_dict("records")
    except Exception:
        return []


def _default_radar_rows() -> List[Dict[str, Any]]:
    """quant_radar_stock_daily 最新交易日全量行。失败 → []。"""
    try:
        from data_store import quant_radar_repo

        dates = quant_radar_repo.list_dates(limit=1)
        return quant_radar_repo.get_day(dates[0], limit=0) if dates else []
    except Exception:
        return []


def _default_accum(window: int) -> Dict[str, Any]:
    try:
        from webui.services import quant_radar_service

        return quant_radar_service.accumulation_payload(window=window) or {}
    except Exception:
        return {}


def _default_dragon(days: int) -> List[Dict[str, Any]]:
    """dragon_tiger_list 近N日按股聚合(净买额/上榜次数)。失败 → []。"""
    try:
        from data_store import dragon_tiger_list_repo as repo

        end = repo.latest_date()
        if not end:
            return []
        df = repo.get_aggregated(str(end), days, top_n=2000)
        if df is None or df.empty:
            return []
        return df.to_dict("records")
    except Exception:
        return []


def _default_quant_seats(days: int) -> Dict[str, bool]:
    """近N日出现过量化席位的股票集合。失败 → {}。"""
    try:
        from data_store import dragon_tiger_repo

        end = _dt.date.today()
        start = end - _dt.timedelta(days=max(days, 1) * 2 + 3)
        df = dragon_tiger_repo.get_quant_by_date(start.isoformat(), end.isoformat())
        if df is None or df.empty:
            return {}
        out: Dict[str, bool] = {}
        for ts_code in df.get("ts_code", []):
            code = _code6(ts_code)
            if code:
                out[code] = True
        return out
    except Exception:
        return {}


def _default_opportunity() -> Dict[str, Any]:
    """最新一次机会挖掘 run 的 {code: {score, tier}} + run 日期。失败 → {}。"""
    try:
        from data_store import opportunity_repo

        run = opportunity_repo.latest_run()
        if not run:
            return {}
        items = opportunity_repo.items_for_run(run.get("id"))
        by_code: Dict[str, Dict[str, Any]] = {}
        for it in items or []:
            code = _code6(it.get("stock_code") or it.get("code"))
            if not code:
                continue
            by_code[code] = {"score": _num(it.get("total_score") if it.get("total_score") is not None
                                           else it.get("score")),
                             "tier": str(it.get("rating") or it.get("tier") or "")}
        return {"date": str(run.get("run_date") or run.get("run_at") or ""), "by_code": by_code}
    except Exception:
        return {}


# 牛股挖掘:逐日切片缓存 + 最近一次评估结果。行数相同也可能修订内容；
# 连接身份、本连接写次数或其它连接提交版本变化时重建，避免 TTL 内继续返回旧信号。
_BULL_LOCK = threading.Lock()
_BULL_SLICES: Dict[str, tuple] = {}
_BULL_RESULT: Dict[str, Any] = {}
_BULL_TTL_SECONDS = 300.0


def _default_bull() -> Dict[str, Any]:
    """最近收盘日的牛股挖掘全市场评估(见 bull_stock_factors.evaluate)。失败 → 带 reason 的空结果。"""
    from analysis import bull_stock_factors as bf

    with _BULL_LOCK:
        now = time.monotonic()
        try:
            from data_store import moneyflow_repo

            conn = moneyflow_repo.get_conn()
            source = tuple(tuple(row) for row in conn.execute("PRAGMA database_list"))
            revision = (conn, source, conn.total_changes, conn.execute("PRAGMA data_version").fetchone()[0])
            same_source = _BULL_RESULT.get("revision") == revision
            if same_source and now - _BULL_RESULT.get("ts", 0.0) <= _BULL_TTL_SECONDS:
                return _BULL_RESULT["payload"]
            if not same_source:
                _BULL_SLICES.clear()
            # 所有日期与切片来自同一读取快照；不提交或覆盖调用方可能已有的事务。
            conn.execute("SAVEPOINT bull_read_snapshot")
            try:
                dates = moneyflow_repo.recent_dates(bf.LOOKBACK, snapshot_top_n=0)
                for date in dates:
                    if date not in _BULL_SLICES:
                        rows = moneyflow_repo.get_day_lean(date, snapshot_top_n=0)
                        _BULL_SLICES[date] = (len(rows), bf.build_day_slice(rows))
                for stale in [d for d in _BULL_SLICES if d not in dates]:
                    del _BULL_SLICES[stale]
                payload = bf.evaluate(bf.assemble_panel([(d, _BULL_SLICES[d][1]) for d in dates]))
            finally:
                conn.execute("RELEASE SAVEPOINT bull_read_snapshot")
        except Exception as exc:  # noqa: BLE001 — 牛股维度失败不应拖垮整次选股
            return {"date": "", "days": 0, "stocks": {}, "reason": f"牛股挖掘数据读取失败: {exc}"}
        _BULL_RESULT.update(ts=now, payload=payload, revision=revision)
        return payload


def _pct100(value: Any) -> Optional[float]:
    """0~1 的分位/位置 → 0~100(一位小数);缺值 → None。"""
    return round(float(value) * 100.0, 1) if isinstance(value, (int, float)) else None


def warm_bull_async() -> None:
    """后台预热牛股挖掘面板(冷启动要读 61 日全市场行),让第一次点选不必等。"""
    threading.Thread(target=_default_bull, name="screener-bull-warm", daemon=True).start()


# ----------------------------- 纯函数:维度地图构建 -----------------------------

def build_flow_map(rows: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """moneyflow 窗口行(升序) → {code: {main_net_wan, net_rate, streak, streak_out, date}}。

    streak/streak_out = 以最新日为端点的连续净流入/净流出天数;amount_unit 万元。
    """
    # 用整个市场窗口的日期作交易日序列。重复行只取最终快照，缺日中断连续性。
    by_code: Dict[str, Dict[str, Dict[str, Any]]] = {}
    dates = set()
    for r in rows or []:
        code = _code6(r.get("ts_code") or r.get("code"))
        date = str(r.get("trade_date") or "").strip().replace("-", "")
        if code and date:
            dates.add(date)
            by_code.setdefault(code, {})[date] = r
    days = sorted(dates, reverse=True)
    out: Dict[str, Dict[str, Any]] = {}
    for code, items in by_code.items():
        last = items.get(days[0])
        if last is None:
            continue
        streak = streak_out = 0
        for date in days:
            r = items.get(date)
            if r is None:
                break
            net = _num(r.get("net_amount"))
            if net is not None and net > 0 and streak_out == 0:
                streak += 1
            elif net is not None and net < 0 and streak == 0:
                streak_out += 1
            else:
                break
        out[code] = {
            "main_net_wan": _num(last.get("net_amount")),
            "net_rate": _num(last.get("net_amount_rate")),
            "streak": streak,
            "streak_out": streak_out,
            "date": str(last.get("trade_date") or ""),
            "name": str(last.get("name") or ""),
            "close": _num(last.get("close")),
            "change_pct": _num(last.get("pct_change")),
        }
    return out


def build_radar_map(rows: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows or []:
        code = _code6(r.get("code"))
        if not code:
            continue
        out[code] = {
            "activity": _num(r.get("activity"), 0),
            "level": str(r.get("level") or ""),
            "direction": str(r.get("direction") or ""),
            "changes_total": int(r.get("changes_total") or 0),
            "industry": str(r.get("industry") or ""),
            "date": str(r.get("trade_date") or ""),
        }
    return out


def build_accum_map(payload: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for s in (payload or {}).get("stocks") or []:
        code = _code6(s.get("code"))
        if not code:
            continue
        out[code] = {
            "score": _num(s.get("score"), 1),
            "qualified": bool(s.get("qualified", True)),
            "accum_days": int(s.get("accum_days") or 0),
            "total_net_wan": _num(s.get("total_net_wan")),
        }
    return out


def build_dragon_map(rows: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows or []:
        code = _code6(r.get("ts_code") or r.get("code"))
        if not code:
            continue
        net = _num(r.get("net_amount"))
        out[code] = {
            # dragon_tiger_list net_amount 单位为元(实证 App 库) → 万元
            "net_wan": round(net / 1e4, 2) if net is not None else None,
            "days": int(r.get("list_count") or r.get("days") or 0) or 1,
        }
    return out


# ----------------------------- 纯函数:技术条件 -----------------------------

def _pair_digits(price: Optional[float]) -> bool:
    """最低价小数两位为「对子」(3.33/12.22) —— 游资对子底近似口径。"""
    if price is None or price <= 0:
        return False
    cents = int(round(price * 100)) % 100
    return cents >= 10 and cents % 11 == 0


def _limit_threshold(code: str) -> float:
    """按板块取涨停幅度阈值(主板9.8/创业科创19.8/北交所29.8)。"""
    return _LIMIT_UP_PCT.get(_board_of(code), 9.8) if code else 9.8


def _oscillators_pandas(closes, highs, lows):
    """原 pandas 实现，仅在窗口出现零振幅等罕见路径时兜底。"""
    rsi_val = macd_golden = kdj_golden = None
    try:
        import pandas as pd

        from analysis.technical_analysis import TechnicalAnalysis as TA

        close_s = pd.Series(closes, dtype=float)
        rsi_s = TA.calculate_rsi(close_s)
        if len(rsi_s) and pd.notna(rsi_s.iloc[-1]):
            rsi_val = round(float(rsi_s.iloc[-1]), 1)

        def _golden(diff_s) -> Optional[bool]:
            d = diff_s.dropna()
            if len(d) < 4:
                return None
            return bool(d.iloc[-1] > 0 and (d.iloc[-4:-1] <= 0).any())

        macd_line, signal_line, _hist = TA.calculate_macd(close_s)
        macd_golden = _golden(macd_line - signal_line)
        high_s = pd.Series(highs, dtype=float)
        low_s = pd.Series(lows, dtype=float)
        k, d, _j = TA.calculate_kdj(high_s, low_s, close_s)
        kdj_golden = _golden(k - d)
    except Exception:
        pass
    return rsi_val, macd_golden, kdj_golden


def _oscillators(closes, highs, lows):
    """RSI(14)/MACD/KDJ 末值判定，口径与 TechnicalAnalysis 一致。

    逐股构造 pandas Series 约需 8.6ms/只，回测中会占主要耗时；这里用等价递推
    实现，仅当 KDJ 窗口出现零振幅(RSV 为 NaN)等罕见路径时回退到 pandas 版本。
    """
    try:
        n = len(closes)
        if n < 2 or len(highs) != n or len(lows) != n:
            return None, None, None
        closes = [float(x) for x in closes]
        highs = [float(x) for x in highs]
        lows = [float(x) for x in lows]
        if not all(math.isfinite(x) for x in closes + highs + lows):
            return _oscillators_pandas(closes, highs, lows)

        # RSI(14)：涨跌幅的 14 日简单均值（与 TA.calculate_rsi 相同）
        rsi_val = None
        if n >= 15:
            gain = loss = 0.0
            for i in range(n - 14, n):
                delta = closes[i] - closes[i - 1]
                if delta > 0:
                    gain += delta
                else:
                    loss -= delta
            gain /= 14.0
            loss /= 14.0
            if gain == 0 and loss == 0:
                rsi_val = 50.0
            elif loss == 0:
                rsi_val = 100.0
            else:
                rsi_val = 100.0 - 100.0 / (1.0 + gain / loss)
            rsi_val = round(rsi_val, 1)

        def _ema_adjust(values, span):
            alpha = 2.0 / (span + 1.0)
            keep = 1.0 - alpha
            num = den = 0.0
            out = []
            for value in values:
                num = num * keep + value
                den = den * keep + 1.0
                out.append(num / den)
            return out

        def _golden(diff) -> Optional[bool]:
            if len(diff) < 4:
                return None
            return bool(diff[-1] > 0 and any(x <= 0 for x in diff[-4:-1]))

        fast = _ema_adjust(closes, 12)
        slow = _ema_adjust(closes, 26)
        macd_line = [a - b for a, b in zip(fast, slow)]
        signal_line = _ema_adjust(macd_line, 9)
        macd_golden = _golden([a - b for a, b in zip(macd_line, signal_line)])

        # KDJ(9,3,3)：9 日滚动极值 → RSV，K/D 为 alpha=1/3 的递推平滑
        k = d = None
        started = False
        kd_diff = []
        for i in range(n):
            if i < 8:
                continue
            lo = min(lows[i - 8:i + 1])
            hi = max(highs[i - 8:i + 1])
            if hi == lo:
                return _oscillators_pandas(closes, highs, lows)
            rsv = (closes[i] - lo) / (hi - lo) * 100.0
            rsv = min(100.0, max(0.0, rsv))
            if not started:
                k = d = rsv
                started = True
            else:
                # 与 pandas ewm(alpha=1/3, adjust=False) 相同的增量写法，保留末位浮点行为。
                k = k + (rsv - k) / 3.0
                d = d + (k - d) / 3.0
            kd_diff.append(k - d)
        kdj_golden = _golden(kd_diff)
        return rsi_val, macd_golden, kdj_golden
    except Exception:
        return _oscillators_pandas(closes, highs, lows)


def tech_features(bars: List[Dict[str, Any]], code: str = "", *,
                  oscillators: bool = True, patterns: bool = True) -> Optional[Dict[str, Any]]:
    """日K(≥21根升序) → 均线/区间涨幅/量能/形态 + RSI/MACD金叉/KDJ金叉。

    指标计算复用 :mod:`analysis.technical_analysis`;金叉口径=最近3根内上穿。
    不足 21 根 → None;指标子集失败单独置 None(条件按不命中)。

    ``code`` 可选:给出时按板块决定20日涨停次数的阈值,否则按主板 9.8%。
    """
    rows = sorted(bars or [], key=lambda b: str(b.get("date")))
    dates = [str(b.get("date") or "").strip()[:10] for b in rows]
    if len(rows) < 21 or not all(dates) or len(set(dates)) != len(rows):
        return None
    # 只用最后一处坏价之后的连续窗口，不能跳过缺价拼出跨日涨幅。
    for i in range(len(rows) - 1, -1, -1):
        if _num(rows[i].get("close")) is None or float(rows[i]["close"]) <= 0:
            rows = rows[i + 1:]
            break
    if len(rows) < 21:
        return None
    closes = [float(b["close"]) for b in rows]
    def legacy_value(value, fallback):
        # 旧指标保留缺字段回退；新增形态使用原始bars严格校验，不能据回填值命中。
        try:
            number = float(value)
            return number if math.isfinite(number) and number > 0 else fallback
        except (TypeError, ValueError, OverflowError):
            return fallback

    opens = [legacy_value(b.get("open"), float(b["close"])) for b in rows]
    highs = [legacy_value(b.get("high"), float(b["close"])) for b in rows]
    lows = [legacy_value(b.get("low"), float(b["close"])) for b in rows]
    vols = [legacy_value(b.get("volume"), 0.0) for b in rows]
    amounts = [_num(b.get("amount")) for b in rows]

    def ma(n: int, end: Optional[int] = None) -> Optional[float]:
        end = len(closes) if end is None else end
        if n <= 0 or end - n < 0:
            return None
        return close_mean(closes[end - n:end])

    def ma_up(n: int) -> Optional[bool]:
        # 两个相邻窗口仅进出各一个收盘价，避免等值时浮点累加误判向上。
        return closes[-1] > closes[-n - 1] if len(closes) > n else None

    def ret(n: int) -> Optional[float]:
        if len(closes) > n and closes[-n - 1] > 0:
            return round((closes[-1] / closes[-n - 1] - 1) * 100, 10)
        return None

    last, prev_close = closes[-1], closes[-2]
    ma5, ma10, ma20, ma60 = ma(5), ma(10), ma(20), ma(60)
    vol_ratio = None
    if all(vols[-6:]):
        base = sum(vols[-6:-1]) / 5
        vol_ratio = vols[-1] / base

    # ---- 量能形态 ----
    vol_ma5 = sum(vols[-5:]) / 5 if len(vols) >= 5 else None
    vol_ma60 = sum(vols[-60:]) / 60 if len(vols) >= 60 and all(vols[-60:]) else None
    vol_energy = vol_ma5 / vol_ma60 if vol_ma5 and vol_ma60 else None
    vol_step = vols[-1] / vols[-2] if all(vols[-2:]) else None
    vol_peak_ratio = vols[-1] / max(vols[-20:]) if all(vols[-20:]) else None
    # 新浪日K缺成交额时归零;不能把这些零展示为真实的5日均额。
    amount_ma5_yi = (sum(amounts[-5:]) / 5 / 1e8
                     if all(a is not None and a > 0 for a in amounts[-5:]) else None)

    # ---- 涨跌幅序列派生:涨停次数 / 20cm / 翻倍腰斩 ----
    pcts = [round((closes[i] / closes[i - 1] - 1) * 100, 10) for i in range(1, len(closes))]
    limit_thr = _limit_threshold(code)
    limit_up_20 = sum(1 for p in pcts[-20:] if p >= limit_thr)
    window60 = closes[-60:]
    # 同一段行情必须先涨再跌。并列最高收盘取最后一次，仅用峰前的低点。
    peak = max(window60)
    peak_idx = len(window60) - 1 - window60[::-1].index(peak)
    max_gain_60 = drawdown_60 = None
    if len(window60) == 60:
        floor = min(window60[:peak_idx + 1])
        max_gain_60 = round((peak / floor - 1) * 100, 10)
        drawdown_60 = round((last / peak - 1) * 100, 10)
    surge_20cm = sum(1 for p in pcts[-10:] if p >= 19.0) if pcts else 0

    # ---- 均线形态:突破/首次站上/金叉/回踩支撑 ----
    prev_ma20 = ma(20, len(closes) - 1)
    above_ma20 = ma20 is not None and last >= ma20
    prev_above_ma20 = prev_ma20 is not None and prev_close >= prev_ma20
    first_above = bool(above_ma20 and len(closes) >= 25
                       and all(closes[-back - 1] < ma(20, len(closes) - back)
                               for back in range(1, 6)))
    ma_golden_5_10 = None
    if ma5 is not None and ma10 is not None:
        ma_golden_5_10 = False
        for back in range(1, 4):
            end = len(closes) - back + 1
            a1, b1 = ma(5, end), ma(10, end)          # 当日
            a0, b0 = ma(5, end - 1), ma(10, end - 1)  # 前一日
            if None in (a1, b1, a0, b0):
                continue
            if a1 > b1 and a0 <= b0:
                ma_golden_5_10 = True
                break

    # ---- 参考均线:取离现价最近的一条,供列表「触线%/距线%」使用 ----
    line_ref = ""
    line_val = None
    for name, value in (("MA5", ma5), ("MA10", ma10), ("MA20", ma20)):
        if value and value > 0:
            if line_val is None or abs(last / value - 1) < abs(last / line_val - 1):
                line_ref, line_val = name, value
    dist_pct = round((last / line_val - 1) * 100, 2) if line_val else None
    touch_pct = round((lows[-1] / line_val - 1) * 100, 2) if line_val else None

    # 历史回放仅计算所选指标。普通选股仍缓存完整特征。
    rsi_val, macd_golden, kdj_golden = (_oscillators(closes, highs, lows)
                                       if oscillators else (None, None, None))
    # 标签判定保留计算精度，表格沿用两位小数。缺失的开盘/最低价不借用收盘价命中。
    preset_values = {
        "ma5": ma5, "ma10": ma10, "ma20": ma20, "ma60": ma60,
        "open": legacy_value(rows[-1].get("open"), None), "close": last,
        "low": legacy_value(rows[-1].get("low"), None),
        "pct_chg": ret(1), "ret5": ret(5), "ret20": ret(20),
        "vol_ratio": vol_ratio, "vol_energy": vol_energy, "vol_step": vol_step,
        "vol_peak_ratio": vol_peak_ratio, "amount_ma5_yi": amount_ma5_yi,
        "max_gain_60": max_gain_60, "drawdown_60": drawdown_60,
    }
    return {
        "_version": _FEATURE_VERSION,
        "_preset_values": preset_values,
        **(pattern_features(rows) if patterns else {}),
        "bar_date": str(rows[-1].get("date") or "")[:10],
        "close_history": closes[-KLINE_BARS:],
        # —— 原有技术条件字段 ——
        "above_ma20": above_ma20,
        "ma_bull": (ma5 is not None and ma10 is not None and ma20 is not None
                    and ma5 > ma10 > ma20),
        "new_high_20": last >= max(closes[-20:]),  # 收盘创20日收盘新高
        "vol_ratio": _num(vol_ratio),
        "rsi": rsi_val,
        "macd_golden": macd_golden,
        "kdj_golden": kdj_golden,
        # —— 列表展示字段 ——
        "close": round(last, 2),
        "open": round(opens[-1], 2),
        "high": round(highs[-1], 2),
        "low": round(lows[-1], 2),
        "ma5": round(ma5, 2) if ma5 else None,
        "ma10": round(ma10, 2) if ma10 else None,
        "ma20": round(ma20, 2) if ma20 else None,
        "ma60": round(ma60, 2) if ma60 else None,
        "ma20_dev": round((last / ma20 - 1) * 100, 2) if ma20 else None,
        "ret5": _num(ret(5)), "ret20": _num(ret(20)), "ret60": _num(ret(60)),
        "vol_energy": _num(vol_energy),
        "vol_step": _num(vol_step),
        "vol_peak_ratio": _num(vol_peak_ratio),
        "amount_ma5_yi": _num(amount_ma5_yi),
        "limit_up_20": limit_up_20,
        "max_gain_60": _num(max_gain_60),
        "drawdown_60": _num(drawdown_60),
        "dist_pct": dist_pct,
        "touch_pct": touch_pct,
        "line_ref": line_ref,
        # —— 预设形态判定用字段 ——
        "new_high_60": last >= max(closes[-60:]) if len(closes) >= 60 else None,
        "new_low_20": last <= min(closes[-20:]),
        "new_low_60": last <= min(closes[-60:]) if len(closes) >= 60 else None,
        "prev_above_ma20": prev_above_ma20,
        "first_above_ma20": first_above,
        "ma_golden_5_10": ma_golden_5_10,
        "ma5_up": ma_up(5), "ma10_up": ma_up(10), "ma20_up": ma_up(20),
        "yang": last > opens[-1],
        "surge_20cm_10": surge_20cm,
        "pair_bottom": (_pair_digits(preset_values["low"]) and lows[-1] <= min(lows[-20:]) * 1.03
                        and all(legacy_value(r.get("low"), None) is not None for r in rows[-20:])),
        "pct_chg": round((last / prev_close - 1) * 100, 2) if prev_close > 0 else None,
    }



def _quant_signals(bars: List[Dict[str, Any]]) -> Optional[Dict[str, int]]:
    """30量化模型末根K多空票数(机会挖掘同源 count_quant_signals)。数据不足/失败 → None。"""
    rows = sorted((b for b in bars or [] if _num(b.get("close")) is not None),
                  key=lambda b: str(b.get("date")))
    if len(rows) < 30:
        return None
    try:
        import pandas as pd

        from analysis.stock_analysis_suite import count_quant_signals

        df = pd.DataFrame([{
            "open": float(b.get("open") or b["close"]),
            "high": float(b.get("high") or b["close"]),
            "low": float(b.get("low") or b["close"]),
            "close": float(b["close"]),
            "volume": float(b.get("volume") or 0.0),
        } for b in rows])
        out = count_quant_signals(df) or {}
        return {"buy": int(out.get("buy_signal_count") or 0),
                "sell": int(out.get("sell_signal_count") or 0)}
    except Exception:
        return None


def _tech_pass(feat: Optional[Dict[str, Any]], cond: Dict[str, Any]) -> (bool, List[str]):
    if feat is None:
        return False, []
    hits: List[str] = []
    if cond.get("above_ma20"):
        if not feat["above_ma20"]:
            return False, []
        hits.append("站上MA20")
    if cond.get("ma_bull"):
        if not feat["ma_bull"]:
            return False, []
        hits.append("均线多头")
    if cond.get("new_high_20"):
        if not feat["new_high_20"]:
            return False, []
        hits.append("创20日新高")
    vr_min = _num(cond.get("vol_ratio_min"), None)
    if vr_min is not None:
        ratio = (feat.get("_preset_values") or {}).get("vol_ratio", feat.get("vol_ratio"))
        if ratio is None or ratio < vr_min:
            return False, []
        hits.append(f"量能放大{ratio:.2f}x")
    rsi_min, rsi_max = _num(cond.get("rsi_min")), _num(cond.get("rsi_max"))
    if rsi_min is not None and (feat.get("rsi") is None or feat["rsi"] < rsi_min):
        return False, []
    if rsi_max is not None and (feat.get("rsi") is None or feat["rsi"] > rsi_max):
        return False, []
    if (rsi_min is not None or rsi_max is not None) and feat.get("rsi") is not None:
        hits.append(f"RSI {feat['rsi']}")
    if cond.get("macd_golden"):
        if not feat.get("macd_golden"):
            return False, []
        hits.append("MACD金叉")
    if cond.get("kdj_golden"):
        if not feat.get("kdj_golden"):
            return False, []
        hits.append("KDJ金叉")
    return True, hits


# ----------------------------- 纯函数:预设形态标签 -----------------------------

def _t_vol_burst(f: Dict[str, Any], p: Dict[str, float]):
    """持续放量:5日均量/60日均量达标 + 近5日涨幅;成交额门槛可选。"""
    energy, r5, amt = f.get("vol_energy"), f.get("ret5"), f.get("amount_ma5_yi")
    if energy is None or r5 is None:
        return False, ""
    if energy < p["vol_mult"] or r5 < p["ret5_min"]:
        return False, ""
    if p["amount_min"] > 0 and (amt is None or amt < p["amount_min"]):
        return False, ""
    return True, f"5日量能{energy:.2f}x·5日涨{r5:.2f}%" + (f"·均额{amt:.2f}亿" if amt is not None else "")


def _t_break_ma20(f, p):
    """放量突破MA20:今日站上、昨日还在下方,且日K量倍达标。"""
    if not f.get("above_ma20") or f.get("prev_above_ma20"):
        return False, ""
    vr = f.get("vol_ratio")
    if vr is None or vr < p["break_mult"]:
        return False, ""
    return True, f"放量突破MA20({vr:.2f}x)"


def _t_oversold_rebound(f, p):
    """超跌反弹:20日跌幅超阈值后当日收阳并站上MA5。"""
    r20, pct, ma5 = f.get("ret20"), f.get("pct_chg"), f.get("ma5")
    if r20 is None or pct is None or ma5 is None:
        return False, ""
    if r20 > -15 or pct <= 0 or not f.get("yang") or (f.get("close") or 0) < ma5:
        return False, ""
    return True, f"20日跌{-r20:.2f}%后反弹"


def _t_new_high_n(f, p):
    n = int(p["high_n"])
    closes = f.get("close_history") or []
    if len(closes) < n or closes[-1] < max(closes[-n:]):
        return False, ""
    return True, f"创{int(p['high_n'])}日新高"


def _t_new_low_n(f, p):
    n = int(p["low_n"])
    closes = f.get("close_history") or []
    if len(closes) < n or closes[-1] > min(closes[-n:]):
        return False, ""
    return True, f"创{int(p['low_n'])}日新低"


def _t_vol_spike(f, p):
    """单日放量:当日量 / 前5日均量 ≥ 倍数。"""
    vr = f.get("vol_ratio")
    if vr is None or vr < p["spike_mult"]:
        return False, ""
    return True, f"日K量倍{vr:.2f}x"


def _t_yang_through(f, p):
    """一阳穿N线:开盘在MA5/10/20之下,收盘同时站上三条均线。"""
    open_px = f.get("open")
    mas = [m for m in (f.get("ma5"), f.get("ma10"), f.get("ma20")) if m]
    if open_px is None or len(mas) < 2 or not f.get("yang"):
        return False, ""
    if open_px >= min(mas) or (f.get("close") or 0) <= max(mas):
        return False, ""
    return True, "一阳穿%d线" % len(mas)


def _t_ma_bull_align(f, p):
    """N线多头排列:MA5>MA10>MA20(有MA60时要求MA20>MA60)。"""
    ma5, ma10, ma20, ma60 = f.get("ma5"), f.get("ma10"), f.get("ma20"), f.get("ma60")
    if None in (ma5, ma10, ma20):
        return False, ""
    if not (ma5 > ma10 > ma20 and (ma60 is None or ma20 > ma60)):
        return False, ""
    return True, "多头排列" + ("(含MA60)" if ma60 else "")


def _t_ma_golden(f, p):
    if not f.get("ma_golden_5_10"):
        return False, ""
    return True, "MA5金叉MA10"


def _t_vol_dod(f, p):
    """量能日环比:当日量 / 昨日量 ≥ 倍数。"""
    step = f.get("vol_step")
    if step is None or step < p["dod_mult"]:
        return False, ""
    return True, f"量能日环比{step:.2f}x"


def _t_ma_support(f, p):
    """均线支撑博反弹:最低价回踩MA20(1%内)不破,收盘站上且收阳。"""
    ma20, low, close, pct = f.get("ma20"), f.get("low"), f.get("close"), f.get("pct_chg")
    if None in (ma20, low, close) or not pct or pct <= 0:
        return False, ""
    if not f.get("yang") or not ma20 <= low <= ma20 * 1.01 or close < ma20:
        return False, ""
    return True, "回踩MA20反弹"


def _t_ma_trend(f, p):
    if not f.get("ma20_up"):
        return False, ""
    return True, "MA20向上"


def _t_vol_shrink(f, p):
    """量能峰值缩量:当日量 ≤ 近20日峰值量 × 比例。"""
    ratio = f.get("vol_peak_ratio")
    if ratio is None or ratio > p["shrink_ratio"]:
        return False, ""
    return True, f"峰值缩量至{ratio:.2f}x"


def _t_pair_bottom(f, p):
    if not f.get("pair_bottom"):
        return False, ""
    return True, "对子底"


def _t_halve_double(f, p):
    """翻倍又腰斩:60日内区间翻倍且自高点回撤≥40%。"""
    gain, dd = f.get("max_gain_60"), f.get("drawdown_60")
    if gain is None or dd is None or gain < 100 or dd > -40:
        return False, ""
    return True, f"60日峰前涨{gain:.2f}%·回撤{-dd:.2f}%"


def _t_recent_20cm(f, p):
    days = int(p["surge_days"])
    if days == 10:
        n = f.get("surge_20cm_10")
    else:
        closes = f.get("close_history") or []
        if not 1 <= days < len(closes):
            return False, ""
        n = sum(round((cur / prev - 1) * 100, 10) >= 19.0
                for prev, cur in zip(closes[-days - 1:-1], closes[-days:]))
    if not n:
        return False, ""
    return True, f"近{days}日{n}次20cm"


def _t_ma_trend_combo(f, p):
    if not (f.get("ma5_up") and f.get("ma10_up") and f.get("ma20_up")):
        return False, ""
    return True, "MA5/10/20同向上"


def _t_first_above_ma20(f, p):
    if not f.get("first_above_ma20"):
        return False, ""
    return True, "首次站上MA20"


def _pattern_test(key):
    def test(features, _params):
        evidence = (features.get("pattern_evidence") or {}).get(key)
        return (True, evidence) if features.get(key) is True and evidence else (False, "")
    return test


_PRESET_TESTS = {
    "vol_burst": _t_vol_burst,
    "break_ma20": _t_break_ma20,
    "oversold_rebound": _t_oversold_rebound,
    "new_high_n": _t_new_high_n,
    "new_low_n": _t_new_low_n,
    "vol_spike": _t_vol_spike,
    "yang_through": _t_yang_through,
    "ma_bull_align": _t_ma_bull_align,
    "ma_golden": _t_ma_golden,
    "vol_dod": _t_vol_dod,
    "ma_support": _t_ma_support,
    "ma_trend": _t_ma_trend,
    "vol_shrink": _t_vol_shrink,
    "pair_bottom": _t_pair_bottom,
    "halve_double": _t_halve_double,
    "recent_20cm": _t_recent_20cm,
    "ma_trend_combo": _t_ma_trend_combo,
    "first_above_ma20": _t_first_above_ma20,
    **{key: _pattern_test(key) for key in PATTERN_NAMES},
}


def preset_pass(feat: Optional[Dict[str, Any]], cond: Dict[str, Any]):
    """预设形态标签评估;mode=any 取并集,省略 mode 保留旧 API 的交集语义。"""
    if feat is None:
        return False, []
    labels = [k for k in (cond.get("labels") or []) if k in PRESET_KEYS]
    if not labels:
        return True, []
    if feat.get("_preset_values"):
        feat = {**feat, **feat["_preset_values"]}
    params = dict(PRESET_DEFAULTS)
    for key in PRESET_DEFAULTS:
        # 比较和参数校验用相同精度，避免将 1.501 倍的下限放宽为 1.50。
        value = _num(cond.get(key), None)
        if value is not None:
            params[key] = value
    # 兼容旧客户端用 vol_mult 调整「放量突破」;新页面使用独立的 break_mult。
    if "mode" not in cond and "break_mult" not in cond and _num(cond.get("vol_mult"), None) is not None:
        params["break_mult"] = params["vol_mult"]
    hits: List[str] = []
    any_mode = cond.get("mode") == "any"
    matched = False
    for key in labels:
        ok, hit = _PRESET_TESTS[key](feat, params)
        if not ok and not any_mode:
            return False, []
        matched = matched or ok
        if ok and hit:
            hits.append(hit)
    return matched, hits


# ----------------------------- 主入口 -----------------------------

def screen(conditions: Optional[Dict[str, Any]] = None,
           market_rows_fn: Optional[Callable[[], List[Dict[str, Any]]]] = None,
           flow_window_fn: Optional[Callable[[int], List[Dict[str, Any]]]] = None,
           radar_rows_fn: Optional[Callable[[], List[Dict[str, Any]]]] = None,
           accum_fn: Optional[Callable[[int], Dict[str, Any]]] = None,
           dragon_fn: Optional[Callable[[int], List[Dict[str, Any]]]] = None,
           quant_seats_fn: Optional[Callable[[int], Dict[str, bool]]] = None,
           opportunity_fn: Optional[Callable[[], Dict[str, Any]]] = None,
           kline_fetcher: Optional[Callable[[str, int], List[Dict[str, Any]]]] = None,
           bull_fn: Optional[Callable[[], Dict[str, Any]]] = None,
           ) -> Dict[str, Any]:
    """按条件选股:激活维度 AND 过滤,返回命中列表 + 数据新鲜度 meta。

    日K维度走「内存 → 本地库 → 网络」三级:同一天内重复选股几乎零网络,
    首次冷启动受 ``SCREEN_BUDGET_SECONDS`` 预算保护,超时先返回已评估部分。
    """
    cond = conditions or {}
    error = _conditions_error(cond)
    if error:
        return {"ok": False, "error": error, "stocks": [], "notes": [], "total_matched": 0}
    notes: List[str] = []
    applied: List[str] = []
    funnel: List[Dict[str, Any]] = []
    dates: Dict[str, str] = {}
    timings: Dict[str, Any] = {}
    started = time.monotonic()
    partial = False

    def record_step(dimension: str, before: int, missing: int = 0) -> None:
        funnel.append({"dimension": dimension, "before": before,
                       "after": len(survivors), "missing": missing})

    # ---------- 基座:全市场行情 ----------
    market_rows = (market_rows_fn or (lambda: []))() or []
    timings["market_ms"] = int((time.monotonic() - started) * 1000)
    flow_started = time.monotonic()
    flow_rows = (flow_window_fn or _default_flow_window)(FLOW_STREAK_WINDOW)
    flow_map = build_flow_map(flow_rows)

    def flow_order(code):
        # 零净流入排在净流出之前。仅缺失值排到末尾，相同净额按代码稳定排序。
        net = flow_map.get(code, {}).get("main_net_wan")
        return (-net if net is not None else math.inf, code)

    timings["flow_ms"] = int((time.monotonic() - flow_started) * 1000)
    if flow_map:
        dates["flow"] = next(iter(flow_map.values()))["date"]
    base: Dict[str, Dict[str, Any]] = {}
    for r in market_rows:
        code = _code6(r.get("code") or r.get("ts_code"))
        if not code:
            continue
        base[code] = {
            "code": code,
            "name": str(r.get("name") or ""),
            "price": _num(r.get("price") if r.get("price") is not None else r.get("close")),
            "change_pct": _num(r.get("change_pct") if r.get("change_pct") is not None else r.get("pct_change")),
            "turnover": _num(r.get("turnover_rate") if r.get("turnover_rate") is not None else r.get("turnover")),
            "industry": str(r.get("industry") or ""),
        }
    if not base and flow_map:  # 云图不可用:退化用资金流最新日做基座
        notes.append("行情快照不可用,基座退化为资金流覆盖股票(约5000只)")
        for code, f in flow_map.items():
            base[code] = {"code": code, "name": f.get("name") or "",
                          "price": f.get("close"), "change_pct": f.get("change_pct"),
                          "turnover": None, "industry": ""}
    if not base:
        return {"ok": False, "error": "无可用行情/资金流数据,无法选股",
                "stocks": [], "meta": {"notes": notes}}
    if not flow_map:
        notes.append("本地资金流数据为空,资金维度不可用(可先打开资金榜单页回补)")

    radar_rows = (radar_rows_fn or _default_radar_rows)()
    radar_map = build_radar_map(radar_rows)
    if radar_map:
        dates["radar"] = next(iter(radar_map.values()))["date"]
    elif _active(cond.get("radar")):
        notes.append("量化雷达按日数据为空,盘口异动维度按不命中处理(可先打开量化雷达页)")

    # 牛股挖掘按本地资金流面板对全市场评估,入选不该因为行情快照没覆盖到(当日停牌、快照不全)
    # 而消失:快照外的入选股票用资金流最新日补进基座,标签上的命中数才和点选后的结果对得上
    bull_cond = cond.get("bull") or {}
    bull_keys: List[str] = []
    bull_payload: Dict[str, Any] = {}
    bull_map: Dict[str, Dict[str, Any]] = {}
    bull_outside = 0
    if bull_cond.get("strategies"):
        from analysis.bull_stock_factors import STRATEGIES as _BULL_STRATEGIES

        bull_keys = [k for k in bull_cond["strategies"] if k in _BULL_STRATEGIES]
    if bull_keys:
        bull_payload = (bull_fn or _default_bull)() or {}
        bull_map = bull_payload.get("stocks") or {}
        for code, row in bull_map.items():
            f = flow_map.get(code)
            if code in base or not f or not any(k in bull_keys for k in row.get("tags") or []):
                continue
            base[code] = {"code": code, "name": f.get("name") or "", "price": f.get("close"),
                          "change_pct": f.get("change_pct"), "turnover": None, "industry": ""}
            bull_outside += 1

    # ---------- 逐维过滤 ----------
    survivors: List[str] = list(base)

    mkt = cond.get("market") or {}
    if _active(mkt):
        before = len(survivors)
        applied.append("market")
        boards = [b for b in (mkt.get("boards") or []) if b in BOARD_PREFIX]
        pct_min, pct_max = _num(mkt.get("pct_min")), _num(mkt.get("pct_max"))
        price_min, price_max = _num(mkt.get("price_min")), _num(mkt.get("price_max"))
        turnover_min = _num(mkt.get("turnover_min"))
        missing = sum(1 for code in survivors if
                      ((pct_min is not None or pct_max is not None) and base[code]["change_pct"] is None)
                      or ((price_min is not None or price_max is not None) and base[code]["price"] is None)
                      or (turnover_min is not None and base[code]["turnover"] is None))
        kept = []
        for code in survivors:
            row = base[code]
            pct, price = row["change_pct"], row["price"]
            if boards and _board_of(code) not in boards:
                continue
            if mkt.get("exclude_st") and "ST" in row["name"].upper():
                continue
            if pct_min is not None and (pct is None or pct < pct_min):
                continue
            if pct_max is not None and (pct is None or pct > pct_max):
                continue
            if price_min is not None and (price is None or price < price_min):
                continue
            if price_max is not None and (price is None or price > price_max):
                continue
            if turnover_min is not None and (row["turnover"] is None
                                             or row["turnover"] < turnover_min):
                continue
            if mkt.get("exclude_limit_up") and pct is not None \
                    and pct >= _LIMIT_UP_PCT[_board_of(code)]:
                continue
            kept.append(code)
        survivors = kept
        record_step("market", before, missing)

    # 牛股挖掘:资金流面板口径的底部埋伏策略,全市场已算好,放在逐股日K之前先收窄候选
    if bull_keys:
        before = len(survivors)
        applied.append("bull")
        if bull_payload.get("date"):
            dates["bull"] = str(bull_payload["date"])
        if bull_payload.get("reason"):
            notes.append(str(bull_payload["reason"]))
        elif bull_map:
            notes.append(f"牛股挖掘按 {bull_payload.get('date')} 收盘的本地资金流面板计算;"
                         "已排除ST、上市不足55个交易日、当日无成交及5日均额低于3000万的股票。"
                         "底部埋伏只筛选低位未启动的股票并按主力逆势承接排序,不代表后续上涨")
            repaired = [str(d) for d in bull_payload.get("repaired_days") or []]
            if repaired:
                notes.append(f"本地资金流 {'、'.join(repaired)} 的数据是未更新完的盘中快照,"
                             "已按次日前收盘修正涨跌幅,当日资金未计入")
            if bull_payload.get("incomplete"):
                notes.append(f"最新交易日 {bull_payload.get('date')} 的资金流数据尚未到齐"
                             f"(行数为前一日的 {float(bull_payload.get('coverage') or 0) * 100:.0f}%),"
                             "结果可能不完整,建议稍后重试")
            if bull_outside:
                notes.append(f"{bull_outside} 只入选股票不在行情快照内(当日停牌或快照未覆盖),"
                             f"其现价与涨跌幅为 {dates.get('flow') or bull_payload.get('date')} 收盘口径")
        need_all = bull_cond.get("mode") == "all"
        missing = sum(1 for code in survivors if code not in bull_map)
        kept = []
        for code in survivors:
            tags = (bull_map.get(code) or {}).get("tags") or []
            matched = [k for k in bull_keys if k in tags]
            if len(matched) == len(bull_keys) if need_all else matched:
                kept.append(code)
        survivors = kept
        record_step("bull", before, missing)

    flow_cond = cond.get("flow") or {}
    if _active(flow_cond):
        before = len(survivors)
        applied.append("flow")
        main_min = _num(flow_cond.get("main_net_min"))
        rate_min = _num(flow_cond.get("net_rate_min"))
        streak_min = int(_num(flow_cond.get("streak_days")) or 0)
        missing = sum(1 for code in survivors if not flow_map.get(code)
                      or (main_min is not None and flow_map[code]["main_net_wan"] is None)
                      or (rate_min is not None and flow_map[code]["net_rate"] is None))
        kept = []
        for code in survivors:
            f = flow_map.get(code)
            if not f:
                continue
            if main_min is not None and (f["main_net_wan"] is None
                                         or f["main_net_wan"] < main_min):
                continue
            if rate_min is not None and (f["net_rate"] is None or f["net_rate"] < rate_min):
                continue
            if streak_min and f["streak"] < streak_min:
                continue
            kept.append(code)
        survivors = kept
        record_step("flow", before, missing)

    radar_cond = cond.get("radar") or {}
    if _active(radar_cond):
        before = len(survivors)
        applied.append("radar")
        act_min = _num(radar_cond.get("activity_min"))
        chg_min = int(_num(radar_cond.get("changes_min")) or 0)
        direction = str(radar_cond.get("direction") or "")
        missing = sum(1 for code in survivors if not radar_map.get(code)
                      or (act_min is not None and radar_map[code]["activity"] is None))
        kept = []
        for code in survivors:
            q = radar_map.get(code)
            if not q:
                continue
            if act_min is not None and (q["activity"] is None or q["activity"] < act_min):
                continue
            if chg_min and q["changes_total"] < chg_min:
                continue
            if direction == "排除砸盘":
                if q["direction"] == "砸盘":
                    continue
            elif direction and q["direction"] != direction:
                continue
            kept.append(code)
        survivors = kept
        record_step("radar", before, missing)

    accum_cond = cond.get("accum") or {}
    accum_map: Dict[str, Dict[str, Any]] = {}
    if _active(accum_cond):
        before = len(survivors)
        applied.append("accum")
        window = int(_num(accum_cond.get("window")) or 40)
        payload = (accum_fn or _default_accum)(window)
        accum_map = build_accum_map(payload)
        if payload.get("data_date"):
            dates["accum"] = str(payload.get("data_date"))
        if not accum_map:
            notes.append("吸筹榜数据为空,吸筹维度全部不命中(本地资金流历史不足)")
        score_min = _num(accum_cond.get("score_min"))
        missing = sum(1 for code in survivors if not accum_map.get(code)
                      or (score_min is not None and accum_map[code]["score"] is None))
        kept = []
        for code in survivors:
            a = accum_map.get(code)
            if not a:
                continue
            if accum_cond.get("qualified_only") and not a["qualified"]:
                continue
            if score_min is not None and (a["score"] is None or a["score"] < score_min):
                continue
            kept.append(code)
        survivors = kept
        record_step("accum", before, missing)

    dragon_cond = cond.get("dragon") or {}
    dragon_map: Dict[str, Dict[str, Any]] = {}
    seats_map: Dict[str, bool] = {}
    if _active(dragon_cond):
        before = len(survivors)
        applied.append("dragon")
        days = int(_num(dragon_cond.get("days")) or 5)
        dragon_map = build_dragon_map((dragon_fn or _default_dragon)(days))
        if dragon_cond.get("quant_seat"):
            seats_map = (quant_seats_fn or _default_quant_seats)(days)
        if not dragon_map:
            notes.append("龙虎榜数据为空,龙虎榜维度全部不命中(可先在资金榜单页回补)")
        net_min = _num(dragon_cond.get("net_min_wan"))
        missing = sum(1 for code in survivors if not dragon_map.get(code)
                      or (net_min is not None and dragon_map[code]["net_wan"] is None))
        kept = []
        for code in survivors:
            d = dragon_map.get(code)
            if not d:
                continue
            if net_min is not None and (d["net_wan"] is None or d["net_wan"] < net_min):
                continue
            if dragon_cond.get("quant_seat") and not seats_map.get(code):
                continue
            kept.append(code)
        survivors = kept
        record_step("dragon", before, missing)

    opp_cond = cond.get("opportunity") or {}
    opp: Dict[str, Any] = {}
    if _active(opp_cond):
        before = len(survivors)
        applied.append("opportunity")
        opp = (opportunity_fn or _default_opportunity)() or {}
        by_code = opp.get("by_code") or {}
        if opp.get("date"):
            dates["opportunity"] = opp["date"]
        if not by_code:
            notes.append("本地无机会挖掘结果,机会分维度全部不命中(先在工作台跑一次挖掘)")
        score_min = _num(opp_cond.get("score_min"))
        missing = sum(1 for code in survivors if not by_code.get(code)
                      or (score_min is not None and by_code[code].get("score") is None))
        kept = []
        for code in survivors:
            o = by_code.get(code)
            if not o:
                continue
            if score_min is not None and (o["score"] is None or o["score"] < score_min):
                continue
            kept.append(code)
        survivors = kept
        record_step("opportunity", before, missing)

    # ---------- 技术条件 + 预设形态 + 量化模型信号(共用日K,候选封顶) ----------
    tech_cond = cond.get("tech") or {}
    quant_cond = cond.get("quant") or {}
    preset_cond = cond.get("preset") or {}
    preset_labels = [k for k in (preset_cond.get("labels") or []) if k in PRESET_KEYS]
    tech_active, quant_active = _active(tech_cond), _active(quant_cond)
    preset_active = bool(preset_labels)
    feat_needed = tech_active or preset_active
    tech_map: Dict[str, Dict[str, Any]] = {}
    quant_map: Dict[str, Dict[str, int]] = {}
    kline_started = time.monotonic()
    # refresh_features=true:跳过本地形态缓存,强制重新取日K(盘中想立刻看最新价时用)
    allow_cached = not bool(cond.get("refresh_features"))
    if cond.get("refresh_features"):
        _FEATURE_MEMORY.clear()
    if feat_needed or quant_active:
        before = len(survivors)
        timings["kline_candidates"] = before
        applied.extend([d for d, a in (("tech", tech_active), ("preset", preset_active),
                                       ("quant", quant_active)) if a])
        if kline_fetcher is None:
            notes.append("未接入日K服务,无法验证技术/形态/量化模型条件,按不命中处理")
            survivors = []
            timings["kline_evaluated"] = 0
            record_step("kline", before, before)
        else:
            if len(survivors) > TECH_CAP:
                partial = True
                survivors.sort(key=flow_order)
                notes.append(f"技术/形态/量化模型条件仅评估按主力净流入排序的前 {TECH_CAP} 只候选"
                             f"(原候选 {len(survivors)} 只),请先用其他条件收窄")
                survivors = survivors[:TECH_CAP]

            persist: List[tuple] = []

            def _one(code: str):
                """返回 (code, features, quant_signals, 命中缓存)。命中缓存的股票零网络。"""
                feat = cached_features(code) if (feat_needed and allow_cached) else None
                if feat is not None and not quant_active:
                    return code, feat, None, True
                try:
                    bars = kline_fetcher(code, KLINE_BARS) or []
                except Exception:
                    bars = []
                if not bars:
                    return code, feat, None, feat is not None
                new_feat = tech_features(bars, code) if feat_needed else None
                qs = _quant_signals(bars) if quant_active else None
                if new_feat is not None:
                    _remember_feature(code, new_feat)
                    persist.append((code, bars, new_feat))
                return code, (new_feat or feat), qs, False

            budget = _num(cond.get("budget_seconds"))
            budget = SCREEN_BUDGET_SECONDS if budget is None else max(1.0, float(budget))
            deadline = time.monotonic() + budget
            pool = ThreadPoolExecutor(max_workers=KLINE_WORKERS)
            futures = [pool.submit(_one, code) for code in survivors]
            results: List[tuple] = []
            timed_out = False
            try:
                for future in as_completed(futures, timeout=max(0.1, deadline - time.monotonic())):
                    results.append(future.result())
                    if time.monotonic() >= deadline:
                        partial = True
                        timed_out = True
                        break
            except FuturesTimeout:
                partial = True
                timed_out = True
            finally:
                # 不等未完成的网络请求:它们的结果已用不上,继续跑只会占住 worker。
                pool.shutdown(wait=False, cancel_futures=True)
            cache_hits = sum(1 for r in results if r[3])
            if persist:
                _persist_features(persist)
            if timed_out:
                notes.append(f"已达 {int(budget)} 秒预算,先返回已评估的 {len(results)} 只"
                             f"(其余 {len(survivors) - len(results)} 只本次跳过);"
                             "再次选股会命中断点前的本地缓存,明显更快")

            missing = sum(1 for _, feat, qs, _ in results
                          if (feat_needed and feat is None) or (quant_active and qs is None))
            if missing:
                notes.append(f"{missing} 只候选缺少可用日K或模型数据,按不命中处理")
            if "vol_burst" in preset_labels and (_num(preset_cond.get("amount_min")) or 0) > 0:
                amount_missing = sum(1 for _, feat, _, _ in results
                                     if feat is not None and feat.get("amount_ma5_yi") is None)
                if amount_missing:
                    notes.append(f"{amount_missing} 只候选缺少5日成交额,无法验证均额门槛;"
                                 "可将5日均额留空设为不限")
            now = _dt.datetime.now()
            if now.weekday() < 5 and now.hour < 15 and any(
                    feat and feat.get("bar_date") == now.date().isoformat() for _, feat, _, _ in results):
                notes.append("最新日K尚未收盘,日K量倍按盘中累计量计算,不等同于行情软件的盘中量比")

            kept = []
            for code, feat, qs, _hit in results:
                hits: List[str] = []
                if tech_active:
                    ok, hits = _tech_pass(feat, tech_cond)
                    if not ok:
                        continue
                if preset_active:
                    ok, preset_hits = preset_pass(feat, preset_cond)
                    if not ok:
                        continue
                    hits = hits + [h for h in preset_hits if h not in hits]
                if quant_active:
                    if qs is None:
                        continue
                    buy_min = int(_num(quant_cond.get("buy_min")) or 0)
                    sell_max = _num(quant_cond.get("sell_max"))
                    if buy_min and qs["buy"] < buy_min:
                        continue
                    if sell_max is not None and qs["sell"] > sell_max:
                        continue
                    quant_map[code] = qs
                    hits.append(f"量化买入{qs['buy']}票")
                    if qs["sell"] == 0:
                        hits.append("无卖出信号")
                tech_map[code] = {"hits": hits, **(feat or {})}
                kept.append(code)
            survivors = kept
            record_step("kline", before, missing)
            timings["kline_ms"] = int((time.monotonic() - kline_started) * 1000)
            timings["kline_cache_hits"] = cache_hits
            timings["kline_evaluated"] = len(results)

    # ---------- 列表形态字段回填(未启用日K维度时,仅前 ENRICH_CAP 只供展示) ----------
    if not tech_map and kline_fetcher is not None and survivors:
        pick = sorted(survivors, key=flow_order)
        pick = pick[:ENRICH_CAP]
        enrich_started = time.monotonic()
        persist: List[tuple] = []

        def _enrich(code: str):
            feat = cached_features(code) if allow_cached else None  # 有缓存直接命中,不再打网络
            if feat is not None:
                return code, feat
            try:
                bars = kline_fetcher(code, KLINE_BARS) or []
            except Exception:
                return code, None
            feat = tech_features(bars, code) if bars else None
            if feat:
                _remember_feature(code, feat)
                persist.append((code, bars, feat))
            return code, feat

        pool = ThreadPoolExecutor(max_workers=KLINE_WORKERS)
        try:
            for code, feat in pool.map(_enrich, pick):
                if feat:
                    tech_map[code] = {"hits": [], **feat}
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        if persist:
            _persist_features(persist)
        timings["enrich_ms"] = int((time.monotonic() - enrich_started) * 1000)
        if len(survivors) > ENRICH_CAP:
            notes.append(f"未启用形态条件,仅回填按主力净流入排序前 {ENRICH_CAP} 只的形态/量能列")

    # ---------- 组装结果 ----------
    stocks: List[Dict[str, Any]] = []
    for code in survivors:
        row = base[code]
        f = flow_map.get(code) or {}
        q = radar_map.get(code) or {}
        a = accum_map.get(code) or {}
        d = dragon_map.get(code) or {}
        o = (opp.get("by_code") or {}).get(code) or {}
        b = bull_map.get(code) or {}
        feat = tech_map.get(code) or {}
        hits: List[str] = []
        if bull_keys:
            hits.extend(text for key, text in zip(b.get("tags") or [], b.get("hits") or [])
                        if key in bull_keys)
        if "flow" in applied:
            if f.get("main_net_wan") is not None:
                hits.append(f"主力净流入{f['main_net_wan']:.0f}万")
            if f.get("streak"):
                hits.append(f"连续净流入{f['streak']}日")
        if "radar" in applied and q:
            hits.append((f"量化活跃{q['activity']:.0f}" if q["activity"] is not None else "盘口异动")
                        + (f"·{q['direction']}" if q.get("direction") else ""))
        if "accum" in applied and a:
            hits.append(f"吸筹{a['accum_days']}天" + (f"·评分{a['score']:.0f}" if a.get("score") is not None else ""))
        if "dragon" in applied and d:
            hits.append(f"龙虎榜净买{d['net_wan']:.0f}万" if d.get("net_wan") is not None else "近5日上榜")
            if seats_map.get(code):
                hits.append("量化席位")
        if "opportunity" in applied and o:
            hits.append(f"机会分{o['score']:.0f}" + (f"·{o['tier']}" if o.get("tier") else ""))
        hits.extend((tech_map.get(code) or {}).get("hits") or [])
        stocks.append({
            "code": code,
            "name": row["name"] or f.get("name") or "",
            "industry": row["industry"] or q.get("industry") or "",
            "price": row["price"],
            "change_pct": row["change_pct"],
            "turnover": row["turnover"],
            "main_net_wan": f.get("main_net_wan"),
            "net_rate": f.get("net_rate"),
            "streak": f.get("streak") or 0,
            "activity": q.get("activity"),
            "direction": q.get("direction") or "",
            "changes_total": q.get("changes_total") or 0,
            "accum_score": a.get("score"),
            "accum_days": a.get("accum_days"),
            "accum_total_wan": a.get("total_net_wan"),
            "dragon_net_wan": d.get("net_wan"),
            "quant_seat": bool(seats_map.get(code)),
            "opp_score": o.get("score"),
            "opp_tier": o.get("tier") or "",
            "vol_ratio": (tech_map.get(code) or {}).get("vol_ratio"),
            "rsi": (tech_map.get(code) or {}).get("rsi"),
            "quant_buy": (quant_map.get(code) or {}).get("buy"),
            "quant_sell": (quant_map.get(code) or {}).get("sell"),
            # 形态/量能字段(未启用日K维度时全为 None,前端显示 --)
            **{k: feat.get(k) for k in FEATURE_KEYS},
            # 牛股挖掘因子(仅启用牛股挖掘时有值;资金流面板口径,截至 dates.bull)
            "bull_tags": [k for k in (b.get("tags") or []) if k in bull_keys],
            "ambush_score": _pct100(b.get("ambush_score")),   # 档内逆势承接分位 0~100
            "pos60": _pct100(b.get("pos60")),                 # 60日区间位置 0~100
            "dip60": b.get("dip60"),                          # 下跌日主力净占比 %
            "elasticity": b.get("vol60"),                     # 60日日波动 %
            "dd60": b.get("dd60"),
            "hits": hits,
        })
        if b:  # 没有日K特征的行,用面板口径补齐区间涨幅/量能/涨停次数,避免整列空白
            row_out = stocks[-1]
            for key, source in (("ret5", "ret5"), ("ret20", "ret20"), ("ret60", "ret60"),
                                ("vol_energy", "energy"), ("limit_up_20", "lu20")):
                if row_out.get(key) is None:
                    row_out[key] = b.get(source)

    sort_key = str(cond.get("sort") or "main_net_wan")
    if sort_key not in SORT_KEYS:
        sort_key = "main_net_wan"
    stocks.sort(key=lambda s: -(s.get(sort_key) if isinstance(s.get(sort_key), (int, float)) else -1e18))
    total = len(stocks)
    limit = int(_num(cond.get("limit")) or 0)  # 0/缺省 = 全量返回(前端分页展示)
    if limit > 0:
        stocks = stocks[:limit]

    return {
        "ok": True,
        "updated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "applied": applied,
        "base_count": len(base),
        "total_matched": total,
        "returned": len(stocks),
        "stocks": stocks,
        "dates": dates,
        "notes": notes,
        "funnel": funnel,
        "partial": partial,
        "timings": {**timings, "total_ms": int((time.monotonic() - started) * 1000)},
        "disclaimer": "选股结果为公开数据规则筛选,不构成投资建议;涨跌幅/资金口径以各源最新可得交易日为准。",
    }


def watchlist_alerts(items: List[Dict[str, Any]],
                     kline_fetcher: Optional[Callable[[str, int], List[Dict[str, Any]]]] = None,
                     flow_window_fn: Optional[Callable[[int], List[Dict[str, Any]]]] = None,
                     radar_rows_fn: Optional[Callable[[], List[Dict[str, Any]]]] = None,
                     accum_fn: Optional[Callable[[int], Dict[str, Any]]] = None,
                     quant_seats_fn: Optional[Callable[[int], Dict[str, bool]]] = None,
                     ) -> Dict[str, Any]:
    """自选股智能提醒:逐股跑 :mod:`analysis.watchlist_alerts` 规则(超跌反弹/超买/超卖/
    量化介入/主力出逃/收割预警/放量异动),复用条件选股同一批本地数据面。

    ``items`` = WATCHLIST_SERVICE.list_items()(或任意 [{code,name}]);自选一般 ≤60 只,
    日K 逐股拉取走 STOCK_KLINE_SERVICE 60s TTL,8 线程并行。
    """
    from analysis import watchlist_alerts as _wa

    flow_map = build_flow_map((flow_window_fn or _default_flow_window)(FLOW_STREAK_WINDOW))
    radar_map = build_radar_map((radar_rows_fn or _default_radar_rows)())
    accum_map = build_accum_map((accum_fn or _default_accum)(40))
    seats_map = (quant_seats_fn or _default_quant_seats)(10)
    norm = [{"code": _code6(it.get("code")), "name": str(it.get("name") or "")}
            for it in items or []]
    norm = [it for it in norm if it["code"]]

    def _one(it: Dict[str, str]) -> Dict[str, Any]:
        code = it["code"]
        bars: List[Dict[str, Any]] = []
        if kline_fetcher is not None:
            try:
                bars = kline_fetcher(code, 60) or []
            except Exception:
                bars = []
        alerts = _wa.detect(bars=bars, flow=flow_map.get(code), radar=radar_map.get(code),
                            accum=accum_map.get(code), quant_seat=bool(seats_map.get(code)))
        return {"code": code, "name": it["name"] or (flow_map.get(code) or {}).get("name") or code,
                "alerts": alerts}

    if norm:
        with ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(_one, norm))
    else:
        rows = []
    flow_date = next(iter(flow_map.values()))["date"] if flow_map else ""
    radar_date = next(iter(radar_map.values()))["date"] if radar_map else ""
    return {
        "ok": True,
        "updated_at": _dt.datetime.now().isoformat(timespec="seconds"),
        "items": rows,
        "alert_count": sum(len(r["alerts"]) for r in rows),
        "checked": len(rows),
        "dates": {"flow": flow_date, "radar": radar_date},
        "notes": ([] if flow_map else ["本地资金流数据为空,主力出逃/进场提醒不可用"])
                 + ([] if radar_map else ["量化雷达按日数据为空,量化介入/收割预警提醒不可用"]),
        "disclaimer": "提醒为公开数据启发式信号,「疑似」口径,不构成投资建议。",
    }


def meta() -> Dict[str, Any]:
    """各维度数据新鲜度(日期+覆盖行数),供选股页顶部展示与条件可用性提示。"""
    out: Dict[str, Any] = {"ok": True, "dims": {}, "presets": {"defaults": dict(PRESET_DEFAULTS)}}
    try:
        from analysis import bull_stock_factors as bf

        out["bull"] = {"strategies": bf.catalog(), "lookback": bf.LOOKBACK}
        cached = (_BULL_RESULT.get("payload") or {}) if _BULL_RESULT else {}
        if cached:  # 只回传已算好的结果;冷启动由路由层后台预热,不阻塞本接口
            out["bull"].update(date=cached.get("date") or "", days=cached.get("days") or 0,
                               counts=cached.get("counts") or {}, reason=cached.get("reason") or "")
    except Exception:  # noqa: BLE001
        out["bull"] = {"strategies": []}
    try:
        from data_store import moneyflow_repo

        d = moneyflow_repo.latest_date(top_n=0)
        rows = 0
        if d:
            df = moneyflow_repo.get_ranking(str(d), limit=100000, snapshot_top_n=0)
            rows = 0 if df is None or getattr(df, "empty", True) else int(len(df))
        out["dims"]["flow"] = {"date": str(d or ""), "rows": rows}
    except Exception:
        out["dims"]["flow"] = {"date": "", "rows": 0}
    try:
        from data_store import quant_radar_repo

        dates = quant_radar_repo.list_dates(limit=1)
        out["dims"]["radar"] = {"date": dates[0] if dates else "",
                                "rows": len(quant_radar_repo.get_day(dates[0], limit=0)) if dates else 0}
    except Exception:
        out["dims"]["radar"] = {"date": "", "rows": 0}
    try:
        from data_store import dragon_tiger_list_repo as dtl

        d = dtl.latest_date()
        out["dims"]["dragon"] = {"date": str(d or ""), "rows": int(dtl.count() or 0)}
    except Exception:
        out["dims"]["dragon"] = {"date": "", "rows": 0}
    opp = _default_opportunity()
    out["dims"]["opportunity"] = {"date": str(opp.get("date") or ""),
                                  "rows": len(opp.get("by_code") or {})}
    cache = _disk_cache()
    if cache:
        try:
            out["cache"] = cache.stats()
            out["cache"]["ttl_seconds"] = _cache_ttl()
        except Exception:  # noqa: BLE001
            out["cache"] = {}
    return out
