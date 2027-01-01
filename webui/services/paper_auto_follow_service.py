"""模拟盘自动跟单服务(机会报告、投资组合、条件选股 → 模拟盘)。

机会挖掘报告生成后,按配置档位(默认 A 级 score>=78)对达档股票自动以
「次日开盘价」在模拟盘建仓;EOD 引擎里按持有天数(默认 5 个交易日)到期后
挂次日开盘价卖单平仓。等于给评分算法装上持续 walk-forward 前向验证。

组合使用子策略持有期和风控预算。单独条件选股沿用模拟盘等额和持有期规则。
三种来源共用日期 + 股票代码的幂等键，重复扫描不会重复建仓。

依赖注入:PaperTradingService、配置 loader(callable → dict)、事件服务均由
调用方注入,可离线测试(参照 tests/test_paper_auto_follow.py)。
"""
from __future__ import annotations

import json
import logging
import math
import re
import threading
from datetime import datetime
from pathlib import Path

from webui.services.daily_history import last_closed_day

logger = logging.getLogger(__name__)
SCREEN_SOURCES = {"portfolio": "投资组合", "screener": "条件选股"}

DEFAULT_CONFIG = {
    "enabled": False,        # 默认关
    "opportunity_enabled": True,  # 老配置只跟机会榜
    "portfolio_enabled": False,
    "portfolio_id": "",
    "screener_enabled": False,
    "conditions": {},
    "screen_sort": "main_net_wan",
    "screen_limit": 5,       # 两个选股来源合计每日最多新增笔数
    "min_score": 78.0,       # 最低档位:A 级
    "per_stock_amount": 20000.0,  # 单票金额(元)
    "hold_days": 5,          # 持有交易日数
    "price_type": "open",    # 买入方式:次日开盘价
}


def normalize_config(raw: dict | None, *, strict=False) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    raw = raw or {}
    for key in ("enabled", "opportunity_enabled", "portfolio_enabled", "screener_enabled"):
        cfg[key] = str(raw.get(key, cfg[key])).strip().lower() in ("1", "true", "yes", "on")
    cfg["portfolio_id"] = str(raw.get("portfolio_id") or "").strip()
    cfg["conditions"] = raw["conditions"] if isinstance(raw.get("conditions"), dict) else {}
    cfg["screen_sort"] = str(raw.get("screen_sort", cfg["screen_sort"])).strip()
    for key, parse, valid, message in (
        ("screen_limit", int, lambda n: 1 <= n <= 20, "每日选股上限需为 1 至 20 的整数"),
        ("min_score", float, lambda n: 0 <= n <= 100, "机会评分需在 0 至 100 之间"),
        ("per_stock_amount", float, lambda n: n > 0, "单票金额必须为正数"),
        ("hold_days", int, lambda n: n > 0, "持有天数必须为正整数"),
    ):
        try:
            value = parse(str(raw.get(key, cfg[key])))
            if math.isfinite(value) and valid(value):
                cfg[key] = value
                continue
        except (TypeError, ValueError, OverflowError):
            pass
        if strict:
            raise ValueError(message)
        if key == "screen_limit":
            cfg["portfolio_enabled"] = cfg["screener_enabled"] = False
    price_type = str(raw.get("price_type") or cfg["price_type"]).strip().lower()
    if price_type in ("open", "close"):
        cfg["price_type"] = price_type
    elif strict:
        raise ValueError("买入方式只支持次交易日开盘价或收盘价")
    if strict and cfg["enabled"]:
        if cfg["portfolio_enabled"] or cfg["screener_enabled"]:
            from webui.services.paper_follow_screener import validate_screen_config
            validate_screen_config(cfg)
        elif not cfg["opportunity_enabled"]:
            raise ValueError("请至少开启一个跟单来源")
    return cfg


def _report_date_from_filename(filename: str) -> str | None:
    match = re.search(r"_(\d{4})(\d{2})(\d{2})_\d{6}\.md$", str(filename or ""))
    if match:
        return f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
    return None


class PaperAutoFollowService:
    def __init__(self, paper_service, config_loader, state_path, *, events=None, now_fn=None, screen_loader=None):
        self._paper = paper_service
        self._config_loader = config_loader
        self._state_path = Path(state_path)
        self._events = events
        self._now_fn = now_fn or datetime.now
        self._screen_loader = screen_loader
        self._scan_lock = threading.Lock()
        self._lock = threading.Lock()

    # ----------------------------- 配置 / 状态 -----------------------------

    def config(self) -> dict:
        try:
            return normalize_config(self._config_loader() or {})
        except Exception:  # noqa: BLE001 — 配置读取失败按默认(关闭)处理
            return dict(DEFAULT_CONFIG)

    def _load_state(self) -> dict:
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("entries"), dict):
                return data
        except (OSError, ValueError):
            pass
        return {"entries": {}}

    def _save_state(self, state: dict) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self._state_path)

    def entries(self) -> list[dict]:
        state = self._load_state()
        return sorted(state["entries"].values(), key=lambda e: str(e.get("created_at") or ""), reverse=True)

    def _emit(self, type_, title, message="", level="info", payload=None) -> None:
        if self._events is None:
            return
        try:
            self._events.push(type_, title, message, level=level, payload=payload)
        except Exception:  # noqa: BLE001 — 通知绝不阻断交易流程
            pass

    def reset_account(self, initial_cash=None):
        """重置时同步清理跟单台账，不再自动重放重置前的报告。"""
        with self._lock:
            account = self._paper.reset(initial_cash=initial_cash)
            self._save_state({"entries": {}, "reset_at": self._now_fn().strftime("%Y%m%d_%H%M%S")})
            return account

    def status(self) -> dict:
        """直接核对委托状态，撤单、拒单或盘中成交无需等到复盘才可见。"""
        state = self._load_state()
        entries = sorted(state["entries"].values(), key=lambda e: e["created_at"], reverse=True)
        counts = {}
        recent = []
        for entry in entries:
            stage = entry["status"]
            note = entry.get("note", "")
            if stage in ("open", "closing"):
                selling = stage == "closing"
                oid = entry.get("sell_order_id" if selling else "buy_order_id")
                order = self._paper.get_order(oid) if oid else None
                if not order:
                    stage, note = "missing", "未找到对应委托"
                elif order["status"] == "filled":
                    stage = "closed" if selling else "holding"
                    note = ""
                    entry["sell_fill_date" if selling else "buy_fill_date"] = order["filled_at"][:10]
                    if not selling:
                        entry["filled_qty"] = order["filled_qty"]
                elif order["status"] == "pending":
                    stage = "closing" if selling else "pending"
                    price = "收盘" if order["price_type"] == "close" else "开盘"
                    note = (f"等待下一交易日{price}价" if order["created_date"] >= self._paper._trade_date()
                            else f"等待有效{price}行情，系统将自动重试")
                else:
                    stage, note = order["status"], order.get("note") or ""
            counts[stage] = counts.get(stage, 0) + 1
            if len(recent) < 30:
                recent.append({**entry, "status": stage, "note": note})
        return {"config": self.config(), "last_report": state.get("last_report"),
                "last_screens": state.get("last_screens", {}),
                "counts": counts, "entries": recent}

    def _place_buy(self, entries, cfg, date, item, source, label, filename=""):
        """持台账锁调用。三种来源共用原有委托标记，兼容写入中断后的恢复。"""
        code = item["code"]
        key = f"{date}:{code}"
        if key in entries:
            return None
        name = str(item.get("name") or item.get("stock_name") or "")
        execution = item.get("execution") if source == "portfolio" else None
        price_type = execution["policy"]["price_type"] if execution else cfg["price_type"]
        budget = item["amount"] if execution else cfg["per_stock_amount"]
        order = self._paper.place_follow_order(
            key, code, "buy", price_type, amount=budget, name=name, execution=execution,
        )
        if order.get("skipped"):
            return None
        score = item.get("score") if source == "opportunity" else item.get("opp_score")
        entries[key] = {
            "key": key, "report_date": date, "report_file": filename,
            "source": source, "source_label": label, "reason": str(item.get("reason") or ""),
            "code": code, "name": name, "score": score, "rating": item.get("rating") or "",
            "buy_order_id": order.get("id"), "sell_order_id": None,
            "status": "rejected" if order.get("status") == "rejected" else "open",
            "buy_fill_date": None, "filled_qty": None,
            "hold_days": execution["period"] if execution else cfg["hold_days"], "price_type": price_type,
            "amount": budget, "execution": execution,
            "created_at": self._now_fn().strftime("%Y-%m-%d %H:%M:%S"),
            "note": order.get("note") or "",
        }
        if order.get("recovered") or order.get("status") == "rejected":
            return None
        return {"code": code, "order_id": order.get("id"), "score": score, "amount": budget,
                "hold_days": entries[key]["hold_days"], "price_type": price_type}

    def _recover_portfolio(self, entries, date):
        # 委托与执行参数在同一 SQLite 事务中写入；JSON 文件写入中断后也能恢复。
        for row in self._paper.portfolio_orders(date):
            code = row["ts_code"]
            key = f"{row['created_date']}:{code}"
            if key in entries:
                continue
            ex = row["execution"]
            entries[key] = dict(key=key, code=code, name=row["name"], report_date=row["created_date"],
                                source="portfolio", source_label=ex["label"], reason=ex["reason"],
                                execution=ex, buy_order_id=row["id"], sell_order_id=None,
                                amount=row["amount_budget"], price_type=ex["policy"]["price_type"],
                                hold_days=ex["period"], created_at=row["created_at"], status="open")

    # ----------------------------- 报告跟单 -----------------------------

    def follow_report(self, report: dict, *, report_file: str | None = None, only_new=False) -> dict:
        """机会报告解析结果(_parse_opportunity_report 输出)→ 对达档股票建仓。

        返回 {"enabled", "placed", "skipped", "orders": [...]}; 开关关闭时不下单。
        """
        cfg = self.config()
        if not cfg["enabled"] or not cfg["opportunity_enabled"]:
            return {"enabled": False, "placed": 0, "skipped": 0, "orders": []}
        report = report or {}
        filename = report_file or report.get("file") or ""
        report_date = _report_date_from_filename(filename) or self._now_fn().strftime("%Y-%m-%d")
        placed, skipped, orders = 0, 0, []
        items = report.get("items") or []
        qualified = 0
        with self._lock:
            state = self._load_state()
            entries = state["entries"]
            previous = state.get("last_report") or {}
            stamp = re.search(r"_(\d{8}_\d{6})\.md$", filename)
            if ((stamp and stamp.group(1) <= state.get("reset_at", "")) or
                    (only_new and previous.get("file") == filename and previous.get("config") == cfg)):
                return {"enabled": True, "placed": 0, "skipped": 0, "orders": []}
            restriction = self._paper.opportunity_restriction(report_date, Path(filename).name) if stamp else ""
            for item in items:
                if not isinstance(item, dict) or item.get("degraded"):
                    continue
                code = str(item.get("code") or item.get("stock_code") or "").strip()
                try:
                    score = float(item.get("score", item.get("total_score")))
                except (TypeError, ValueError):
                    continue
                if not re.fullmatch(r"\d{6}", code) or not math.isfinite(score) or not cfg["min_score"] <= score <= 100:
                    continue
                qualified += 1
                if restriction:
                    skipped += 1
                    continue
                order = self._place_buy(entries, cfg, report_date, {**item, "code": code, "score": score},
                                        "opportunity", "机会挖掘", filename)
                if order is None:
                    skipped += 1
                else:
                    placed += 1
                    orders.append(order)
            state["last_report"] = {
                "file": filename, "date": report_date, "total": len(items), "qualified": qualified,
                "placed": placed, "skipped": skipped, "config": cfg, "message": restriction,
            }
            self._save_state(state)
        if placed:
            price = "收盘" if cfg["price_type"] == "close" else "开盘"
            self._emit(
                "auto_follow_buy",
                f"自动跟单已挂买单 {placed} 笔",
                f"报告 {report_date} 达档(≥{cfg['min_score']:.0f}分)股票等待下一交易日{price}价撮合",
                payload={"report_date": report_date, "orders": orders},
            )
        return {"enabled": True, "placed": placed, "skipped": skipped, "orders": orders, "message": restriction}

    # ----------------------------- 收盘选股跟单 -----------------------------

    def follow_screens(self) -> dict:
        """只跟当日收盘信号。组合优先，两类选股共用每日限额，机会榜不占额度。"""
        with self._scan_lock:
            cfg = self.config()
            sources = [s for s in SCREEN_SOURCES if cfg[s + "_enabled"]]
            result = {"placed": 0, "sources": {}}
            if not cfg["enabled"] or not sources:
                return result
            now = self._now_fn()
            date = now.date().isoformat()
            if now.weekday() >= 5 or last_closed_day(now) != now.date():
                return {**result, "message": "工作日 15:30 后检查当日收盘信号"}
            state = self._load_state()
            if self._reset_after_close(state, date):
                return {**result, "message": "账户今日已重置，下一交易日恢复选股跟单"}
            if not self._remaining(state, cfg, date):
                # 达到上限后的轮询不重新计算，也不覆盖当日实际命中数和来源。
                return {**result, "message": "今日选股跟单已达上限"}

            for source in sources:
                summary = self._follow_screen(source, cfg, date)
                result["sources"][source] = summary
                result["placed"] += summary["placed"]
            return result

    @staticmethod
    def _reset_after_close(state, date):
        # 盘前、盘中重置不影响尚未产生的当日信号，收盘后重置则不能重放该日信号。
        return state.get("reset_at", "") >= date.replace("-", "") + "_153000"

    @staticmethod
    def _remaining(state, cfg, date):
        used = sum(e.get("report_date") == date and e.get("source") in SCREEN_SOURCES
                   for e in state["entries"].values())
        return max(0, cfg["screen_limit"] - used)

    def _follow_screen(self, source, cfg, date):
        summary = {"date": date, "label": SCREEN_SOURCES[source], "total": 0,
                   "placed": 0, "skipped": 0, "message": ""}
        stocks, scan = [], {}
        # 全市场计算不占用下单/复盘锁，数据不足或组合被删除时仍能处理其他来源。
        if self._remaining(self._load_state(), cfg, date):
            try:
                from webui.services.paper_follow_screener import screen_candidates
                scan = (self._screen_loader or screen_candidates)(source, cfg, date)
                if scan["updated_at"] != date:
                    raise ValueError("选股日期与当日不符，已跳过")
                stocks = scan["stocks"]
                summary.update(label=scan["label"], total=len(stocks), message=scan.get("message", ""))
            except ValueError as exc:
                summary["message"] = str(exc)
            except Exception:
                logger.exception("模拟盘%s选股失败", SCREEN_SOURCES[source])
                summary["message"] = "选股失败，请检查本机收盘数据"
        else:
            summary["message"] = "今日选股跟单已达上限"

        orders = []
        with self._lock:
            state = self._load_state()
            if (cfg != self.config() or self._now_fn().date().isoformat() != date
                    or self._reset_after_close(state, date)):
                return {**summary, "message": "日期、账户或配置已变更，已跳过本次选股"}
            entries = state["entries"]
            size = len(entries)
            if source == "portfolio" and scan.get("frame") and scan.get("updated_at") == date:
                from webui.services.paper_follow_screener import portfolio_buys, update_shadow
                self._recover_portfolio(entries, date)
                try:
                    update_shadow(scan, self._paper, state)
                    stocks, message = portfolio_buys(scan, cfg, self._paper, state, self._remaining(state, cfg, date))
                    if summary["total"]:
                        summary["message"] = message
                    summary["skipped"] += summary["total"] - len(stocks)
                    summary["regime"] = scan["frame"]["regime"]
                    summary["health"] = state.get("shadow", {}).get("health", [])
                except ValueError as exc:
                    summary["message"] = str(exc)
                    stocks = []
            remaining = self._remaining(state, cfg, date)
            allocated = len(entries)
            for item in stocks:
                if len(entries) - allocated >= remaining:  # 中断后恢复的委托也占用今日额度
                    summary["message"] = "今日选股跟单已达上限"
                    break
                if not re.fullmatch(r"[0-9]{6}", str(item.get("code") or "")) or item.get("degraded"):
                    continue
                order = self._place_buy(entries, cfg, date, item, source, summary["label"])
                if order:
                    orders.append(order)
                else:
                    summary["skipped"] += 1
            summary["placed"] = len(orders)
            latest = state.setdefault("last_screens", {})
            if latest.get(source) != summary or len(entries) != size:
                latest[source] = summary
                self._save_state(state)
        if orders:
            self._emit("auto_follow_buy", f"{summary['label']}已挂模拟买单 {len(orders)} 笔",
                       f"{date} 收盘选股，等待下一交易日撮合",
                       payload={"source": source, "report_date": date, "orders": orders})
        return summary

    # ----------------------------- EOD 到期平仓 -----------------------------

    def process_eod(self, date=None, *, ohlcv_loader=None, check_expiry=True) -> dict:
        """EOD 钩子:同步买单成交状态 → 到期持仓挂次日开盘卖单 → 收尾已平仓单。

        即使开关已关闭,也继续管理既有在途仓位(只停新开仓,不弃既有持仓)。"""
        date = str(date) if date else self._now_fn().strftime("%Y-%m-%d")
        exits_placed, closed, synced = 0, 0, 0
        with self._lock:
            state = self._load_state()
            self._recover_portfolio(state["entries"], None)
            for entry in state["entries"].values():
                try:
                    before = entry.get("status")
                    self._sync_entry(entry, date, ohlcv_loader, check_expiry)
                    after = entry.get("status")
                    if before != after:
                        synced += 1
                    if after == "closing" and before in ("open",):
                        exits_placed += 1
                    if after == "closed" and before != "closed":
                        closed += 1
                except Exception:  # noqa: BLE001 — 单票异常不影响其余跟单单
                    logger.exception("同步跟单失败 %s", entry.get("key"))
                    continue
            self._save_state(state)
        return {"date": date, "exits_placed": exits_placed, "closed": closed, "changed": synced}

    def _sync_entry(self, entry: dict, date: str, ohlcv_loader, check_expiry: bool) -> None:
        status = entry.get("status")
        if status in ("closed", "rejected", "cancelled"):
            return
        if status == "open":
            order = self._paper.get_order(entry.get("buy_order_id")) if entry.get("buy_order_id") else None
            if not order:
                entry["status"] = "rejected"
                return
            if order.get("status") in ("rejected", "cancelled"):
                entry["status"] = order["status"]
                entry["note"] = order.get("note") or "买单被拒"
                return
            if order.get("status") != "filled":
                return   # 仍在等开盘撮合
            if not entry.get("buy_fill_date"):
                self._emit("auto_follow_filled", f"模拟买入已成交 {entry.get('name') or entry['code']}",
                           f"{order.get('filled_qty')} 股 · 成交价 {order.get('filled_price')} 元")
            entry["buy_fill_date"] = str(order.get("filled_at") or "")[:10] or None
            entry["note"] = ""
            entry["filled_qty"] = int(order.get("filled_qty") or 0)
            if not check_expiry:
                return
            execution = entry.get("execution")
            if execution:
                exit_price, reason = self._portfolio_exit(entry, order, date, ohlcv_loader)
            else:
                held = self._trading_days_held(entry["code"], entry["buy_fill_date"], date, ohlcv_loader)
                exit_price = "open" if held is not None and held >= int(entry.get("hold_days") or 0) else None
                reason = "到期"
            if exit_price and entry["filled_qty"] >= 100:
                sell = self._paper.place_follow_order(
                    entry["key"], entry["code"], "sell", exit_price,
                    qty=entry["filled_qty"], name=entry.get("name") or "", execution=execution,
                )
                entry.update(exit_reason=reason, exit_price_type=exit_price)
                entry["sell_order_id"] = sell.get("id")
                if sell.get("status") == "rejected":
                    entry["status"] = "rejected"
                    entry["note"] = sell.get("note") or "卖单被拒"
                else:
                    entry["status"] = "closing"
                    self._emit(
                        "auto_follow_exit",
                        f"自动跟单{reason}平仓 {entry.get('name') or entry['code']}",
                        f"已挂次日{'开盘' if exit_price == 'open' else '收盘'}价卖单({entry['filled_qty']}股)",
                        payload={"code": entry["code"], "order_id": sell.get("id")},
                    )
            return
        if status == "closing":
            sell = self._paper.get_order(entry.get("sell_order_id")) if entry.get("sell_order_id") else None
            if not sell:
                entry["status"] = "missing"
                entry["note"] = "未找到对应的卖出委托"
                return
            if sell.get("status") in ("rejected", "cancelled"):
                entry["status"] = sell["status"]
                entry["note"] = sell.get("note") or "卖单被拒"
                return
            if sell.get("status") == "filled":
                entry["status"] = "closed"
                entry["sell_fill_date"] = str(sell.get("filled_at") or "")[:10] or None
                realized = self._realized_for_order(sell.get("id"))
                if realized is not None:
                    entry["realized_pnl"] = realized
                self._emit(
                    "auto_follow_closed",
                    f"自动跟单已平仓 {entry.get('name') or entry['code']}",
                    (f"已实现盈亏 {realized:+,.2f} 元" if realized is not None else "卖单已成交"),
                    level=("info" if (realized or 0) >= 0 else "warn"),
                    payload={"code": entry["code"], "realized_pnl": realized},
                )

    def _portfolio_exit(self, entry, order, as_of, loader):
        """按买入时冻结的计划执行。收盘到期单提前一个交易日挂出，价格退出只看已收盘行情。"""
        from analysis.portfolio_execution import stop_reason
        from webui.services.paper_trading_service import _bar_day, _load_daily, _positive
        start = entry["buy_fill_date"]
        if not start or as_of < start:
            return None, ""
        execution = entry["execution"]
        policy = execution["policy"]
        price = float(order["filled_price"])
        df = (loader or _load_daily)(entry["code"])
        days = {}
        if df is not None:
            for _, bar in df.iterrows():
                day = _bar_day(bar)
                if start <= day <= as_of and bar.get("provisional") != 1 and _positive(bar.get("close")):
                    days[day] = bar
        held = max(self._paper.trading_days(start, as_of), sum(day > start for day in days))
        if as_of in days:
            peak = max(entry.get("peak", 0.), max(float(x["close"]) / price - 1 for x in days.values()))
            entry["peak"] = peak
            reason = stop_reason(float(days[as_of]["close"]) / price - 1, peak, execution["atr"] / price, policy)
            if reason:
                return "open", reason
        kind = policy["price_type"]
        if held >= entry["hold_days"] - int(kind == "close"):
            return kind, "到期"
        return None, ""

    def _trading_days_held(self, code, buy_date, as_of, ohlcv_loader) -> int | None:
        """买入成交日之后(严格)至 as_of(含)之间该股的交易日根数;无日K返回 None。"""
        if not buy_date:
            return None
        loader = ohlcv_loader
        if loader is None:
            from webui.services.paper_trading_service import _load_daily
            loader = _load_daily
        try:
            df = loader(code)
        except Exception:  # noqa: BLE001
            return None
        if df is None or len(df) == 0:
            return None
        held = 0
        for ts in df["timestamps"]:
            day = ts.strftime("%Y-%m-%d") if hasattr(ts, "strftime") else str(ts)[:10]
            if buy_date < day <= as_of:
                held += 1
        return held

    def _realized_for_order(self, order_id) -> float | None:
        if not order_id:
            return None
        try:
            for trade in self._paper.trades(limit=200):
                if trade.get("order_id") == order_id and trade.get("realized_pnl") is not None:
                    return float(trade["realized_pnl"])
        except Exception:  # noqa: BLE001
            return None
        return None
