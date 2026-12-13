from pathlib import Path
import base64

import pytest
from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        try:
            instance = playwright.chromium.launch(headless=True)
        except Exception:
            instance = playwright.chromium.launch(headless=True, channel="chrome")
        yield instance
        instance.close()


def assistant_page(
    browser,
    page_body="",
    page_name="market_health",
    menu_html=(
        "<a data-agent-menu='market_health' data-agent-title='大盘体检' "
        "style='position:absolute;left:20px;top:20px;width:220px;height:52px'>大盘体检</a>"
        "<a data-agent-menu='growth_research' data-agent-title='成长研究'>成长研究</a>"
    ),
):
    page = browser.new_page(viewport={"width": 1100, "height": 800})
    panel = (ROOT / "webui/templates/agent_assistant_panel.html").read_text(encoding="utf-8")
    styles = (ROOT / "webui/static/lumo_agent_assistant.css").read_text(encoding="utf-8")
    script = (ROOT / "webui/static/lumo_agent_assistant.js").read_text(encoding="utf-8")
    page.set_content(
        f"<!doctype html><html><body data-page='{page_name}'>"
        f"<nav>{menu_html}</nav>"
        f"{page_body}{panel}</body></html>"
    )
    page.add_style_tag(content=styles)
    page.add_script_tag(content=script)
    return page


def test_scope_selector_keeps_menu_context_independent_of_pointer_and_pet_position(browser):
    page = assistant_page(browser)
    menu = page.locator("[data-agent-menu='market_health']")
    bounds = menu.bounding_box()
    assert bounds
    menu_x = bounds["x"] + bounds["width"] / 2
    menu_y = bounds["y"] + bounds["height"] / 2

    page.mouse.move(menu_x, menu_y)
    scope = page.locator("#lumoAgentScope")
    assert scope.input_value() == "auto"
    assert scope.locator("option").all_text_contents() == ["跟随页面 · 大盘体检", "全部已接入数据集", "大盘体检", "成长研究"]
    assert page.locator(".lumo-agent-pet-label, .lumo-agent-pet-hint").count() == 0

    page.locator("#lumoAgentToggle").click()
    scope.select_option("page:market_health")
    assert scope.input_value() == "page:market_health"
    assert "大盘体检" in page.locator("#lumoAgentQuestion").get_attribute("placeholder")

    page.mouse.move(700, 500)
    assert scope.input_value() == "page:market_health"

    toggle = page.locator("#lumoAgentToggle")
    pet = toggle.bounding_box()
    assert pet
    page.mouse.move(pet["x"] + pet["width"] / 2, pet["y"] + pet["height"] / 2)
    page.mouse.down()
    page.mouse.move(menu_x, menu_y, steps=12)
    page.mouse.up()

    assert scope.input_value() == "page:market_health"
    assert page.locator("#lumoAgentToggle .lumo-agent-pet-orbit").evaluate(
        "element => getComputedStyle(element).animationName"
    ) != "none"

    suggestion = page.locator("#lumoAgentSuggestion")
    assert suggestion.is_visible()
    suggestion.click()
    assert "大盘体检" in page.locator("#lumoAgentQuestion").input_value()
    page.close()


def test_scope_selector_includes_short_term_panels_and_stays_selected_on_overlay_changes(browser):
    page = assistant_page(
        browser,
        page_name="short_term",
        menu_html="",
        page_body=(
            "<section class='st-sector-panel' style='height:40px'></section>"
            "<section class='st-stock-panel' style='height:40px'></section>"
            "<section class='st-news-panel' style='height:40px'></section>"
            "<dialog id='stDrawer'></dialog>"
        ),
    )
    page.locator("#lumoAgentToggle").click()
    scope = page.locator("#lumoAgentScope")
    options = scope.locator("option")
    values = options.evaluate_all("items => items.map(item => item.value)")
    labels = options.all_text_contents()
    assert values == [
        "auto", "all", "page:short_term", "area:short_term:sector_radar",
        "area:short_term:stock_alerts", "area:short_term:news",
    ]
    assert labels == ["跟随页面 · 短线作战大屏", "全部已接入数据集", "短线作战大屏", "板块异动雷达", "个股异动", "市场快讯流"]

    scope.select_option("area:short_term:sector_radar")
    assert "板块异动雷达" in page.locator("#lumoAgentQuestion").get_attribute("placeholder")
    page.locator(".st-stock-panel").hover()
    assert scope.input_value() == "area:short_term:sector_radar"

    page.locator("#stDrawer").evaluate("element => { element.dataset.agentArea = 'sector_detail'; element.dataset.agentAreaTitle = '板块档案'; }")
    page.wait_for_function("document.querySelector('#lumoAgentScope option[value=\"area:short_term:sector_detail\"]')")
    assert scope.input_value() == "area:short_term:sector_radar"
    page.close()


def test_scope_selector_does_not_change_when_stock_modal_opens(browser):
    page = assistant_page(
        browser,
        page_body=(
            "<div id='stockContextModal' hidden>"
            "<div class='modal-shell' data-agent-area='stock_context' "
            "data-agent-area-title='个股工作台'></div></div>"
        ),
    )
    page.locator("#lumoAgentToggle").click()
    scope = page.locator("#lumoAgentScope")
    scope.select_option("page:growth_research")
    page.locator("#stockContextModal").evaluate("element => { element.hidden = false; }")
    assert scope.input_value() == "page:growth_research"
    assert scope.locator("option[value='area:market_health:stock_context']").count() == 1
    page.close()


def test_pet_follows_selected_stock_and_reads_only_the_active_pane(browser):
    page = assistant_page(browser, page_body="""
      <main class="content">底层页面旧内容</main>
      <div id="stockContextModal" hidden data-agent-code="600519">
        <div data-agent-area="stock_context" data-agent-area-title="个股工作台">
          <button data-suite-tab="overview" aria-selected="true">综合总览</button>
          <button data-suite-tab="risk_control" aria-selected="false">操盘风控</button>
          <div data-suite-pane="overview">总览原内容</div>
          <div data-suite-pane="risk_control" class="hidden">风险指标 42<input value="不可见值"></div>
        </div>
      </div>""")
    page.evaluate("""() => {
      const modal = document.getElementById("stockContextModal");
      modal.hidden = false;
      modal.addEventListener('click', e => {
        modal.querySelectorAll('button').forEach(b => b.setAttribute('aria-selected', b === e.target));
        modal.querySelectorAll('[data-suite-pane]').forEach(p => p.classList.toggle('hidden', p.dataset.suitePane !== e.target.dataset.suiteTab));
      });
      window.fetch = async (_, opts) => {
        window.sent = JSON.parse(opts.body);
        return {ok:true,json:async () => ({success:true, answer:'样本回答'})};
      };
    }""")
    page.locator("#lumoAgentToggle").click()
    page.locator("#lumoAgentShortcuts").get_by_text("操盘风控").click()
    page.locator("#lumoAgentQuestion").fill("解释当前页面")
    page.locator("#lumoAgentSubmit").click()
    request = page.evaluate("window.sent")
    assert request["area"] == "stock_context"
    assert request["filters"]["code"] == "600519"
    assert request["filters"]["section"] == "risk_control"
    assert request["display"] == "风险指标 42"
    page.locator("#stockContextModal").evaluate("m => m.dataset.agentCode='000001'")
    assert "000001" in page.locator("#lumoAgentQuestion").get_attribute("placeholder")
    assert page.locator(".lumo-agent-message").count() == 0
    page.locator("#stockContextModal").evaluate("m => m.hidden=true")
    assert "大盘体检" in page.locator("#lumoAgentQuestion").get_attribute("placeholder")
    page.close()


def test_pet_pinned_scope_excludes_other_page_and_configuration_text(browser):
    page = assistant_page(browser, page_name="settings", page_body='<main class="content">配置中的敏感文本</main>')
    page.evaluate("""() => {
      window.sent = [];
      window.fetch = async (_, opts) => {
        window.sent.push(JSON.parse(opts.body));
        return {ok:true,json:async () => ({success:true, answer:"已查询"})};
      };
    }""")
    page.locator("#lumoAgentToggle").click()
    for scope in ["auto", "page:growth_research", "all"]:
        page.locator("#lumoAgentScope").select_option(scope)
        page.locator("#lumoAgentQuestion").fill("查询")
        page.locator("#lumoAgentSubmit").click()
    assert [r["display"] for r in page.evaluate("window.sent")] == ["", "", ""]
    page.close()


def test_long_answer_stays_inside_scrollable_message_area(browser):
    page = assistant_page(browser)
    long_answer = "市场宽度已返回。" + "\n" + ("查询结果按日期与来源分别说明。" * 80)
    page.locator("#lumoAgentMessages").evaluate("""(element, answer) => {
      const article = document.createElement('article');
      article.className = 'lumo-agent-message assistant';
      article.textContent = answer;
      element.replaceChildren(article);
    }""", long_answer)
    page.locator("#lumoAgentToggle").click()

    scope = page.locator("#lumoAgentScope").bounding_box()
    messages = page.locator("#lumoAgentMessages").bounding_box()
    form = page.locator("#lumoAgentForm").bounding_box()
    assert scope and messages and form
    assert messages["y"] >= scope["y"] + scope["height"]
    assert messages["y"] + messages["height"] <= form["y"]
    assert page.locator("#lumoAgentMessages").evaluate(
        "element => element.scrollHeight > element.clientHeight"
    )
    page.close()


def test_old_history_with_raw_reasoning_is_not_restored(browser):
    page = browser.new_page(viewport={"width": 1100, "height": 800})
    panel = (ROOT / "webui/templates/agent_assistant_panel.html").read_text(encoding="utf-8")
    styles = (ROOT / "webui/static/lumo_agent_assistant.css").read_text(encoding="utf-8")
    script = (ROOT / "webui/static/lumo_agent_assistant.js").read_text(encoding="utf-8")
    page.route("https://assistant.test/**", lambda route: route.fulfill(
        status=200,
        content_type="text/html",
        body=f"<!doctype html><html><body data-page='features'>{panel}</body></html>",
    ))
    page.goto("https://assistant.test/")
    page.evaluate("""() => sessionStorage.setItem(
      'lumo-agent-history:v2:all',
      JSON.stringify([{role: 'assistant', content: '内部推演：amount 为 null。'}])
    )""")
    page.add_style_tag(content=styles)
    page.add_script_tag(content=script)

    assert page.locator("#lumoAgentMessages .lumo-agent-message.assistant").count() == 0
    assert page.locator(".lumo-agent-welcome").count() == 1
    page.close()


def test_desktop_sidebar_menu_shrinks_and_scrolls_on_short_screens(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 420})
    stylesheet = (ROOT / "webui/static/lumo_desktop.css").read_text(encoding="utf-8")
    links = "".join(f"<a href='#'>菜单项 {index}</a>" for index in range(12))
    page.set_content(
        "<!doctype html><html><body style='padding:0'>"
        "<div class='app-shell'><aside class='sidebar'>"
        "<div class='brand'><h1 class='brand-title'>Lumo Trade</h1>"
        "<p class='brand-note'>智能投研控制台</p></div>"
        f"<nav class='nav'><a class='market-cloud-menu' href='#'>大盘云图</a>{links}</nav>"
        "<div class='sidebar-foot'>市场分析 · 报告 · 配置</div>"
        "</aside><main class='content'></main></div></body></html>"
    )
    page.add_style_tag(content=stylesheet)

    nav = page.locator(".sidebar .nav")
    assert nav.evaluate("element => element.scrollHeight > element.clientHeight")
    assert nav.evaluate("element => getComputedStyle(element).overflowY") == "auto"
    assert nav.locator("a").nth(1).evaluate("element => element.getBoundingClientRect().height") < 40
    assert nav.locator(".market-cloud-menu").evaluate(
        "element => element.getBoundingClientRect().height"
    ) < 132

    nav.evaluate("element => { element.scrollTop = element.scrollHeight; }")
    last_link = nav.locator("a").last.bounding_box()
    nav_bounds = nav.bounding_box()
    footer = page.locator(".sidebar-foot").bounding_box()
    assert last_link and nav_bounds and footer
    assert last_link["y"] + last_link["height"] <= nav_bounds["y"] + nav_bounds["height"] + 1
    assert footer["y"] + footer["height"] <= 420
    page.close()


def test_query_sends_visible_page_metrics_as_context(browser):
    page = assistant_page(
        browser,
        page_body=(
            "<main class='content'><style>.offscreen-data{display:none}</style>"
            "<h1>大盘体检</h1><section>市场温度 47/100\n判断 中性</section>"
            "<section class='offscreen-data'>隐藏的旧指标</section></main>"
        ),
    )

    page.evaluate("""() => {
      window.fetch = async (_url, options) => {
        window.agentRequest = JSON.parse(options.body);
        return {
          ok: true,
          json: async () => ({
            success: true,
            answer: '页面市场温度为47分，处于中性区间。',
            evidence: [{
              label: '查询指数日线', status: 'ok', data_nature: 'historical_snapshot',
              as_of: {date: '2026-06-02'}, source: 'market_daily', coverage: {rows: 4},
              limitations: []
            }]
          })
        };
      };
    }""")
    page.locator("#lumoAgentToggle").click()
    page.locator("#lumoAgentScope").select_option("page:market_health")
    page.locator("#lumoAgentQuestion").fill("结合页面数据说明当前市场状态")
    page.locator("#lumoAgentSubmit").click()
    page.get_by_text("页面市场温度为47分，处于中性区间。", exact=True).wait_for()

    request = page.evaluate("window.agentRequest")
    assert "市场温度 47/100" in request["display"]
    assert "判断 中性" in request["display"]
    assert "隐藏的旧指标" not in request["display"]
    evidence = page.locator(".lumo-agent-evidence").inner_text()
    assert "指数日线历史快照" in evidence
    assert "market_daily" not in evidence
    assert '"rows":4' not in evidence
    page.close()


def test_desktop_blob_download_is_forwarded_to_native_save_dialog(browser):
    page = browser.new_page()
    script = (ROOT / "webui/static/lumo_downloads.js").read_text(encoding="utf-8")
    page.set_content("<!doctype html><html><body data-desktop-mode='1'></body></html>")
    page.evaluate("""() => {
      window.__TAURI__ = {core: {invoke: async (command, args) => {
        (window.savedExports ||= []).push({command, args});
        return true;
      }}};
    }""")
    page.add_script_tag(content=script)
    page.evaluate("""() => {
      const exports = [
        ['筛选结果.csv', '代码,名称\\n600519,贵州茅台', 'text/csv'],
        ['研究报告.json', '{"as_of":"2026-12-11"}', 'application/json'],
        ['数据库备份.db', new Uint8Array([0, 1, 255, 42]), 'application/octet-stream'],
      ];
      exports.forEach(([filename, contents, type]) => {
        const anchor = document.createElement('a');
        anchor.download = filename;
        anchor.href = URL.createObjectURL(new Blob([contents], {type}));
        anchor.click();
      });
    }""")

    page.wait_for_function("window.savedExports && window.savedExports.length === 3")
    saved_exports = page.evaluate("window.savedExports")
    assert [item["command"] for item in saved_exports] == ["save_export"] * 3
    assert [item["args"]["filename"] for item in saved_exports] == [
        "筛选结果.csv", "研究报告.json", "数据库备份.db",
    ]
    csv_bytes = base64.b64decode(saved_exports[0]["args"]["contentsBase64"])
    database_bytes = base64.b64decode(saved_exports[2]["args"]["contentsBase64"])
    assert "600519,贵州茅台" in csv_bytes.decode("utf-8")
    assert database_bytes == bytes([0, 1, 255, 42])

    desktop = (ROOT / "webui/templates/desktop.html").read_text(encoding="utf-8")
    short_term = (ROOT / "webui/templates/short_term_screen.html").read_text(encoding="utf-8")
    desktop_app = (ROOT / "webui/static/lumo_desktop_app.js").read_text(encoding="utf-8")
    assert "/static/lumo_downloads.js" in desktop
    assert "/static/lumo_downloads.js" in short_term
    assert "window.LumoDownloads.downloadBlob(blob,filename)" in desktop_app
    page.close()


def test_desktop_server_download_link_is_forwarded_to_native_save_dialog(browser):
    page = browser.new_page()

    def handle_download_request(route):
        if route.request.url.endswith("/api/export.csv"):
            route.fulfill(status=200, content_type="text/csv", body="代码,名称\n600519,贵州茅台")
        else:
            route.fulfill(status=200, content_type="text/html", body="<!doctype html><html><body data-desktop-mode='1'></body></html>")

    page.route("https://downloads.example/**", handle_download_request)
    page.goto("https://downloads.example/")
    page.evaluate("""() => {
      window.__TAURI__ = {core: {invoke: async (command, args) => {
        (window.savedExports ||= []).push({command, args});
        return true;
      }}};
    }""")
    script = (ROOT / "webui/static/lumo_downloads.js").read_text(encoding="utf-8")
    page.add_script_tag(content=script)
    page.evaluate("""() => {
      const anchor = document.createElement('a');
      anchor.href = '/api/export.csv';
      anchor.download = '筛选结果.csv';
      document.body.append(anchor);
      anchor.click();
    }""")

    page.wait_for_function("window.savedExports && window.savedExports.length === 1")
    saved_export = page.evaluate("window.savedExports[0]")
    assert saved_export["args"]["filename"] == "筛选结果.csv"
    exported_bytes = base64.b64decode(saved_export["args"]["contentsBase64"])
    assert "600519,贵州茅台" in exported_bytes.decode("utf-8")
    page.close()
