"""A股回报与资金成本：真实离线接口、切换、交叉定位、缺口和窄屏验收。"""
from copy import deepcopy
import json
from pathlib import Path
import re
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect

from market_browser_harness import HEALTH, URL, market_page
from analysis.market_return_cost import build_return_cost


# 冷查询在同步离线路由中计算；断言预算与页面操作预算保持一致。
expect.set_options(timeout=30000)

MACRO = HEALTH + "/macro"
QUERY = "**/api/market-health/macro?*"


with market_page() as (page, read, out):
    page.set_default_timeout(30000)
    page.emulate_media(reduced_motion="reduce")
    page.clock.install()
    report = read(MACRO)
    errors, queries = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: queries.append(request.url)
            if urlsplit(request.url).path == MACRO else None)
    page.goto(URL + "/desktop/market_health?section=macro", wait_until="domcontentloaded")
    if page.locator("#riskDisclaimerModal").is_visible():
        page.locator("#riskDisclaimerAckBtn").click()
    expect(page.locator("#mmQueryButton")).to_be_enabled()
    expect(page.locator("#mmReturnCostContext")).to_contain_text("沪深300")
    expect(page.locator("#mmReturnCostEquity")).to_have_value("csi300")
    expect(page.locator("#mmReturnCostView")).to_have_value("yield")
    expect(page.locator("#mmReturnCostRange")).to_have_value("5")
    expect(page.locator("#mmReturnCostPlot svg")).to_have_count(1)
    expect(page.locator("#mmReturnCostSpreadPlot svg")).to_have_count(1)
    expect(page.locator("#mmReturnCostStats")).to_contain_text(report["return_cost"]["latest_date"])
    assert page.locator("#mmReturnCostEvents [data-mm-return-date]").count() == 0

    # 本地显示选项不请求API，不改变固定五年历史分位。
    before = len(queries)
    stats = page.locator("#mmReturnCostStats").inner_text()
    page.locator("#mmReturnCostRange").select_option("all")
    page.locator("#mmReturnCostView").select_option("price")
    expect(page.locator("#mmReturnCostPlot")).to_contain_text("参考")
    assert page.locator("#mmReturnCostStats").inner_text() == stats
    assert len(queries) == before
    page.locator("#mmReturnCostView").select_option("yield")

    # 指数切换读回真实接口，圈选来自真实事件，不固定制造五个圈。
    chinext = read(MACRO + "?equity=chinext")
    page.locator("#mmReturnCostEquity").select_option("chinext")
    expect(page.locator("#mmReturnCostContext")).to_contain_text("创业板指")
    expect(page.locator("#mmQueryButton")).to_be_enabled()
    expect(page.locator("#mmEquity")).to_have_value("chinext")
    expect(page.locator("#mmReturnCostRange")).to_have_value("all")
    dates = [row["date"] for row in chinext["return_cost"]["events"]]
    assert dates
    for date in dates:
        assert page.locator(f'#mmReturnCostEvents [data-mm-return-date="{date}"]').count() == 1
    page.locator(f'#mmReturnCostEvents [data-mm-return-date="{dates[-1]}"]').click()
    expect(page.locator("#mmReturnCostDetail")).to_contain_text(dates[-1])

    # 未应用的其他研究草稿不能混入区块切换的请求。
    applied_factor = parse_qs(urlsplit(queries[-1]).query)["factor"][0]
    page.locator("#mmFactor").select_option("gold")
    page.locator("#mmReturnCostEquity").select_option("csi500")
    expect(page.locator("#mmReturnCostContext")).to_contain_text("中证500")
    expect(page.locator("#mmQueryButton")).to_be_enabled()
    assert parse_qs(urlsplit(queries[-1]).query)["factor"] == [applied_factor]

    # 失败必须保留已应用指数和旧图，而不是给旧图换新标题。
    old_stats = page.locator("#mmReturnCostStats").inner_text()
    page.route(QUERY, lambda route: route.fulfill(status=503, json={"error": "模型切换验收失败"}))
    page.locator("#mmReturnCostEquity").select_option("shcomp")
    expect(page.locator("#mmError")).to_contain_text("模型切换验收失败")
    expect(page.locator("#mmReturnCostContext")).to_contain_text("中证500")
    expect(page.locator("#mmReturnCostEquity")).to_have_value("csi500")
    assert page.locator("#mmReturnCostStats").inner_text() == old_stats
    page.unroute(QUERY)

    # 真实导出包含所显示模型的日期、原始数据和口径。
    with page.expect_download() as download:
        page.locator("#mmExport").click()
    exported = json.loads(Path(download.value.path()).read_text())
    assert exported["return_cost"]["equity"] == "csi500"
    assert exported["return_cost"]["events"]
    assert exported["return_cost"]["sources"]

    # 合成边界只测试布局/交互，通过正式数学模块计算，禁止连接真实行情。
    fixture = deepcopy(read(MACRO + "?equity=csi500"))
    dates = [f"2026-01-{day:02}" for day in (5, 6, 7, 8, 9, 12, 13)]
    prices = [{"date": date, "value": 1000 + i * 10} for i, date in enumerate(dates)]
    pe = [{"date": date, "pe_ttm": multiple} for date, multiple in zip(dates, (100, 25, 50, 100, 25, 25, 25))]
    bonds = [{"date": date, "value": 2} for date in dates]
    pe.pop(3)  # 缺失交易日后不能从前一有效点跳接，不能补造穿越。
    model = build_return_cost(prices, pe, bonds, fixture["as_of"], sessions=dates)
    fixture["return_cost"] = {**model, "equity": "csi500", "equity_name": "中证500"}
    page.route(QUERY, lambda route: route.fulfill(json=fixture))
    page.locator("#mmQueryButton").click()
    expect(page.locator("#mmQueryButton")).to_be_enabled()
    expect(page.locator("#mmReturnCostEvents [data-mm-return-date]")).to_have_count(len(model["events"]))
    assert len(model["events"]) == 1
    assert not re.search(r"NaN|Infinity|undefined", page.locator("#mmReturnCost").inner_html())
    page.locator(f'#mmReturnCostEvents [data-mm-return-date="{dates[1]}"]').focus()
    page.keyboard.press("Enter")
    expect(page.locator("#mmReturnCostDetail")).to_contain_text(dates[1])
    expect(page.locator("#mmReturnCostPlot")).to_be_focused()
    for key, date in (("ArrowRight", dates[2]), ("Home", dates[0]), ("End", dates[-1])):
        page.keyboard.press(key)
        expect(page.locator("#mmReturnCostDetail")).to_contain_text(date)
    for plot in ("mmReturnCostPlot", "mmReturnCostSpreadPlot"):
        page.locator(f'#{plot} [data-mh-chart-date="{dates[2]}"]').hover()
        expect(page.locator("#mmReturnCostDetail")).to_contain_text(dates[2])

    # 大屏与窄屏的控件及模型区不能撑出页面；事件表可自行横向滚动。
    for width in (1440, 768, 390):
        page.set_viewport_size({"width": width, "height": 1000})
        page.locator('#mmNav [data-mm-jump="mmReturnCost"]').click()
        expect(page.locator("#mmReturnCost")).to_be_in_viewport()
        bounds = page.locator("#mmReturnCost").bounding_box()
        assert bounds["x"] >= -1 and bounds["x"] + bounds["width"] <= width + 1, bounds
        for selector in ("#mmReturnCostEquity", "#mmReturnCostRange", "#mmReturnCostView"):
            control = page.locator(selector).bounding_box()
            assert control["x"] >= bounds["x"] - 1
            assert control["x"] + control["width"] <= bounds["x"] + bounds["width"] + 1
    page.set_viewport_size({"width": 1440, "height": 1000})

    # 单点仍可查看，零利率不伪造点位参考值。
    single = build_return_cost(prices[:1], pe[:1], [{"date": dates[0], "value": 0}], fixture["as_of"], sessions=dates[:1])
    fixture["return_cost"] = {**single, "equity": "csi500", "equity_name": "中证500"}
    page.locator("#mmQueryButton").click()
    expect(page.locator("#mmQueryButton")).to_be_enabled()
    expect(page.locator("#mmReturnCostPlot svg")).to_have_count(1)
    page.locator("#mmReturnCostView").select_option("price")
    assert not re.search(r"NaN|Infinity|undefined", page.locator("#mmReturnCost").inner_html())

    # 全缺失及旧服务响应缺字段均应有明确空态。
    fixture["return_cost"] = {**build_return_cost([], [], [], fixture["as_of"]),
                              "equity": "csi500", "equity_name": "中证500"}
    page.locator("#mmQueryButton").click()
    expect(page.locator("#mmQueryButton")).to_be_enabled()
    expect(page.locator("#mmReturnCost")).to_contain_text(re.compile("不足|暂无|缺|未取得"))
    del fixture["return_cost"]
    page.locator("#mmQueryButton").click()
    expect(page.locator("#mmQueryButton")).to_be_enabled()
    assert not re.search(r"NaN|Infinity|undefined", page.locator("#mmReturnCost").inner_html())
    page.unroute(QUERY)

    # 保存真实历史的验收截图供人工审阅。
    page.locator("#mmReturnCostEquity").select_option("chinext")
    expect(page.locator("#mmReturnCostContext")).to_contain_text("创业板指")
    expect(page.locator("#mmQueryButton")).to_be_enabled()
    page.locator("#mmReturnCostView").select_option("yield")
    page.locator("#mmReturnCostRange").select_option("5")
    page.locator("#mmReturnCost").screenshot(path="/private/tmp/kronos-return-cost-desktop.png")
    page.set_viewport_size({"width": 390, "height": 1000})
    page.locator("#mmReturnCost").screenshot(path="/private/tmp/kronos-return-cost-mobile.png")
    assert not errors, errors
    print("A股回报与资金成本浏览器验收通过：切换、交叉、导出、缺失、单点及窄屏。")
