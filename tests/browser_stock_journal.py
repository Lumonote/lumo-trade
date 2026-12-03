"""Offline journal acceptance: shipped desktop UI and real native HTTP handlers.

All journal writes use a temporary database; quote fixtures are deliberately
labelled samples. Other desktop APIs are stubbed and external requests blocked.
Run: python3.11 tests/browser_stock_journal.py
"""
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import parse_qsl, urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from playwright.sync_api import expect, sync_playwright
from robyn.testing import TestClient
from market_test_sandbox import offline_market_runtime
from webui.services.stock_journal_service import StockJournalService

ORIGIN = "http://kronos.test"
PREFIX = "/api/stock-journal"


class Routes:
    def __init__(self, client):
        self.client = client
        self.failed_save = False
        self.fail_next_save = False
        self.hold_path = None
        self.held = []

    def dispatch(self, route):
        req = route.request
        parsed = urlsplit(req.url)
        if not req.url.startswith(ORIGIN + "/"):
            return route.abort()
        path = parsed.path
        if path == self.hold_path:
            self.held.append(route)
            return
        if path == PREFIX + "/entries" and req.method == "POST" and self.fail_next_save:
            self.fail_next_save = False
            self.failed_save = True
            return route.fulfill(status=503, json={"error": "离线验收：模拟写入失败"})
        if path.startswith(PREFIX) or path.startswith("/static/") or path == "/desktop/stock_journal":
            if req.method == "POST":
                response = self.client.post(path, json_data=req.post_data_json)
            else:
                response = self.client.get(path, query_params=dict(parse_qsl(parsed.query)))
            return route.fulfill(status=response.status_code, body=response.content,
                                 content_type=response.headers.get("Content-Type") or "application/json")
        return route.fulfill(json={"success": True, "items": [], "events": [], "stocks": [],
                                  "sectors": [], "jobs": [], "reports": [], "data": [], "available": False})


def fixture_service(root):
    import sqlite3
    # Industry fixtures have dated provenance; missing market history and
    # technical indicators must still remain unknown in the UI.
    local_data = sqlite3.connect(":memory:")
    local_data.row_factory = sqlite3.Row
    local_data.executescript("""
        CREATE TABLE quant_radar_stock_daily(code TEXT,name TEXT,industry TEXT,price REAL,
            change_pct REAL,trade_date TEXT,turnover REAL,volume_ratio REAL,amplitude REAL,main_net_inflow REAL);
        INSERT INTO quant_radar_stock_daily(code,name,industry,trade_date)
            VALUES ('600519','样本茅台','白酒','2026-12-03'),
                   ('000001','样本银行','银行','2026-12-03');
    """)
    stocks = [{"code": "600519", "name": "样本茅台", "industry": "白酒", "price": 1450.25},
              {"code": "000001", "name": "样本银行", "industry": "银行", "price": 12.34}]
    def quote(codes):
        return {code: {"price": 1450.25 if code == "600519" else 12.34,
                       "name": "样本茅台" if code == "600519" else "样本银行",
                       "change_pct": 1.25 if code == "600519" else -0.5,
                       "quote_time": "2026-12-03T10:31:25+08:00", "source": "browser_fixture"}
                for code in codes}
    service = StockJournalService(root / "journal.sqlite", connection_provider=lambda: local_data,
                                  universe_provider=lambda: stocks, quote_provider=quote,
                                  clock=lambda: datetime(2026, 12, 3, 10, 32, tzinfo=ZoneInfo("Asia/Shanghai")))
    return service, local_data


def filter_entries(page, selector, value, total):
    page.locator(selector).fill(value)
    # Input synchronously changes the count to “正在搜索…”. Wait for the
    # completed response even when the previous result had the same row count.
    expect(page.locator("#sjCount")).to_have_text(f"{total} 篇")
    expect(page.locator(".sj-entry")).to_have_count(total)


def exercise(page, routes, service, out):
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(ORIGIN + "/desktop/stock_journal", wait_until="networkidle")
    expect(page.locator('.nav a[href="/desktop/stock_journal"]')).to_have_class("active")
    expect(page.locator("#sjCalendar")).to_be_visible()
    expect(page.locator("#sjCalendarGrid .sj-calendar-day")).to_have_count(42)
    body = page.locator("#sjBody")
    routes.hold_path = PREFIX + "/stocks"
    body.fill("今天观察 @")
    options = page.locator('#sjStockOptions [role="option"]')
    expect(options).to_have_count(2)
    body.press("ArrowDown")
    for _ in range(30):
        if routes.held:
            break
        page.wait_for_timeout(50)
    assert routes.held, "expected background mention refresh"
    routes.hold_path = None
    routes.held.pop(0).fulfill(json=service.search_stocks(""))
    expect(page.locator('#sjStockOptions [aria-selected="true"]')).to_contain_text("样本银行")
    body.press("Enter")
    expect(body).to_have_value("今天观察 @样本银行(000001) ")
    expect(page.locator("#sjSnapshots")).to_contain_text("12.34")
    body.press("End")
    body.type(" @6005")
    expect(options).to_have_count(1)
    body.press("Enter")
    expect(page.locator("#sjSnapshotCount")).to_have_text("2 只股票")
    expect(page.locator("#sjSnapshots")).to_contain_text("1,450.25")
    page.locator("#sjTitle").fill("等待证据，而非追逐价格")
    body.press("End")
    body.type("\n")
    page.keyboard.insert_text("<img src=x onerror=window.__injected=1>\n先验证经营变化，再评价判断。")
    page.wait_for_timeout(350)
    original_text = body.input_value().strip()
    page.reload(wait_until="networkidle")
    expect(body).to_have_value(original_text)
    expect(page.locator("#sjSnapshots")).to_contain_text("1,450.25")
    # Chinese IME Enter must never select a stock before composition ends.
    body.press("End")
    body.type(" @")
    expect(options).to_have_count(2)
    body.dispatch_event("compositionstart")
    expect(page.locator("#sjMention")).to_be_hidden()
    body.dispatch_event("keydown", {"key": "Enter", "isComposing": True})
    assert body.input_value().endswith(" @")
    body.dispatch_event("compositionend")
    expect(page.locator("#sjMention")).to_be_visible()
    body.press("Escape")
    expect(page.locator("#sjMention")).to_be_hidden()
    body.fill(original_text)

    # Failed saves retain all text and server snapshot associations.
    routes.fail_next_save = True
    page.locator("#sjSave").click()
    expect(page.locator("#sjNotice")).to_contain_text("模拟写入失败")
    expect(body).to_have_value(original_text)
    assert not body.evaluate("el => el.readOnly")
    body.press("Control+s")
    expect(body).to_have_attribute("readonly", "")
    expect(page.locator("#sjReviews")).to_be_visible()
    assert service.list_entries()["total"] == 1
    entry = service.list_entries()["entries"][0]
    assert len(entry["snapshots"]) == 2
    assert [s["sector"]["name"] for s in entry["snapshots"]] == ["银行", "白酒"]
    assert entry["body"] == original_text
    assert page.evaluate("window.__injected || null") is None
    assert page.locator("#stockJournalRoot img").count() == 0
    # Snapshot survives later price changes, route reload and service restart.
    service._quote_provider = lambda codes: {code: {"price": 9999} for code in codes}
    page.reload(wait_until="networkidle")
    page.locator(".sj-entry").first.click()
    expect(body).to_have_value(original_text)
    expect(page.locator("#sjSnapshots")).to_contain_text("1,450.25")
    expect(page.locator("#sjSnapshots")).not_to_contain_text("9,999")
    page.locator("#sjReviewBody").fill("验证后发现：先前忽略了竞争变化。")
    page.locator("#sjReviewProcess").select_option("improve")
    page.locator("#sjReviewOutcome").select_option("unexpected")
    page.locator("#sjReviewSave").click()
    expect(page.locator("#sjReviewList")).to_contain_text("忽略了竞争变化")
    saved = service.get_entry(entry["id"])["entry"]
    assert saved["body"] == entry["body"] and saved["snapshots"] == entry["snapshots"]
    assert len(saved["reviews"]) == 1
    page.locator("#sjSnapshots summary").filter(has_text="技术指标与计算口径").first.click()
    expect(page.locator("#sjSnapshots")).to_contain_text("未知")
    with page.expect_download() as downloaded:
        page.locator("#sjExport").click()
    download = downloaded.value
    download.save_as(out / "stock-journal-export.md")
    content = (out / "stock-journal-export.md").read_text()
    assert "browser_fixture" in content and "忽略了竞争变化" in content and "captured_at" in content
    page.screenshot(path=str(out / "stock-journal-desktop.png"), full_page=True)
    for width in (1100, 760):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.locator("#stockJournalRoot").evaluate("el => el.scrollWidth <= el.clientWidth + 1"), width
        page.screenshot(path=str(out / f"stock-journal-{width}.png"), full_page=True)

    # Research enum and confidence must agree across UI, API and storage.
    page.set_viewport_size({"width": 1440, "height": 1000})
    page.locator("#sjNew").click()
    page.locator('[data-sj-template="research"]').click()
    page.locator("#sjDecisionFields summary").click()
    page.locator("#sjConfidence").select_option("medium")
    page.locator("#sjSave").click()
    expect(body).to_have_attribute("readonly", "")
    assert service.list_entries()["total"] == 2
    assert service.list_entries()["entries"][0]["kind"] == "research"
    page.locator("#sjSearch").fill("等待证据")
    expect(page.locator(".sj-entry")).to_have_count(1)
    page.locator("#sjSearch").fill("")
    filter_entries(page, "#sjStockFilter", "６００５", 1)
    filter_entries(page, "#sjSectorFilter", "白", 1)
    filter_entries(page, "#sjSectorFilter", "不存在的板块", 0)
    page.locator("#sjClearFilters").click()
    expect(page.locator(".sj-entry")).to_have_count(2)

    # A large scheduling-style calendar selects the journal day, independently
    # of when a price was captured. Backdating must never backdate market facts.
    page.locator("#sjStockFilter").fill("")
    page.locator("#sjCalendarView").click()
    page.locator("#sjMonthPicker").fill("2026-11")
    page.locator("#sjMonthPicker").dispatch_event("change")
    november = page.locator('.sj-calendar-day[data-date="2026-11-12"]')
    expect(november).to_be_visible()
    november.click()
    expect(page.locator("#sjJournalDate")).to_have_value("2026-11-12")
    expect(page.locator("#sjDateNotice")).to_be_visible()
    page.locator("#sjTitle").fill("补记十一月的判断")
    body.fill("补记当天的想法，今天采集的行情单独标注。 @600519")
    expect(options).to_have_count(1)
    body.press("Enter")
    expect(page.locator("#sjSnapshots")).to_contain_text("9,999.00")
    page.locator("#sjSave").click()
    expect(body).to_have_attribute("readonly", "")
    past = service.list_entries(day="2026-11-12")["entries"][0]
    assert past["journal_date"] == "2026-11-12"
    assert past["created_at"].startswith("2026-12-03")
    assert past["snapshots"][0]["captured_at"].startswith("2026-12-03")
    page.locator("#sjCalendarView").click()
    expect(november).to_contain_text("补记十一月")
    november.click()
    expect(body).to_have_value(past["body"])
    expect(page.locator(".sj-entry")).to_have_count(1)
    page.locator("#sjCalendarView").click()
    page.screenshot(path=str(out / "stock-journal-calendar.png"), full_page=True)

    # Selecting another date must not silently relabel a nonempty local draft.
    page.locator('.sj-calendar-day[data-date="2026-11-20"]').click()
    body.fill("这篇尚未保存的草稿属于十一月二十日。")
    page.locator('.sj-calendar-day[data-date="2026-11-21"]').click()
    expect(body).to_have_value("这篇尚未保存的草稿属于十一月二十日。")
    expect(page.locator("#sjJournalDate")).to_have_value("2026-11-20")
    page.locator("#sjAllDays").click()
    expect(page.locator(".sj-entry")).to_have_count(3)

    # Sector-only matches must come from preserved snapshots, even where the
    # journal body never mentioned a sector. Date changes keep active filters.
    filter_entries(page, "#sjSectorFilter", "白酒", 2)
    november.click()
    expect(page.locator("#sjSectorFilter")).to_have_value("白酒")
    expect(page.locator(".sj-entry")).to_have_count(1)
    expect(page.locator(".sj-entry")).to_contain_text("补记十一月")
    page.locator("#sjAllDays").click()
    expect(page.locator("#sjSectorFilter")).to_have_value("白酒")
    expect(page.locator(".sj-entry")).to_have_count(2)

    # Multi-term fuzzy query matches both saved sector and later review text.
    filter_entries(page, "#sjSearch", "白酒 竞争", 1)
    filter_entries(page, "#sjStockFilter", "茅", 1)
    filter_entries(page, "#sjSectorFilter", "白", 1)
    page.screenshot(path=str(out / "stock-journal-search.png"), full_page=True)
    page.locator("#sjClearFilters").click()
    expect(page.locator("#sjSearch")).to_have_value("")
    expect(page.locator("#sjStockFilter")).to_have_value("")
    expect(page.locator("#sjSectorFilter")).to_have_value("")
    expect(page.locator(".sj-entry")).to_have_count(3)
    page.locator("#sjToday").click()
    expect(page.locator("#sjCalendarGrid .sj-calendar-day")).to_have_count(42)
    # An existing nonempty draft survives month navigation and a page reload.
    page.reload(wait_until="networkidle")
    expect(body).to_have_value("这篇尚未保存的草稿属于十一月二十日。")
    expect(page.locator("#sjJournalDate")).to_have_value("2026-11-20")
    assert not errors, errors
    return {"keyboard_mentions": True, "mention_refresh_race": True, "multiple_stocks": True, "ime": True,
            "draft_recovery": True, "save_failure_retry": routes.failed_save,
            "immutable_snapshot": True, "append_review": True, "export": True,
            "xss": True, "research_template": True, "calendar": True, "backdated_snapshot_integrity": True,
            "cross_day_draft": True, "stock_sector_fuzzy_search": True,
            "search_date_combination": True, "viewport_widths": [1440, 1100, 760]}


def main():
    logging.getLogger("robyn.logger").setLevel(logging.ERROR)
    out = Path(tempfile.mkdtemp(prefix="kronos-stock-journal-browser-"))
    with offline_market_runtime() as root:
        import webui.robyn_app as module
        from data_store.connection import close_conn
        service, data = fixture_service(root)
        module.webui_core.STOCK_JOURNAL_SERVICE = service
        try:
            with TestClient(module.app) as client, sync_playwright() as p:
                routes = Routes(client)
                browser = p.chromium.launch(channel=os.getenv("KRONOS_BROWSER_CHANNEL", "chrome"), headless=True)
                context = browser.new_context(viewport={"width": 1440, "height": 1000},
                                              accept_downloads=True, service_workers="block")
                context.add_init_script("localStorage.setItem('kronos_risk_ack_v1','1')")
                context.route("**/*", routes.dispatch)
                page = context.new_page()
                try:
                    result = exercise(page, routes, service, out)
                    print(json.dumps({"passed": True, **result, "artifacts": str(out)}, ensure_ascii=False))
                except Exception:
                    page.screenshot(path=str(out / "failure.png"), full_page=True)
                    print(json.dumps({"passed": False, "artifacts": str(out)}, ensure_ascii=False))
                    raise
                finally:
                    context.close()
                    browser.close()
        finally:
            data.close()
            close_conn()


if __name__ == "__main__":
    main()
