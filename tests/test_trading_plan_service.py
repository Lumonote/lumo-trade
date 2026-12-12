from datetime import datetime
import json

import pytest

from tests.test_trading_plan import TODAY, bars, pulse
from webui.services.trading_plan_service import TradingPlanService


def service(tmp_path, **overrides):
    codes = ["000001", "600000", "600036"]
    options = dict(store_path=tmp_path / "plans.json",
        watchlist=lambda: [{"code": c, "name": c} for c in codes],
        opportunities=lambda: {"date": TODAY.isoformat(), "items": []},
        market_pulse=pulse, holdings=lambda: {"account": {"cash": 100000, "total_equity": 100000}, "positions": []},
        quotes=lambda selected: {c: {"price": bars()["records"][-1]["close"], "quote_date": TODAY.isoformat()} for c in selected},
        kline=lambda c: bars(), metadata=lambda c: {"sector": "银行", "boards": ["银行"]},
        now=lambda: datetime(2026, 9, 30, 14, 0))
    return TradingPlanService(**{**options, **overrides})


def lock(svc, item):
    return svc.lock_plan({"code": item["code"], "expected_revision": item["revision"],
                          "basis_key": item["candidate"]["basis_key"]})


def test_horizon_review_uses_frozen_order_and_original_risk(tmp_path):
    report = {"date": TODAY.isoformat(), "run_id": 5, "items": [
        {"code": "000001", "score": 80, "signals": {"exclusions": ["🚨 业绩下滑"]}},
        {"code": "600000", "score": 76}, {"code": "600036", "score": 68}],
        "horizons": {"market": {"as_of": TODAY.isoformat(), "fresh": True},
                     "periods": [{"horizon": 3, "picks": [{"code": "600000"}, {"code": "000001"}],
                                  "preview": [{"code": "600036"}]}]}}
    svc = service(tmp_path, opportunities=lambda: report)
    def review(run_id="5"):
        return svc.overview(scope="opportunities", horizon="3", run_id=run_id)

    result = review()
    assert [p["code"] for p in result["items"]] == ["600000", "000001"]
    assert result["items"][1]["new_position_pct"] == 0
    assert any("业绩下滑" in s for s in result["items"][1]["blockers"])
    with pytest.raises(ValueError, match="扫描记录已变化"):
        review("4")
    report["horizons"]["market"]["restriction"] = "风格未确认"
    with pytest.raises(ValueError, match="市场受限"):
        review()


def test_pressure_only_blocks_new_risk_on_matching_index_day(tmp_path):
    p = dict(pulse(), pressure=65, pressure_as_of=TODAY.isoformat())
    svc = service(tmp_path, market_pulse=lambda: p)
    result = svc.overview()
    assert result["market"]["new_budget_pct"] == 0
    assert all("综合压力" in " ".join(r["blockers"]) and not r["new_position_pct"] for r in result["items"])
    p["pressure_as_of"] = "2026-09-29"
    assert svc.overview()["market"]["entry_allowed"]
    p["pressure_as_of"] = TODAY.isoformat()
    p["pressure"] = 64.9
    assert svc.overview()["market"]["entry_allowed"]


def test_graph_model_and_account_plan_use_the_same_structural_levels(tmp_path):
    from analysis.operation_models import analyze_operations
    from analysis.sector_opportunities import sector_landscape
    from tests.test_operation_models import model_bars, NOW
    from tests.test_sector_opportunities import series
    rows = model_bars()
    op = analyze_operations(rows, now=NOW)
    kl = {"available": True, "records": rows, "operation": op, "source": "test"}
    market = pulse()
    market["sectors"] = {"landscape": sector_landscape({("银行", "行业"): series()}, reference_date="2026-10-01")}
    svc = service(tmp_path, kline=lambda c: kl, market_pulse=lambda: market, now=lambda: NOW,
        quotes=lambda codes: {c: {"price": rows[-1]["close"], "quote_date": "2026-09-30"} for c in codes},
        opportunities=lambda: {"date":"2026-09-30", "items":[{"code":"000001", "score":85, "signals":{"rsi":50}}]})
    item = svc.overview(code="000001")["items"][0]
    assert item["model"]["state"] == "triggered"
    assert item["levels"] == item["chart"]["operation"]["levels"]
    assert len(item["chart"]["records"]) == 240
    assert len(svc.overview(limit=1)["items"][0]["chart"]["records"]) == 60
    assert item["status"] == "entry"
    assert lock(svc, item)[1] == 200
    rows[-1]["volume"] = None
    kl["operation"] = analyze_operations(rows, now=NOW)
    updated = svc.overview(code="000001")["items"][0]
    assert updated["locked"]
    assert updated["status"] == "blocked"
    assert any("模型待确认" in b for b in updated["blockers"])


def test_invalid_latest_ohlc_cannot_reuse_an_older_model_confirmation(tmp_path):
    from analysis.operation_models import analyze_operations
    from tests.test_operation_models import model_bars, NOW
    rows=model_bars()
    rows[-1]["open"]=rows[-1]["high"]+1
    op=analyze_operations(rows,now=NOW)
    item=service(tmp_path,now=lambda:NOW,kline=lambda c:{"records":rows,"operation":op}).overview(code="000001")["items"][0]
    assert not item["candidate"]["available"]
    assert "OHLC" in item["candidate"]["reason"]


def test_batch_allocations_share_sector_and_total_budget(tmp_path):
    out = service(tmp_path).overview()
    items = out["items"]
    assert sum(p["new_position_pct"] for p in items) <= out["market"]["sector_cap_pct"]
    assert sum(p["new_position_pct"] for p in items) <= out["market"]["new_budget_pct"]
    assert items[0]["trial_position_pct"] == pytest.approx(items[0]["new_position_pct"] * .4)
    assert items[-1]["new_position_pct"] < items[0]["new_position_pct"]


def test_saved_stop_does_not_follow_new_prices_and_reads_do_not_write(tmp_path):
    svc = service(tmp_path)
    old = svc.overview(code="000001")["items"][0]
    assert lock(svc, old)[1] == 200
    text = svc.store_path.read_text()
    svc._quotes = lambda codes: {"000001": {"price": old["levels"]["stop_loss"] - .1, "quote_date": TODAY.isoformat()}}
    svc._holdings = lambda: {"account": {"cash": 99000, "total_equity": 100000},
                            "positions": [{"ts_code": "000001.SZ", "qty": 100, "market_value": 1000}]}
    updated = svc.overview(code="000001")["items"][0]
    assert updated["status"] == "exit"
    assert updated["levels"]["stop_loss"] == old["levels"]["stop_loss"]
    assert svc.store_path.read_text() == text


def test_conflicting_revision_and_price_basis_rejected(tmp_path):
    svc = service(tmp_path)
    item = svc.overview(code="000001")["items"][0]
    assert lock(svc, item)[1] == 200
    assert lock(svc, item)[1] == 409
    item["revision"] = 1
    item["candidate"]["basis_key"] = "stale"
    assert lock(svc, item)[1] == 409


def test_corrupt_plan_file_is_not_silently_overwritten(tmp_path):
    svc = service(tmp_path)
    svc.store_path.write_text("broken")
    with pytest.raises(ValueError):
        svc.overview()
    assert svc.store_path.read_text() == "broken"


def test_pagination_avoids_fetching_every_stock(tmp_path):
    seen = []
    svc = service(tmp_path, kline=lambda c: seen.append(c) or bars())
    out = svc.overview(offset=1, limit=1)
    assert seen == ["600000"]
    assert out["total"] == 3


@pytest.mark.parametrize("selected", [None, "000001"])
def test_list_and_detail_charts_keep_kline_panic_without_extra_fetch(tmp_path, selected):
    from analysis.panic_indicator import panic_from_bars

    payload = bars()
    payload["panic"] = panic_from_bars(payload["records"])
    original = json.dumps(payload, sort_keys=True)
    calls = []
    svc = service(tmp_path, kline=lambda code: calls.append(code) or payload)
    item = svc.overview(code=selected, limit=1)["items"][0]
    assert item["chart"]["panic"] == payload["panic"]
    assert item["chart"]["panic"]["available"]
    assert calls == ["000001"]
    assert json.dumps(payload, sort_keys=True) == original


@pytest.mark.parametrize("missing_panic", [None, {"available": False}])
def test_chart_panic_falls_back_to_existing_bars(tmp_path, missing_panic):
    from analysis.panic_indicator import panic_from_bars

    payload = {**bars(), "panic": missing_panic}
    item = service(tmp_path, kline=lambda code: payload).overview(code="000001")["items"][0]
    assert item["chart"]["panic"] == panic_from_bars(payload["records"])


def test_missing_bars_can_use_real_quote_for_snapshot_panic(tmp_path):
    quote = {"price": 10, "change_pct": -5, "quote_date": TODAY.isoformat()}
    svc = service(tmp_path, kline=lambda code: {}, quotes=lambda codes: {c: quote for c in codes})
    panic = svc.overview(code="000001")["items"][0]["chart"]["panic"]
    assert panic["available"] and panic["quality"] == "snapshot"
    assert panic["score"] == 75 and panic["as_of"] == TODAY.isoformat()


def test_missing_bars_and_quote_still_report_panic_unavailable(tmp_path):
    svc = service(tmp_path, kline=lambda code: {}, quotes=lambda codes: {})
    panic = svc.overview(code="000001")["items"][0]["chart"]["panic"]
    assert not panic["available"] and panic["score"] is None


def test_unavailable_market_does_not_turn_unknown_into_sell_signal(tmp_path):
    svc = service(tmp_path, market_pulse=lambda: {}, holdings=lambda: {
        "account": {"cash": 99000, "total_equity": 100000},
        "positions": [{"ts_code": "000001", "qty": 100, "market_value": 1000}]})
    item = svc.overview(code="000001")["items"][0]
    assert item["status"] == "hold"
    assert item["new_position_pct"] == 0


def test_failed_kline_only_degrades_one_plan(tmp_path):
    def kline(code):
        if code == "000001":
            raise RuntimeError("offline")
        return bars()
    out = service(tmp_path, kline=kline).overview()
    assert not out["items"][0]["available"]
    assert out["items"][1]["available"]


def test_held_plan_reset_cannot_lower_stop(tmp_path):
    svc = service(tmp_path)
    item = svc.overview(code="000001")["items"][0]
    assert lock(svc, item)[1] == 200
    saved = json.loads(svc.store_path.read_text())
    old_stop = saved["plans"]["000001"]["levels"]["stop_loss"] + .01
    saved["plans"]["000001"]["levels"]["stop_loss"] = old_stop
    svc.store_path.write_text(json.dumps(saved))
    svc._holdings = lambda: {"account": {"cash": 99000, "total_equity": 100000},
                            "positions": [{"ts_code": "000001", "qty": 100, "market_value": 1000}]}
    item = svc.overview(code="000001")["items"][0]
    assert lock(svc, item)[1] == 200
    assert json.loads(svc.store_path.read_text())["plans"]["000001"]["levels"]["stop_loss"] >= old_stop


def test_missing_quote_for_other_holding_blocks_portfolio_additions(tmp_path):
    svc = service(tmp_path, quotes=lambda codes: {"000001": {
        "price": bars()["records"][-1]["close"], "quote_date": TODAY.isoformat()}},
        holdings=lambda: {"account": {"cash": 99000, "total_equity": 100000},
                          "positions": [{"ts_code": "600000", "qty": 100, "market_value": 1000}]})
    out = svc.overview(code="000001")
    assert out["degraded"]["holdings_quotes"]
    assert not out["market"]["entry_allowed"]
    assert not out["market"]["account_available"]
    assert out["market"]["used_position_pct"] is None
    assert out["market"]["reduce_pct"] == 0
    assert out["items"][0]["new_position_pct"] == 0
