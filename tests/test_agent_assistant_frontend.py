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


def assistant_page(browser, page_body=""):
    page = browser.new_page(viewport={"width": 1100, "height": 800})
    panel = (ROOT / "webui/templates/agent_assistant_panel.html").read_text(encoding="utf-8")
    styles = (ROOT / "webui/static/lumo_agent_assistant.css").read_text(encoding="utf-8")
    script = (ROOT / "webui/static/lumo_agent_assistant.js").read_text(encoding="utf-8")
    page.set_content(
        "<!doctype html><html><body data-page='features'>"
        "<nav><a data-agent-menu='market_health' data-agent-title='大盘体检' "
        "style='position:absolute;left:20px;top:20px;width:220px;height:52px'>大盘体检</a></nav>"
        f"{page_body}{panel}</body></html>"
    )
    page.add_style_tag(content=styles)
    page.add_script_tag(content=script)
    return page


def test_menu_hover_and_pet_position_show_context_and_suggested_question(browser):
    page = assistant_page(browser)
    menu = page.locator("[data-agent-menu='market_health']")
    bounds = menu.bounding_box()
    assert bounds
    menu_x = bounds["x"] + bounds["width"] / 2
    menu_y = bounds["y"] + bounds["height"] / 2

    page.mouse.move(menu_x, menu_y)
    assert page.locator("#lumoAgentContext").inner_text() == "当前优先 · 大盘体检"
    assert page.locator("#lumoAgentPetHint").inner_text() == "大盘体检"

    page.mouse.move(700, 500)
    assert page.locator("#lumoAgentContext").inner_text() == "全局模式 · 全部已接入数据集"

    toggle = page.locator("#lumoAgentToggle")
    pet = toggle.bounding_box()
    assert pet
    page.mouse.move(pet["x"] + pet["width"] / 2, pet["y"] + pet["height"] / 2)
    page.mouse.down()
    page.mouse.move(menu_x, menu_y, steps=12)
    page.mouse.up()

    assert page.locator("#lumoAgentContext").inner_text() == "当前优先 · 大盘体检"
    assert page.locator("#lumoAgentToggle .lumo-agent-pet-orbit").evaluate(
        "element => getComputedStyle(element).animationName"
    ) != "none"

    toggle.click()
    suggestion = page.locator("#lumoAgentSuggestion")
    assert suggestion.is_visible()
    suggestion.click()
    assert "大盘体检" in page.locator("#lumoAgentQuestion").input_value()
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
