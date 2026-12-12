"""离线验收工作台周期切换、预览隔离、计划复核和个股跳转。"""
import os
from pathlib import Path
import tempfile
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from browser_stock_workspace import FixtureRoutes, ORIGIN, render_desktop


def board():
    def pick(code, name):
        return dict(code=code, name=name, base=74, score=78, rank=12, risk=[])
    stats = dict(win=55, net=1, tail=-3, samples=100)
    periods = []
    for h in (1, 3, 5, 10):
        periods.append(dict(horizon=h, baseline=stats, active=h == 1, training_days=14, validation_days=10,
                            required_validation_days=10, mature_days=26, reason="通过分期验证" if h == 1 else "净收益优势不足",
                            profile=["趋势启动", 20], candidate=None if h == 10 else dict(stats, win=58),
                            picks=[pick("600001", "样本甲")], preview=[pick("600002", "<样本乙>")]))
    return dict(available=True, run_id=21, periods=periods, archived=True, report_date="2026-09-30",
                market=dict(fresh=True, regime="neutral", pressure=44, breadth=52), cost=.2, as_of="2026-09-30")


class Workbench(FixtureRoutes):
    def __init__(self, source):
        super().__init__(source, source)
        self.html = render_desktop(source, source, active_page="workbench")
        self.board = board()
        self.reviews = []

    def dispatch(self, route):
        url = urlsplit(route.request.url)
        if url.path == "/api/opportunity/horizons":
            return route.fulfill(json=self.board)
        if url.path == "/api/trading-plans" and "horizon=" in url.query:
            self.reviews.append(parse_qs(url.query))
            return route.fulfill(json={"market": {}, "items": [
                dict(status="blocked", code="600001", status_label="暂停新增", blockers=["复核板块"])]})
        return super().dispatch(route)


def main():
    routes = Workbench(Path(__file__).resolve().parents[1])
    errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("KRONOS_BROWSER_CHANNEL", "chrome") or None,
                                             headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 940}, service_workers="block")
        context.add_init_script("localStorage.setItem('kronos_risk_ack_v1','1')")
        context.route("**/*", routes.dispatch)
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(ORIGIN + "/desktop/workspace_test", wait_until="networkidle")
        panel = page.locator("#opportunityHorizons")
        expect(panel.locator("[data-hz-day]")).to_have_count(4)
        expect(panel.locator('[data-hz-day="1"]')).to_contain_text("58.00%")
        panel.locator('[data-hz-day="10"]').click()
        expect(panel.locator(".hz-detail")).to_contain_text("数据不足")
        panel.locator('[data-hz-day="3"]').click()
        panel.locator("[data-hz-preview]").click()
        expect(panel.locator("[data-hz-code]")).to_contain_text("<样本乙>")
        expect(panel.locator("[data-hz-review]")).to_have_count(0)
        panel.locator("[data-hz-preview]").click()
        panel.locator("[data-hz-review]").click()
        expect(panel.locator("[data-hz-conditions]")).to_contain_text("复核板块")
        assert routes.reviews == [{"scope": ["opportunities"], "run_id": ["21"], "horizon": ["3"]}]
        screenshot = Path(tempfile.mkdtemp(prefix="kronos-horizon-")) / "panel.png"
        panel.screenshot(path=screenshot)
        routes.board["market"]["restriction"] = "风险收缩"
        panel.locator("[data-hz-refresh]").click()
        expect(panel).to_contain_text("风险收缩")
        expect(panel.locator("[data-hz-review]")).to_have_count(0)
        panel.locator("[data-hz-code]").click()
        expect(page.locator("#stockContextModal")).to_be_visible()
        expect(page.locator("#stockContextModal")).to_contain_text("样本甲")
        routes.board = {"available": False}
        page.reload(wait_until="networkidle")
        expect(panel).to_contain_text("暂无全市场挖掘记录")
        assert not errors, errors
        assert not routes.external
        print("分周期工作台验收通过", screenshot)
        browser.close()


if __name__ == "__main__":
    main()
