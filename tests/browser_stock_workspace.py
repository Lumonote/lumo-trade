"""Offline browser acceptance for the flat stock workspace and briefing.

Uses the real Jinja desktop template and shipped scripts. Every API response is
fixed in this file; no application server, user config, database, or network is
used. A staged patch can be checked with --source <stage> --base <repository>.
"""
from __future__ import annotations

import argparse
import copy
import json
import mimetypes
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import parse_qs, urlsplit

from jinja2 import Environment, FileSystemLoader, select_autoescape
from playwright.sync_api import expect, sync_playwright


ORIGIN = "http://kronos.test"
NAMES = {"600001": "样本甲", "600002": "样本乙", "600003": "缺失样本"}
EXPECTED_TABS = {
    "quick", "overview", "market_cycle", "main_force_phase", "volume_price_game",
    "chip_structure", "performance", "probability", "risk_control",
    "limit_up_screening", "main_force_deep", "capital_rankings", "quant_matrix",
    "chip_radar", "institutional_holdings", "panel", "ai_interpretation",
    "financials", "pattern_backtest", "related_news", "quant_behavior",
}


def stock_context(code):
    return {
        "success": True,
        "stock": {"code": code, "name": NAMES[code], "sector": "测试行业", "boards": []},
        "quote": {"price": 12.5, "change_pct": 1.2, "updated_at": "2026-11-25 15:00:00", "source": "fixture"},
        "kline_summary": {"available": True, "records": 120, "latest_close": 12.5},
        "reports": [], "analysis_results": [], "social": [],
        "trading_clients": {"clients": []},
    }


def suite_payload(code, marker=None):
    marker = marker or NAMES[code]
    axes = {
        "market_cycle": {"score": 72, "label": f"趋势{marker}", "reason": "趋势样本依据"},
        "main_force_phase": {"score": 68, "label": "中等偏强"},
        "volume_price_game": {"score": 62, "label": "量价配合"},
        "chip_structure": {"score": 55, "label": "筹码中性"},
        "performance": {"score": 48, "label": "业绩待验证"},
        "control_degree": {"score": 0, "label": "未知"},
        "quant_activity": {"score": 0, "label": "未知"},
    }
    result = {
        "success": True, "stock": stock_context(code)["stock"],
        "generated_at": "2026-11-26T09:30:00", "fixture_marker": marker,
        "overview": {
            "radar": axes, "last_updated": "2026-11-25T15:00:00",
            "key_signals": [{"label": "技术趋势", "value": "多头排列", "tone": "info"},
                            {"label": "风险", "value": f"风险{marker}", "tone": "warn"}],
            "deep_signals": [], "scenario_probability": {"bullish": 50, "bearish": 20, "sideways": 30},
            "strong_patterns": {"items": [{"name": "强势样本形态", "strength": "中", "days_ago": 1}]},
            "data_quality": {"available_dimensions": 5, "total_dimensions": 7},
        },
        "risk_control": {
            "available": True, "last_updated": "2026-11-25T15:00:00",
            "price_basis": {"price": 12.5, "source": "daily_close", "date": "2026-11-25"},
            "execution_plan": {"stop_loss": {"price": 11.5, "drop_pct": 8}, "risk_reward": {"ratio": "1:2"}},
            "hidden_risks": [{"text": f"风险{marker}"}], "deep_signals": [],
        },
        "quant_matrix": {"data_status": "stale", "last_updated": "2026-11-24T15:00:00",
                         "current_posture": "偏多", "multi_period_resonance": {"bull": 18, "bear": 6, "neutral": 6},
                         "signals_matrix": []},
        "panel": {"data_status": "unavailable", "analysts": []},
        "analysis_overlay": {"data_status": "unavailable", "reviewed": False,
                             "narrative_override": "未审阅覆盖不应成为结论"},
        "warnings": [f"数据提示{marker}"], "cached_reports": {}, "stub_tabs": [],
        "ai_interpretation": {"status": "not_generated", "report": None},
    }
    for key in ("market_cycle", "main_force_deep", "chip_control", "capital_rankings", "institutional_holdings",
                "related_news", "quant_behavior", "pattern_backtest", "limit_up_screening"):
        result.setdefault(key, {"data_status": "unavailable", "reason": "离线样本无此维度", "last_updated": None})
    if code == "600003":
        result["overview"] = {
            "radar": {key: {"score": None, "label": "数据不足"} for key in axes},
            "key_signals": [], "deep_signals": [], "scenario_probability": {},
        }
        result["risk_control"] = {"available": False, "reason": "历史数据不足"}
        result["quant_matrix"] = {"data_status": "unavailable"}
        result["warnings"] = ["历史数据不足"]
    return result


def render_desktop(source, base, integration=False, active_page="workspace_test"):
    env = Environment(loader=FileSystemLoader([str(source / "webui/templates"), str(base / "webui/templates")]),
                      autoescape=select_autoescape(["html"]))
    document = env.get_template("desktop.html").render(
        active_page=active_page, page_title="工作台验收", page_subtitle="离线固定样本",
        desktop_mode=True, pages={"paper_trading": {"title": "模拟盘"}, "capital_rankings": {"title": "资金榜单"}},
        assistant_enabled=True, asset_v=lambda _: "offline-test",
    )
    # Keep production script order while excluding independent page features.
    def keep_script(match):
        tag = match.group(0)
        scripts = "desktop_app|stock_workspace|horizons"
        if integration:
            scripts += "|operations|price_chart|desktop_kline|agent_assistant|paper_follow"
        return tag if re.search(r"/static/lumo_(?:" + scripts + r")\.js", tag) else ""
    return re.sub(r"<script\b[^>]*>[\s\S]*?</script>", keep_script, document, flags=re.I)


class FixtureRoutes:
    def __init__(self, source, base, integration=False):
        self.source, self.base = source, base
        self.html = render_desktop(source, base, integration=integration)
        self.pending = []
        self.hold_path = None
        self.held_once = False
        self.requests = []
        self.external = []

    def hold(self, path):
        assert not self.pending, "release the previous held request first"
        self.hold_path, self.held_once = path, False

    def release(self, *, failed=False, marker=None):
        route = self.pending.pop(0)
        path = urlsplit(route.request.url).path
        if failed:
            route.fulfill(status=503, json={"error": "迟到的旧请求错误"})
        else:
            route.fulfill(json=self.payload(path, marker=marker))

    def payload(self, path, marker=None):
        if path.startswith("/api/stock-context/"):
            return stock_context(path.rsplit("/", 1)[-1])
        if path.startswith("/api/stock-analysis-suite/"):
            code = path.split("/")[3]
            return suite_payload(code, marker=marker)
        if path.startswith("/api/watchlist"):
            return {"success": True, "items": [], "stocks": [], "watchlist": []}
        if path.startswith("/api/jobs"):
            return {"success": True, "jobs": []}
        return {"success": True, "items": [], "events": [], "stocks": [], "sectors": [],
                "data": [], "jobs": [], "reports": [], "available": False}

    def dispatch(self, route):
        request = route.request
        if not request.url.startswith(ORIGIN + "/"):
            self.external.append(request.url)
            return route.abort()
        path = urlsplit(request.url).path
        self.requests.append((request.method, path))
        if path == "/desktop/workspace_test":
            return route.fulfill(body=self.html, content_type="text/html")
        if path.startswith("/static/"):
            relative = Path("webui") / path.lstrip("/")
            candidate = self.source / relative
            if not candidate.is_file():
                candidate = self.base / relative
            if candidate.is_file():
                return route.fulfill(body=candidate.read_bytes(), content_type=mimetypes.guess_type(candidate)[0] or "application/octet-stream")
            return route.fulfill(status=404, body="missing fixture asset")
        if path == self.hold_path and not self.held_once:
            self.held_once = True
            self.pending.append(route)
            return
        if path == "/api/trading-plans":
            code = parse_qs(urlsplit(request.url).query).get("code", ["600001"])[0]
            return route.fulfill(json={"items": [{"code": code, "name": NAMES.get(code, code),
                                                  "available": False, "reason": "离线结构样本资料不足",
                                                  "chart": {"code": code, "records": [], "operation": {"available": False}}}]})
        if path.startswith("/api/stock-kline/"):
            return route.fulfill(json={"data": {"code": path.rsplit("/", 1)[-1], "records": []}})
        if path.startswith("/api/"):
            return route.fulfill(json=self.payload(path))
        return route.fulfill(status=404, body="outside offline test scope")


def wait_held(page, routes):
    for _ in range(60):
        if routes.pending:
            return
        page.wait_for_timeout(50)
    raise AssertionError(f"request was not made: {routes.hold_path}")


def open_stock(page, code, *, await_complete=True):
    call = "openStockContext({stock_code:code, stock_name:name})"
    if await_complete:
        page.evaluate("async ({code,name}) => await " + call, {"code": code, "name": NAMES[code]})
    else:
        page.evaluate("({code,name}) => { window.__pendingStock = " + call + "; }", {"code": code, "name": NAMES[code]})


def click_tab(page, name):
    # Existing in-app links use .click(), including deep links from the briefing.
    page.locator(f'#stockSuiteTabs [data-suite-tab="{name}"]').evaluate("node => node.click()")
    active = page.locator(f'#stockSuiteTabs [data-suite-tab="{name}"]')
    expect(active).to_be_visible()
    expect(active).to_have_attribute("aria-selected", "true")
    expect(active).to_have_attribute("tabindex", "0")
    expect(page.locator(f'#stockSuitePanels [data-suite-pane="{name}"]')).to_be_visible()


def assert_current(page, code, marker=None):
    assert page.evaluate("state.currentStockCode") == code
    assert page.evaluate("state.currentStockContext.stock.code") == code
    assert page.evaluate("state.currentSuitePayload.stock.code") == code
    if marker is not None:
        assert page.evaluate("state.currentSuitePayload.fixture_marker") == marker
    expect(page.locator("#stockContextTitle")).to_contain_text(NAMES[code])
    expect(page.locator("#stockContextMeta")).not_to_contain_text("读取失败")


def briefing_view(page, payload):
    return page.evaluate("""payload => {
      const host = document.createElement('div');
      host.innerHTML = window.LumoStockWorkspace.briefing(payload);
      return {text: host.textContent, conclusion: host.querySelector('.suite-briefing-conclusion h4')?.textContent,
              dangerous: host.querySelectorAll('img, script, svg, iframe').length};
    }""", payload)


def exercise_briefing_edges(page):
    payload = suite_payload("600001")
    payload["quant_matrix"].update(data_status="fresh", multi_period_resonance={"bull": 30, "bear": 0, "neutral": 0})
    payload["panel"] = {"data_status": "fresh", "consensus": {"bull": 0, "bear": 60, "neutral": 0, "score": 20, "label": "偏空"}}
    assert "存在多空意见" in briefing_view(page, payload)["text"]

    payload["overview"]["key_signals"] = []
    payload["risk_control"]["hidden_risks"] = []
    payload["risk_control"]["deep_signals"] = [{"tone": "danger", "text": "深度风险样本"},
                                                   {"tone": "info", "text": "普通说明不属于风险"}]
    view = briefing_view(page, payload)
    assert "深度风险样本" in view["text"]
    assert "普通说明不属于风险" not in view["text"]

    absent = suite_payload("600003")
    assert "资料不足" in briefing_view(page, absent)["conclusion"]
    neutral = copy.deepcopy(absent)
    neutral["overview"]["scenario_probability"] = {"bullish": 0, "bearish": 0, "sideways": 100}
    assert "资料不足" not in briefing_view(page, neutral)["conclusion"]
    known_zero = copy.deepcopy(absent)
    known_zero["overview"]["radar"]["market_cycle"] = {"score": 0, "label": "周期低位"}
    assert "有效评分 1 / 7 维" in briefing_view(page, known_zero)["text"]

    injection = '<img src=x onerror="window.__briefingInjected=1">'
    payload["risk_control"]["deep_signals"] = [{"tone": "warn", "text": injection}]
    payload["warnings"] = ["<script>window.__briefingInjected=2</script>"]
    payload["generated_at"] = '<svg onload="window.__briefingInjected=3">'
    view = briefing_view(page, payload)
    assert injection in view["text"], "source text should be preserved as text"
    assert view["dangerous"] == 0, "source strings must not become HTML"
    assert page.evaluate("window.__briefingInjected || null") is None


def exercise(page, routes, screenshots):
    page.goto(ORIGIN + "/desktop/workspace_test", wait_until="networkidle")
    assert page.evaluate("typeof window.LumoStockWorkspace") == "object"
    open_stock(page, "600001")
    expect(page.locator("#stockContextModal")).to_be_visible()
    expect(page.locator("#stockSuiteGroups, [data-suite-group]")).to_have_count(0)
    tabs = page.locator("#stockSuiteTabs button[data-suite-tab]:visible")
    expect(tabs).to_have_count(len(EXPECTED_TABS))
    assert set(tabs.evaluate_all("nodes => nodes.map(n => n.dataset.suiteTab)")) == EXPECTED_TABS
    expect(page.locator('#stockSuiteTabs [aria-selected="true"]')).to_have_count(1)

    # Arrow navigation moves the tab stop without activating another analysis.
    click_tab(page, "quick")
    quick = page.locator('#stockSuiteTabs [data-suite-tab="quick"]')
    overview = page.locator('#stockSuiteTabs [data-suite-tab="overview"]')
    quick.focus()
    quick.press("ArrowRight")
    expect(overview).to_be_focused()
    expect(overview).to_have_attribute("tabindex", "0")
    expect(quick).to_have_attribute("tabindex", "-1")
    expect(quick).to_have_attribute("aria-selected", "true")
    overview.press("Enter")
    expect(overview).to_have_attribute("aria-selected", "true")
    overview.press("Home")
    expect(quick).to_be_focused()
    expect(quick).to_have_attribute("tabindex", "0")
    expect(overview).to_have_attribute("aria-selected", "true")
    quick.press("Space")
    expect(quick).to_have_attribute("aria-selected", "true")

    # Each analysis must be directly accessible without a group selection.
    for target in sorted(EXPECTED_TABS):
        click_tab(page, target)
        expect(tabs).to_have_count(len(EXPECTED_TABS))

    click_tab(page, "overview")
    briefing = page.locator("#suitePaneOverview .suite-briefing")
    expect(briefing).to_be_visible()
    expect(briefing).to_contain_text("技术趋势：多头排列")
    expect(briefing).to_contain_text("风险样本甲")
    expect(briefing).to_contain_text("有效评分 5 / 7 维")
    expect(briefing).to_contain_text("历史数据")
    expect(briefing).to_contain_text("本次汇总：2026-11-26 09:30:00")
    expect(briefing).not_to_contain_text("未审阅覆盖不应成为结论")
    details = page.locator("#suitePaneOverview details.suite-summary-details")
    assert details.count() == 1
    assert details.get_attribute("open") is None
    details.locator("summary").click()
    expect(details.locator(".suite-summary-card")).to_be_visible()
    # The pre-existing strong-pattern deep link still opens the screening pane.
    details.locator("[data-jump-limit-up]").first.click()
    expect(page.locator('#stockSuitePanels [data-suite-pane="limit_up_screening"]')).to_be_visible()
    expect(tabs).to_have_count(len(EXPECTED_TABS))
    click_tab(page, "overview")
    targets = briefing.locator("[data-suite-jump]").evaluate_all("nodes => nodes.map(n => n.dataset.suiteJump)")
    assert targets
    for target in dict.fromkeys(targets):
        click_tab(page, "overview")
        page.locator(f'#suitePaneOverview .suite-briefing [data-suite-jump="{target}"]').first.click()
        expect(page.locator(f'#stockSuitePanels [data-suite-pane="{target}"]')).to_be_visible()
        expect(tabs).to_have_count(len(EXPECTED_TABS))
    click_tab(page, "overview")
    page.screenshot(path=str(screenshots / "stock-workspace-desktop.png"))
    page.set_viewport_size({"width": 1100, "height": 720})
    expect(briefing).to_be_visible()
    assert page.locator("#stockContextModal .modal-shell").evaluate("el => el.getBoundingClientRect().right <= innerWidth + 1")
    page.screenshot(path=str(screenshots / "stock-workspace-1100.png"))

    open_stock(page, "600003")
    click_tab(page, "overview")
    expect(briefing).to_contain_text("不足")
    expect(briefing).not_to_contain_text("NaN")
    expect(briefing).not_to_contain_text("undefined")
    expect(briefing).not_to_contain_text("0分")
    exercise_briefing_edges(page)

    # A slow context response must not overwrite B, including an old error.
    for failed in (False, True):
        routes.hold("/api/stock-context/600001")
        open_stock(page, "600001", await_complete=False)
        wait_held(page, routes)
        open_stock(page, "600002")
        routes.release(failed=failed)
        page.evaluate("async () => await window.__pendingStock")
        assert_current(page, "600002")

    # A slow suite response must not overwrite B or clear B's loading state.
    for failed in (False, True):
        routes.hold("/api/stock-analysis-suite/600001")
        open_stock(page, "600001", await_complete=False)
        wait_held(page, routes)
        open_stock(page, "600002")
        routes.release(failed=failed)
        page.evaluate("async () => await window.__pendingStock")
        assert_current(page, "600002")

    # A -> B -> A: matching only stock code would accept the obsolete first A.
    routes.hold("/api/stock-analysis-suite/600001")
    open_stock(page, "600001", await_complete=False)
    wait_held(page, routes)
    open_stock(page, "600002")
    open_stock(page, "600001")
    routes.release(marker="迟到旧摘要")
    page.evaluate("async () => await window.__pendingStock")
    assert_current(page, "600001", "样本甲")
    click_tab(page, "overview")
    expect(briefing).not_to_contain_text("迟到旧摘要")
    assert not routes.external, routes.external
    assert all(method == "GET" for method, _ in routes.requests), routes.requests


def exercise_operations(page, routes):
    page.goto(ORIGIN + "/desktop/workspace_test", wait_until="networkidle")
    open_stock(page, "600001")
    # The production operations module intentionally opens the cycle pane.
    expect(page.locator('#stockSuiteTabs [data-suite-tab="market_cycle"]')).to_have_attribute("aria-selected", "true")
    expect(page.locator("#suitePaneMarketCycle [data-op-risk]")).to_be_visible()
    page.locator("#suitePaneMarketCycle [data-op-risk]").click()
    expect(page.locator('#stockSuiteTabs [data-suite-tab="risk_control"]')).to_have_attribute("aria-selected", "true")
    expect(page.locator("#suitePaneRiskControl")).to_be_visible()
    click_tab(page, "overview")
    expect(page.locator(".suite-briefing")).to_be_visible()
    # The wrapper must continue to return the guarded Promise to callers.
    routes.hold("/api/stock-analysis-suite/600001")
    open_stock(page, "600001", await_complete=False)
    wait_held(page, routes)
    open_stock(page, "600002")
    routes.release(marker="包装入口迟到旧摘要")
    page.evaluate("async () => await window.__pendingStock")
    assert_current(page, "600002")
    expect(page.locator('#stockSuiteTabs [data-suite-tab="market_cycle"]')).to_have_attribute("aria-selected", "true")
    assert not routes.external, routes.external
    assert all(method == "GET" for method, _ in routes.requests), routes.requests


def exercise_paper_and_pet(browser, source, base, screenshots):
    routes = FixtureRoutes(source, base, integration=True)
    routes.html = render_desktop(source, base, integration=True, active_page="paper_trading")
    original = routes.payload
    def payload(path, marker=None):
        if path == "/api/paper/auto-follow":
            return {"config": {"enabled": True, "min_score": 78, "hold_days": 5, "per_stock_amount": 20000},
                    "last_report": {"date": "2026-06-04", "total": 2, "qualified": 1, "placed": 1, "skipped": 0},
                    "entries": [{"code": "600001", "name": "样本甲", "score": 86, "report_date": "2026-06-04",
                                 "status": "pending", "note": "等待下一交易日开盘价"}], "counts": {"pending": 1}}
        if path == "/api/paper/match":
            return {"filled_count": 0, "placed": 0, "still_pending": 1, "rejected_count": 0}
        if path == "/api/paper/account":
            return {"initial_cash": 1000000, "cash": 1000000, "position_value": 0, "total_equity": 1000000,
                    "float_pnl": 0, "realized_pnl": 0}
        return original(path, marker)
    routes.payload = payload
    context = browser.new_context(viewport={"width": 1370, "height": 850}, service_workers="block")
    context.add_init_script("localStorage.setItem('kronos_risk_ack_v1','1')")
    context.route("**/*", routes.dispatch)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        page.goto(ORIGIN + "/desktop/workspace_test", wait_until="networkidle")
        expect(page.locator("#paperFollowSummary")).to_contain_text("待买入 1")
        page.locator("#paperMatchBtn").click()
        expect(page.locator("#paperMatchBtn")).to_be_enabled()
        page.locator("#paperFollowDetails summary").click()
        expect(page.locator("#paperFollowList")).to_contain_text("等待下一交易日开盘价")
        page.screenshot(path=str(screenshots / "paper-follow.png"))
        page.locator("[data-follow-code]").click()
        expect(page.locator("#suitePaneMarketCycle")).to_be_visible()
        page.locator("#lumoAgentToggle").click()
        page.locator("#lumoAgentShortcuts").get_by_text("资金榜单").click()
        expect(page.locator('[data-suite-pane="capital_rankings"]')).to_be_visible()
        page.locator("#lumoAgentQuestion").fill("切换到操盘风控")
        page.locator("#lumoAgentQuestion").press("Enter")
        expect(page.locator("#suitePaneRiskControl")).to_be_visible()
        expect(page.locator("#lumoAgentScope option:checked")).to_contain_text("600001 · 操盘风控")
        page.screenshot(path=str(screenshots / "pet-stock.png"))
        assert [path for method, path in routes.requests if method == "POST"] == ["/api/paper/match"]
        assert not routes.external and not errors, (routes.external, errors)
    finally:
        context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--base", type=Path)
    parser.add_argument("--channel", default=os.getenv("KRONOS_BROWSER_CHANNEL", "chrome"))
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    source, base = args.source.resolve(), (args.base or args.source).resolve()
    screenshots = args.screenshots or Path(tempfile.mkdtemp(prefix="kronos-stock-workspace-"))
    screenshots.mkdir(parents=True, exist_ok=True)
    routes = FixtureRoutes(source, base)
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=args.channel or None, headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 920}, service_workers="block")
        context.add_init_script("localStorage.setItem('kronos_risk_ack_v1','1')")
        context.route("**/*", routes.dispatch)
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            exercise(page, routes, screenshots)
            assert not errors, errors
            integration_routes = FixtureRoutes(source, base, integration=True)
            integration_context = browser.new_context(viewport={"width": 1440, "height": 920}, service_workers="block")
            integration_context.add_init_script("localStorage.setItem('kronos_risk_ack_v1','1')")
            integration_context.route("**/*", integration_routes.dispatch)
            integration_page = integration_context.new_page()
            integration_page.on("pageerror", lambda error: errors.append(str(error)))
            try:
                exercise_operations(integration_page, integration_routes)
                assert not errors, errors
            finally:
                integration_context.close()
            exercise_paper_and_pet(browser, source, base, screenshots)
            print(json.dumps({"passed": True, "tabs": len(EXPECTED_TABS), "groups": 0, "paper_and_pet": True,
                              "race_scenarios": 6, "operations_wrapper": True, "briefing_edges": 7,
                              "keyboard_navigation": True, "screenshots": str(screenshots)}, ensure_ascii=False))
        except Exception:
            page.screenshot(path=str(screenshots / "failure.png"))
            print(json.dumps({"passed": False, "page_errors": errors, "screenshots": str(screenshots)}, ensure_ascii=False))
            raise
        finally:
            context.close()
            browser.close()


if __name__ == "__main__":
    main()
