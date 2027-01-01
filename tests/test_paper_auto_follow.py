# tests/test_paper_auto_follow.py
"""PaperAutoFollowService(模拟盘自动跟单)：开关关闭不下单 / 达档下单(次日开盘价) /
幂等去重(同一报告日期+股票) / 持有到期自动平仓。

参照 tests/test_paper_trading_service.py 的方式：临时 SQLite + migrate +
monkeypatch get_conn，OHLCV 用注入的 fake loader，全程离线。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime

import pandas as pd
import pytest

from data_store.schema import migrate

from webui.services.paper_auto_follow_service import PaperAutoFollowService


@pytest.fixture
def paper_mod(tmp_path, monkeypatch):
    path = tmp_path / "kronos_paper.sqlite"
    c = sqlite3.connect(path, isolation_level=None)
    c.row_factory = sqlite3.Row
    migrate(c)

    getter = lambda: c  # noqa: E731
    import webui.services.paper_trading_service as mod
    monkeypatch.setattr(mod, "get_conn", getter)
    yield mod
    c.close()


def _paper_svc(mod, quotes=None, now=datetime(2026, 6, 4, 16, 0, 0)):
    return mod.PaperTradingService(
        quote_provider=(lambda codes: dict(quotes or {})),
        now_fn=lambda: now,
    )


def _report(items):
    return {
        "file": "opportunity_top10_20260604_180000.md",
        "items": items,
    }


def _item(code, score, name="测试股"):
    return {"code": code, "name": name, "score": score, "rating": "A"}


def _daily_df(days, price=10.0):
    """构造日K：每个交易日 open=high=low=close=price。"""
    return pd.DataFrame({
        "timestamps": [pd.Timestamp(d) for d in days],
        "open": [price] * len(days),
        "high": [price] * len(days),
        "low": [price] * len(days),
        "close": [price] * len(days),
        "volume": [1000] * len(days),
        "amount": [price * 1000] * len(days),
    })


def _auto_svc(tmp_path, paper, config, events=None, now=datetime(2026, 6, 4, 18, 0, 0)):
    return PaperAutoFollowService(
        paper,
        lambda: dict(config),
        tmp_path / "auto_follow.json",
        events=events,
        now_fn=lambda: now,
    )


# ----------------------------- 1. 开关关闭不下单 -----------------------------

def test_disabled_places_no_orders(paper_mod, tmp_path):
    paper = _paper_svc(paper_mod)
    svc = _auto_svc(tmp_path, paper, {"enabled": False, "min_score": 78})

    result = svc.follow_report(_report([_item("600027", 90.0)]))

    assert result["enabled"] is False
    assert result["placed"] == 0
    assert paper.orders() == []


# ----------------------------- 2. 达档下单(次日开盘价) -----------------------------

def test_enabled_places_open_orders_for_qualified_stocks(paper_mod, tmp_path):
    paper = _paper_svc(paper_mod)
    cfg = {"enabled": True, "min_score": 78, "per_stock_amount": 20000, "hold_days": 5}
    svc = _auto_svc(tmp_path, paper, cfg)

    result = svc.follow_report(_report([
        _item("600027", 82.0, "达档A"),
        _item("000001", 70.0, "不达档B"),
    ]))

    assert result["enabled"] is True
    assert result["placed"] == 1
    pending = paper.orders(status="pending")
    assert len(pending) == 1
    order = pending[0]
    assert order["ts_code"] == "600027"
    assert order["side"] == "buy"
    assert order["price_type"] == "open"          # 次日开盘价买入
    assert order["amount_budget"] == pytest.approx(20000)
    # 台账只记录达档股票
    entries = svc.entries()
    assert len(entries) == 1
    assert entries[0]["code"] == "600027" and entries[0]["status"] == "open"


# ----------------------------- 3. 幂等去重 -----------------------------

def test_same_report_same_stock_is_idempotent(paper_mod, tmp_path):
    paper = _paper_svc(paper_mod)
    cfg = {"enabled": True, "min_score": 78, "per_stock_amount": 20000, "hold_days": 5}
    svc = _auto_svc(tmp_path, paper, cfg)
    report = _report([_item("600027", 82.0)])

    first = svc.follow_report(report)
    second = svc.follow_report(report)

    assert first["placed"] == 1
    assert second["placed"] == 0
    assert second["skipped"] == 1
    assert len(paper.orders(status="pending")) == 1   # 不重复下单


# ----------------------------- 4. 持有到期平仓 -----------------------------

def test_follow_recovers_order_after_interrupted_state_write(paper_mod, tmp_path, monkeypatch):
    paper = _paper_svc(paper_mod)
    follow = _auto_svc(tmp_path, paper, {"enabled": True})
    report = _report([_item("600027", 85)])
    with monkeypatch.context() as patch:
        def interrupted(_state):
            raise OSError("模拟写入中断")
        patch.setattr(follow, "_save_state", interrupted)
        with pytest.raises(OSError):
            follow.follow_report(report)
    assert follow.follow_report(report)["skipped"] == 1
    assert follow.status()["counts"] == {"pending": 1}
    assert len(paper.orders()) == 1


def test_follow_status_distinguishes_buys_rejections_and_cancellations(paper_mod, tmp_path):
    svc = _paper_svc(paper_mod)
    follow = _auto_svc(tmp_path, svc, {"enabled": True, "per_stock_amount": 2000})
    report = _report([_item("600027", 88), _item("000001", 79), _item("600019", 81),
                      _item("600010", float("nan")), {**_item("000002", 89), "degraded": True}])
    assert follow.follow_report(report)["placed"] == 3
    assert follow.status()["counts"] == {"pending": 3}
    svc.cancel_order(svc.orders("pending")[0]["id"])
    assert follow.status()["counts"] == {"pending": 2, "cancelled": 1}
    svc.settle("2026-06-05", ohlcv_loader=lambda code: _daily_df(["2026-06-05"], 30 if code == "000001" else 10))
    follow.process_eod("2026-06-05", check_expiry=False)
    status = follow.status()
    assert status["counts"] == {"holding": 1, "cancelled": 1, "rejected": 1}
    assert any("不足一手" in e["note"] for e in status["entries"])
    follow.reset_account(50000)
    assert follow.status()["entries"] == []
    assert follow.follow_report(report)["placed"] == 0
    assert svc.orders() == []


def test_expiry_places_sell_and_closes_position(paper_mod, tmp_path):
    # 可推进的时钟：模拟跨多个交易日运行(生产中 now_fn=datetime.now)
    clock = {"now": datetime(2026, 6, 4, 18, 0, 0)}
    paper = paper_mod.PaperTradingService(
        quote_provider=lambda codes: {},
        now_fn=lambda: clock["now"],
    )
    cfg = {"enabled": True, "min_score": 78, "per_stock_amount": 20000, "hold_days": 2}
    svc = PaperAutoFollowService(
        paper, lambda: dict(cfg), tmp_path / "auto_follow.json",
        now_fn=lambda: clock["now"],
    )

    days = ["2026-06-04", "2026-06-05", "2026-06-08", "2026-06-09", "2026-06-10"]
    loader = lambda code: _daily_df(days, price=10.0)  # noqa: E731

    # D0(06-04) 报告生成 → 挂次日开盘买单
    assert svc.follow_report(_report([_item("600027", 82.0)]))["placed"] == 1

    # D1(06-05) EOD：买单按开盘价成交
    clock["now"] = datetime(2026, 6, 5, 15, 35, 0)
    paper.run_eod("2026-06-05", ohlcv_loader=loader, write_review=False)
    summary = svc.process_eod("2026-06-05", ohlcv_loader=loader)
    entry = svc.entries()[0]
    assert entry["status"] == "open"
    assert entry["buy_fill_date"] == "2026-06-05"
    assert entry["filled_qty"] == 2000              # 20000 // (10*100) * 100
    assert summary["exits_placed"] == 0

    # D2(06-08)：持有1个交易日，未到期
    clock["now"] = datetime(2026, 6, 8, 15, 35, 0)
    paper.run_eod("2026-06-08", ohlcv_loader=loader, write_review=False)
    svc.process_eod("2026-06-08", ohlcv_loader=loader)
    assert svc.entries()[0]["status"] == "open"

    # D3(06-09)：持有2个交易日 = hold_days → 挂次日开盘卖单
    clock["now"] = datetime(2026, 6, 9, 15, 35, 0)
    paper.run_eod("2026-06-09", ohlcv_loader=loader, write_review=False)
    summary = svc.process_eod("2026-06-09", ohlcv_loader=loader)
    assert summary["exits_placed"] == 1
    assert svc.entries()[0]["status"] == "closing"

    # D4(06-10)：卖单按开盘价成交 → 持仓清零、条目收尾
    clock["now"] = datetime(2026, 6, 10, 15, 35, 0)
    paper.run_eod("2026-06-10", ohlcv_loader=loader, write_review=False)
    summary = svc.process_eod("2026-06-10", ohlcv_loader=loader)
    assert summary["closed"] == 1
    entry = svc.entries()[0]
    assert entry["status"] == "closed"
    assert paper.positions() == []                  # 已全部平仓
    sells = [t for t in paper.trades() if t["side"] == "sell"]
    assert len(sells) == 1 and sells[0]["qty"] == 2000
    assert sells[0]["traded_at"].startswith("2026-06-10")  # 到期次日开盘成交


def _signals(date, *codes, label="条件选股"):
    return {"updated_at": date, "label": label,
            "stocks": [{"code": code, "name": "样本", "reason": "资金流入"} for code in codes]}


def test_all_sources_share_daily_keys_and_screen_budget_survives_restart(paper_mod, tmp_path):
    paper = _paper_svc(paper_mod)
    cfg = dict(enabled=True, portfolio_enabled=True, portfolio_id="flow", screener_enabled=True,
               conditions={"flow": {"main_net_min": 1}}, screen_limit=2, price_type="close",
               per_stock_amount=6000, hold_days=3)
    date = "2026-06-04"

    def load(source, config, today):
        assert config["screen_sort"] == "main_net_wan" and today == date
        if source == "portfolio":
            return _signals(date, "600001", "600002", label="资金持续流入")
        return _signals(date, "600002", "600003", "600004")

    def service():
        return PaperAutoFollowService(paper, lambda: cfg, tmp_path / "auto.json",
                                      screen_loader=load, now_fn=paper._now)

    svc = service()
    assert svc.follow_report(_report([_item("600001", 85)]))["placed"] == 1
    result = svc.follow_screens()
    assert result["placed"] == 2
    assert result["sources"]["portfolio"]["skipped"] == result["sources"]["screener"]["skipped"] == 1
    assert svc.follow_report(_report([_item("600003", 99)]))["skipped"] == 1
    entries = {entry["code"]: entry for entry in svc.entries()}
    assert entries["600001"]["source"] == "opportunity"
    assert entries["600002"]["source_label"] == "资金持续流入"
    assert entries["600003"]["source"] == "screener" and entries["600003"]["score"] is None
    assert entries["600003"]["reason"] == "资金流入" and entries["600003"]["hold_days"] == 3
    assert all(o["amount_budget"] == 6000 and o["price_type"] == "close" for o in paper.orders())
    svc = service()
    assert svc.follow_screens()["placed"] == 0
    assert svc.status()["last_screens"]["portfolio"]["total"] == 2
    assert len(paper.orders()) == 3
    cfg["screen_limit"] = 3
    assert svc.follow_screens()["placed"] == 1
    assert len(paper.orders()) == 4
    svc.reset_account()
    assert svc.follow_screens()["placed"] == 0
    assert not paper.orders() and not svc.status()["last_screens"]


def test_screens_wait_for_close_and_discard_stale_or_disabled_results(paper_mod, tmp_path):
    now = [datetime(2026, 6, 4, 15, 29)]
    cfg = dict(enabled=True, opportunity_enabled=False, screener_enabled=True,
               conditions={"market": {"price_min": 5}})
    paper = _paper_svc(paper_mod)
    calls = []

    def load(source, config, date):
        calls.append(source)
        if len(calls) == 1:
            return _signals("2026-06-03", "600001")
        cfg["enabled"] = False
        return _signals(date, "600002")

    svc = PaperAutoFollowService(paper, lambda: cfg, tmp_path / "auto.json",
                                 now_fn=lambda: now[0], screen_loader=load)
    assert not svc.follow_report(_report([_item("600000", 95)]))["enabled"]
    assert svc.follow_screens()["placed"] == 0 and not calls
    svc.reset_account()  # 盘中重置，当日收盘后仍应检查新的选股信号
    now[0] = datetime(2026, 6, 6, 18)
    assert svc.follow_screens()["placed"] == 0 and not calls
    now[0] = datetime(2026, 6, 4, 15, 30)
    assert "日期" in svc.follow_screens()["sources"]["screener"]["message"]
    assert "配置已变更" in svc.follow_screens()["sources"]["screener"]["message"]
    assert svc.follow_screens()["placed"] == 0
    assert calls == ["screener", "screener"] and not paper.orders()


def test_interrupted_screen_recovers_without_exceeding_limit(paper_mod, tmp_path, monkeypatch):
    paper = _paper_svc(paper_mod)
    cfg = dict(enabled=True, portfolio_enabled=True, portfolio_id="flow", screen_limit=1)
    svc = PaperAutoFollowService(paper, lambda: cfg, tmp_path / "auto.json", now_fn=paper._now,
                                 screen_loader=lambda s, c, day: _signals(day, "600001", "600002"))
    with monkeypatch.context() as patch:
        def interrupted(_state):
            raise OSError("写入中断")
        patch.setattr(svc, "_save_state", interrupted)
        with pytest.raises(OSError):
            svc.follow_screens()
    assert svc.follow_screens()["placed"] == 0
    assert svc.status()["counts"] == {"pending": 1}
    assert [o["ts_code"] for o in paper.orders()] == ["600001"]


def test_failed_plan_does_not_block_conditions_or_expiry_after_disabling(paper_mod, tmp_path):
    clock = [datetime(2026, 6, 4, 16)]
    paper = paper_mod.PaperTradingService(quote_provider=lambda _: {}, now_fn=lambda: clock[0])
    cfg = dict(enabled=True, portfolio_enabled=True, portfolio_id="deleted", screener_enabled=True,
               conditions={"market": {"price_min": 5}}, price_type="close", hold_days=1)

    def load(source, config, date):
        if source == "portfolio":
            raise ValueError("组合不存在")
        return _signals(date, "600001")

    svc = PaperAutoFollowService(paper, lambda: cfg, tmp_path / "auto.json",
                                 now_fn=lambda: clock[0], screen_loader=load)
    assert svc.follow_screens()["placed"] == 1
    assert svc.status()["last_screens"]["portfolio"]["message"] == "组合不存在"
    cfg["enabled"] = False
    days = ["2026-06-05", "2026-06-08", "2026-06-09"]
    loader = lambda _: _daily_df(days)
    for day in days:
        clock[0] = datetime.fromisoformat(day + "T16:00")
        paper.run_eod(day, ohlcv_loader=loader, write_review=False)
        svc.process_eod(day, ohlcv_loader=loader)
        assert not svc.follow_screens()["placed"]
    assert svc.status()["counts"] == {"closed": 1}
    assert [o["price_type"] for o in paper.orders()] == ["open", "close"]


def _managed(paper_mod, tmp_path, **overrides):
    from analysis.portfolio_policy import normalize
    from analysis.screener_portfolio import Quote
    clock = [datetime(2026, 6, 4, 16)]
    paper = paper_mod.PaperTradingService(quote_provider=lambda _: {}, now_fn=lambda: clock[0])
    paper.reset(initial_cash=100000)
    legs = [dict(name="策略一", period=2, weight=70), dict(name="策略二", period=5, weight=30)]
    policy = normalize(dict(stock_cap=100, industry_cap=100, theme_cap=100,
                            risk_pct=0, cash_pct=10, **overrides))
    quotes = {code: Quote(code, 10., 0., 10., 11., 9., 20., 3., True)
              for code in ("600001", "600002")}
    scan = dict(_signals("2026-06-04", *quotes, label="组合"), legs=legs, policy=policy,
                portfolio_id="plan", cost=.2, version=1, frame=dict(
                    day="2026-06-04", signals=[{"600001": "甲"}, {"600001": "甲", "600002": "乙"}],
                    regime="neutral", available=[True, True], quotes=quotes, index=1000))
    cfg = dict(enabled=True, portfolio_enabled=True, portfolio_id="plan", per_stock_amount=100000,
               screen_limit=5, hold_days=10, price_type="open")
    svc = PaperAutoFollowService(paper, lambda: cfg, tmp_path / "auto.json",
                                 screen_loader=lambda *args: scan, now_fn=paper._now)
    return svc, paper, clock, scan


def test_portfolio_uses_actual_balance_frozen_periods_and_fees(paper_mod, tmp_path):
    from analysis.portfolio_execution import buy_lot
    svc, paper, clock, scan = _managed(paper_mod, tmp_path, health_gate=True)
    assert svc.follow_screens()["placed"] == 2
    assert svc.follow_screens()["placed"] == 0
    assert svc.status()["last_screens"]["portfolio"]["health"] == ["testing", "testing"]
    orders = {o["ts_code"]: o for o in paper.orders()}
    assert orders["600001"]["amount_budget"] == 63000
    assert orders["600002"]["amount_budget"] == 27000
    assert all(o["price_type"] == "close" for o in orders.values())
    # 后续机会榜不能动用已有委托冻结的钱，也不能重复买入组合持股。
    assert svc.follow_report(_report([_item("600003", 95)]))["placed"] == 0
    days = ["2026-06-05", "2026-06-08", "2026-06-09"]
    loader = lambda _: _daily_df(days)
    scan["legs"][0]["period"] = 10
    for day in days:
        clock[0] = datetime.fromisoformat(day+"T16:00")
        paper.settle(day, ohlcv_loader=loader)
        svc.process_eod(day, ohlcv_loader=loader)
    assert len(paper.positions()) == 1 and paper.positions()[0]["ts_code"] == "600002"
    buy = paper.get_order(orders["600001"]["id"])
    assert (buy["filled_qty"], buy["fee"]) == buy_lot(63000, 10, scan["policy"], .2)
    sell = paper.orders()[0]
    assert sell["side"] == "sell" and sell["filled_at"] == "2026-06-09 15:00:00"
    assert svc.status()["counts"] == {"closed": 1, "holding": 1}


def test_portfolio_halt_recovery_and_live_limit(paper_mod, tmp_path, monkeypatch):
    svc, paper, clock, scan = _managed(paper_mod, tmp_path, daily_limit=1)
    scan["frame"]["regime"] = "halt"
    assert svc.follow_screens()["placed"] == 0
    scan["frame"]["regime"] = "neutral"
    with monkeypatch.context() as patch:
        patch.setattr(svc, "_save_state", lambda _: (_ for _ in ()).throw(OSError("中断")))
        with pytest.raises(OSError):
            svc.follow_screens()
    assert svc.follow_screens()["placed"] == 0 and len(paper.orders()) == 1
    assert svc.entries()[0]["hold_days"] == 2
    clock[0] = datetime(2026, 6, 5, 16)
    assert paper.settle(ohlcv_loader=lambda _: _daily_df(["2026-06-05"], 11))["rejected_count"] == 1
    assert "涨停" in paper.orders()[0]["note"]
    assert not paper.positions()


def test_portfolio_exit_on_close_trigger_defers_limit_down(paper_mod, tmp_path):
    svc, paper, clock, scan = _managed(paper_mod, tmp_path, daily_limit=1, stop_loss=5, price_type="open")
    assert svc.follow_screens()["placed"] == 1
    bars = _daily_df(["2026-06-05", "2026-06-08", "2026-06-09"])
    bars["close"] = [9.4, 8.46, 8.8]
    bars["open"] = [10., 8.46, 8.7]
    for day in bars["timestamps"]:
        clock[0] = day.to_pydatetime().replace(hour=16)
        paper.settle(ohlcv_loader=lambda _: bars)
        svc.process_eod(ohlcv_loader=lambda _: bars)
    assert svc.entries()[0]["exit_reason"] == "止损"
    assert paper.orders()[0]["filled_at"] == "2026-06-09 09:30:00"
    assert not paper.positions()


def test_portfolio_does_not_fill_suspended_buy(paper_mod, tmp_path):
    svc, paper, clock, _ = _managed(paper_mod, tmp_path, daily_limit=1)
    assert svc.follow_screens()["placed"] == 1
    bars = _daily_df(["2026-06-05"])
    bars["volume"] = 0
    clock[0] = datetime(2026, 6, 5, 16)
    assert paper.settle(ohlcv_loader=lambda _: bars)["rejected_count"] == 1
    assert not paper.positions()


def test_portfolio_missed_entry_releases_cash_without_delayed_buy(paper_mod, tmp_path):
    svc, paper, clock, _ = _managed(paper_mod, tmp_path, daily_limit=1)
    assert svc.follow_screens()["placed"] == 1
    paper_mod.get_conn().executemany("INSERT INTO trade_calendar VALUES(?,1)", [("20260605",), ("20260608",)])
    clock[0] = datetime(2026, 6, 8, 16)
    assert paper.settle(ohlcv_loader=lambda _: None)["rejected_count"] == 1
    assert paper.follow_book({}) == (100000, 100000, {})


def test_follow_report_only_obeys_its_own_archived_risk(paper_mod, tmp_path):
    paper = _paper_svc(paper_mod, now=datetime(2026, 6, 4, 19))
    svc = _auto_svc(tmp_path, paper, {"enabled": True})
    report = _report([_item("600027", 91)])
    paper_mod.get_conn().execute("""
        INSERT INTO opportunity_run(run_at,run_date,report_file,extra_json)
        VALUES('2026-06-04T18:00:00','2026-06-04',?,'{"market_regime":"risk_off"}')
    """, (report["file"],))
    result = svc.follow_report(report)
    assert result["placed"] == 0 and "收缩" in result["message"] and not paper.orders()
    report["file"] = "opportunity_top10_20260604_170000.md"
    assert svc.follow_report(report)["placed"] == 1
