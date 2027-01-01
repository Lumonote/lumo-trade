"""组合研究的离线浏览器验收。真实页面和本机接口，仅使用临时市场。"""
import datetime as dt
import logging
import os
from pathlib import Path
import sys
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright
from robyn.testing import TestClient

from market_test_sandbox import offline_market_runtime
from screener_research_fixture import seed_market

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
ORIGIN = 'http://kronos.test'
PAGE = '/desktop/screener'
API = '/api/screener/research'


def exercise(page, calls, screenshot):
    el = page.locator
    errors = []
    page.on('pageerror', lambda err: errors.append(str(err)))
    page.set_default_timeout(20000)
    page.goto(ORIGIN+PAGE)
    if el('#riskDisclaimerModal').is_visible():
        el('#riskDisclaimerAckBtn').click()
    expect(el('#scrResearch')).to_have_count(0)
    expect(el('#scrRunBtn')).to_be_visible()
    assert not calls
    el('nav a[href="/desktop/portfolio"]').click()
    expect(el('nav a.active')).to_have_text('投资组合')
    expect(el('#scrToPortfolio')).to_have_count(0)
    expect(el('[data-plan]')).to_have_count(12)
    expect(el('#srExecution')).to_have_value('realistic')
    page.set_viewport_size({'width':1100, 'height':720})
    expect(el('nav a.active')).to_be_in_viewport(ratio=1)
    page.set_viewport_size({'width':1440, 'height':1000})
    expect(el('[data-plan=mix]')).to_have_attribute('aria-pressed','true')
    expect(el('#scrStreakDays')).to_have_value('2')
    expect(el('#srSector')).to_have_value('hot')
    el('#srWeight').fill('65')
    el('[data-leg="1"]').click()
    expect(el('#srHold')).to_have_value('5')
    expect(el('#srSector')).to_have_value('peers')
    expect(el('[data-leg="1"]')).to_contain_text('35%')
    expect(el('[data-preset=yang_through]')).to_have_attribute('aria-pressed','true')
    el('#srSave').click()
    el('#srName').fill('分配测试')
    el('#srConfirm').click()
    expect(el('[data-plan][aria-pressed=true]')).to_have_text('分配测试')
    page.reload()
    expect(el('#srWeight')).to_have_value('65')
    el('#srWeight').fill('60')
    el('#srUpdate').click()
    el('#srConfirm').click()
    expect(el('#srDialog')).not_to_be_visible()
    page.reload()
    expect(el('#srWeight')).to_have_value('60')
    el('#srHistory').click()
    expect(el('#srVersions [data-version]')).to_have_count(2)
    el('#srVersions [data-version]').last.click()
    expect(el('#srWeight')).to_have_value('65')
    expect(el('#srState')).to_contain_text('未保存')
    page.reload()
    expect(el('#srWeight')).to_have_value('60')
    el('#srManage').click()
    el('#srName').fill('副本')
    el('#srCopy').click()
    expect(el('[data-plan]')).to_have_count(14)
    el('#srManage').click()
    el('#srDelete').click()
    el('#srDelete').click()
    expect(el('[data-plan]')).to_have_count(13)
    for name in ('golden','reversal','inflow','trend','mix','flow'):
        el('[data-plan='+name+']').click()
    expect(el('#srBusy')).to_be_hidden()
    expect(el('#srState')).to_contain_text('命中 64 只')
    expect(el('#scrResultTable')).to_contain_text('资金持续流入')
    expect(el('#scrResultTable')).not_to_contain_text('强势反转')
    check_realistic(page, screenshot)
    el('#srExecution').select_option('legacy')
    el('#srSelect').click()
    expect(el('#srState')).to_contain_text('命中 64 只')
    el('.sr-win').first.click()
    expect(el('#srContent svg')).to_be_visible()
    expect(el('#srScope')).to_contain_text('64 只股票')
    expect(el('.sr-win').first).to_have_text('100.00%')
    el('[data-view=months]').click()
    expect(el('#srContent')).to_contain_text('2026-02')
    el('[data-view=periods]').click()
    expect(el('#srContent tbody tr')).to_have_count(5)
    el('[data-view=trades]').click()
    expect(el('#srContent tbody tr')).to_have_count(50)
    el('#srNext').click()
    expect(el('.sr-pages')).to_contain_text('51 –')
    el('.sr-win').first.click()
    expect(el('[data-view=trades]')).to_have_attribute('aria-pressed','true')
    expect(el('#srContent tbody tr')).to_have_count(50)
    el('#srHold').select_option('2')
    expect(el('#srReport')).to_be_hidden()
    expect(el('.sr-win')).to_have_count(0)
    el('#srRestore').click()
    expect(el('#srHold')).to_have_value('3')
    expect(el('[data-plan=flow]')).to_have_attribute('aria-pressed','true')
    expect(el('#srContent svg')).to_be_visible()
    el('#srCost').fill('0.40')
    expect(el('#srReport')).to_be_hidden()
    el('#srCalculate').click()
    el('#srCancel').click()
    expect(el('#srBusy')).to_be_hidden()
    expect(el('#srState')).to_have_text('已取消')
    el('[data-plan=""]').click()
    el('[data-preset=ma_trend]').click()
    el('#scrRunBtn').click()
    expect(el('#srState')).to_contain_text('命中 64 只')
    assert any(call['action']=='cancel' for call in calls)
    assert calls[-1]['action']=='status'
    assert not el('#srError').is_visible(), el('#srError').inner_text()
    el('nav a[href="/desktop/screener"]').click()
    expect(el('#scrResearch')).to_have_count(0)
    expect(el('#srRunBelow')).to_have_count(0)
    check_custom_plan(page)
    assert not errors, errors


def check_realistic(page, screenshot):
    el = page.locator
    el('#srLimits summary').click()
    el('[data-policy=daily_limit]').fill('3')
    el('[data-policy=stock_cap]').fill('15')
    el('[data-policy=allocation]').select_option('risk')
    el('#srLimits summary').click()
    el('#srCalculate').click()
    expect(el('#srCompare')).to_contain_text('新版减旧版')
    expect(el('#srContent svg')).to_be_visible()
    expect(el('#srContent [data-curve=legacy]')).to_be_visible()
    el('[data-curve=legacy]').click()
    expect(el('#srContent [data-line=legacy]')).to_be_hidden()
    if screenshot:
        el('#scrResearch').screenshot(path=screenshot)
    for view, text in [('attribution', '组合收益贡献'), ('positions', '模拟调仓'), ('rolling', '滚动表现'), ('stress','本金敏感性')]:
        el('[data-view='+view+']').click()
        expect(el('#srContent')).to_contain_text(text)
        if view == 'positions':
            expect(el('#srContent')).to_contain_text('目标仓位')
        if view == 'rolling':
            el('[data-window="120"]').click()
            expect(el('#srContent')).to_contain_text('不足 120 个交易日')
    el('[data-view=trades]').click()
    expect(el('#srContent')).to_contain_text('退出原因')
    el('#srObjective').select_option('drawdown')
    el('#srOptimize').click()
    expect(el('#srContent')).to_contain_text('低回撤')
    expect(el('#srContent')).to_contain_text('未通过验证')
    expect(el('.sr-matrix-cell')).to_have_count(12)
    el('.sr-matrix-cell').first.focus()
    expect(el('#srSensitivityInfo')).to_contain_text('最大回撤')
    page.set_viewport_size({'width':390,'height':844})
    el('#srLimits summary').click()
    expect(el('[data-policy=atr_stop]')).to_be_visible()
    assert el('#scrResearch').evaluate('(el)=>el.scrollWidth <= el.clientWidth + 1')
    if screenshot:
        el('#scrResearch').screenshot(path=screenshot+'.narrow.png')
    page.set_viewport_size({'width':1440,'height':1000})
    el('#srTrial').click()
    expect(el('#srState')).to_contain_text('草稿')
    expect(el('#srReport')).to_be_hidden()
    el('[data-plan=adaptive]').click()
    expect(el('#srLegs button')).to_have_count(6)
    expect(el('[data-policy=allocation]')).to_have_value('dynamic')
    el('#srRemoveLeg').click()
    expect(el('#srLegs button')).to_have_count(5)
    el('#srAddLeg').select_option('low_vol')
    expect(el('#srStyle')).to_have_value('low_vol')
    el('#srEqual').click()
    el('#srCalculate').click()
    expect(el('#srCompare')).to_be_visible()
    el('[data-chart=legs]').click()
    expect(el('#srContent [data-curve]')).to_have_count(7)
    expect(el('#srContent')).to_contain_text('贡献之和为组合收益')
    el('[data-view=rolling]').click()
    expect(el('#srContent')).to_contain_text('日收益贡献相关性')
    el('[data-view=stress]').click()
    expect(el('#srContent')).to_contain_text('分配方式敏感性')
    el('[data-plan=flow]').click()


def check_custom_plan(page):
    el = page.locator
    el('[data-preset=vol_shrink]').click()
    el('#scrShrinkRatio').fill('0.45')
    el('#scrToPortfolio').click()
    expect(el('#srState')).to_contain_text('已带入选股条件')
    expect(el('#scrShrinkRatio')).to_have_value('0.45')
    el('#srAddLeg').select_option('flow')
    expect(el('#srLegName')).to_have_value('资金持续流入')
    el('#srLegName').fill('资金信号')
    el('#srHold').select_option('5')
    el('#srWeight').fill('35')
    el('[data-leg="0"]').click()
    expect(el('#scrShrinkRatio')).to_have_value('0.45')
    expect(el('#srHold')).to_have_value('3')
    el('#srLegName').fill('我的缩量策略')
    el('#srSave').click()
    el('#srName').fill('双策略')
    el('#srConfirm').click()
    expect(el('[data-plan][aria-pressed=true]')).to_have_text('双策略')
    page.reload()
    expect(el('[data-leg="1"]')).to_contain_text('资金信号 · 65%')
    el('#srExecution').select_option('legacy')
    el('#srSelect').click()
    expect(el('#srState')).to_contain_text('命中 64 只')
    expect(el('#scrResultTable tbody tr').first.locator('.sr-win')).to_have_count(2)
    el('#srCalculate').click()
    expect(el('#srContent svg')).to_be_visible()
    el('#scrResultTable [data-sr-rate="1"]').first.click()
    expect(el('#srTradeLeg')).to_have_value('1')
    expect(el('#srContent tbody tr')).to_have_count(50)
    expect(el('#srContent')).not_to_contain_text('我的缩量策略')
    el('#srNext').click()
    expect(el('.sr-pages')).to_contain_text('51 –')
    expect(el('#srContent')).not_to_contain_text('我的缩量策略')
    el('#srTradeLeg').select_option('0')
    expect(el('#srContent')).to_contain_text('我的缩量策略')
    el('#srSolo').click()
    expect(el('#srAddLeg')).to_be_visible()
    el('#srAddLeg').select_option('blank')
    expect(el('#srLegName')).to_have_value('策略 B')
    expect(el('.scr-chip.active')).to_have_count(0)
    expect(el('#srReport')).to_be_hidden()


def main():
    logging.getLogger('robyn.logger').setLevel(logging.WARNING)
    expect.set_options(timeout=25000)
    channel = os.getenv('KRONOS_BROWSER_CHANNEL') or None
    screenshot = os.getenv('KRONOS_RESEARCH_SCREENSHOT')
    with offline_market_runtime():
        import webui.robyn_app as routes
        from data_store import connection, screener_history
        from webui.services import screener_research_service as research

        days = seed_market(connection.get_conn())
        calls = []
        with TestClient(routes.app) as client, sync_playwright() as p:
            def dispatch(route):
                req = route.request
                path = urlsplit(req.url).path
                if not req.url.startswith(ORIGIN+'/'):
                    return route.abort()
                if req.method=='POST' and path==API:
                    calls.append(req.post_data_json)
                    result = client.post(path, json_data=req.post_data_json)
                elif req.method=='GET' and (path in (PAGE,'/desktop/portfolio') or path.startswith('/static/')):
                    result = client.get(path)
                else:
                    return route.fulfill(json=dict(ok=True,success=True,stocks=[],items=[],dims={},jobs=[],reports=[]))
                return route.fulfill(status=result.status_code,body=result.content,
                                     content_type=result.headers.get('Content-Type') or 'application/json')

            browser = p.chromium.launch(channel=channel)
            context = browser.new_context(viewport={'width':1440, 'height':1000},service_workers='block')
            context.route('**/*',dispatch)
            try:
                with patch.object(screener_history,'MIN_MARKET',64), patch.object(
                        research.daily_history,'last_closed_day',return_value=dt.date.fromisoformat(days[-1])):
                    page = context.new_page()
                    try:
                        exercise(page,calls,screenshot)
                    except AssertionError:
                        print('组合状态', page.locator('#srState, #srMessage, #srError').all_text_contents())
                        raise
            finally:
                context.close()
                browser.close()
                research._pool.submit(connection.close_conn).result(timeout=10)
                connection.close_conn()
    print('Offline screener research browser checks passed.')


if __name__ == '__main__':
    main()
