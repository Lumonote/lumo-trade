"""模拟盘自动跟单离线验收。真实页面和接口，行情、配置和账户均使用临时目录。"""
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
SAVE = '/api/settings/auto-follow'
MATCH = '/api/paper/match'
RESEARCH = '/api/screener/research'


def exercise(page, client, screenshot):
    # 组合命中资金榜前两只，条件覆盖这两只和其余样本。第三笔应来自条件选股。
    plan = client.post(RESEARCH, json_data=dict(action='save', name='资金前二', legs=[
        dict(name='资金流入', period=3, weight=100, conditions={'flow': {'main_net_min': 4062}})
    ])).json()['plan']
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    el = page.locator
    page.goto(ORIGIN + '/desktop/screener', wait_until='networkidle')
    el('#scrToggleAdv').click()
    el('#scrMainNetMin').fill('4000')
    el('#scrToFollow').click()
    form = el('#autoFollowForm')
    expect(form.locator('[name=screener_enabled]')).to_be_checked()
    expect(form.locator('[name=enabled]')).to_have_value('0')
    expect(el('#autoFollowConditions')).to_contain_text('主力')
    form.locator('[name=enabled]').select_option('1')
    form.locator('[name=opportunity_enabled]').uncheck()
    form.locator('[name=portfolio_enabled]').check()
    form.locator('[name=portfolio_id]').select_option(plan['id'])
    form.locator('[name=screen_limit]').fill('3')
    with page.expect_response(ORIGIN + SAVE) as saved:
        form.locator('button[type=submit]').click()
    result = saved.value.json()
    assert result['auto_follow']['conditions']['flow'] == {'main_net_min': 4000}, result
    assert result['screens']['placed'] == 3, result
    page.reload(wait_until='networkidle')
    expect(form.locator('[name=portfolio_id]')).to_have_value(plan['id'])
    expect(form.locator('[name=opportunity_enabled]')).not_to_be_checked()
    expect(form.locator('[name=screener_enabled]')).to_be_checked()
    expect(form.locator('[name=screen_limit]')).to_have_value('3')
    expect(el('#autoFollowConditions')).to_contain_text('主力')
    if screenshot:
        form.screenshot(path=screenshot)
    form.locator('a[href="/desktop/paper_trading"]').click()
    expect(el('#paperFollowSummary')).to_contain_text('待买入 3')
    el('#paperFollowDetails summary').click()
    expect(el('#paperFollowList')).to_contain_text('资金前二')
    expect(el('#paperFollowList')).to_contain_text('条件选股')
    with page.expect_response(ORIGIN + MATCH) as checked:
        el('#paperMatchBtn').click()
    assert checked.value.json()['placed'] == 0
    expect(el('#paperFollowSummary')).to_contain_text('资金前二')
    expect(el('#paperFollowSummary')).to_contain_text('待买入 3')
    orders = client.get('/api/paper/orders').json()['orders']
    assert sorted(row['ts_code'] for row in orders) == ['600061', '600062', '600063']
    el('a[href="/desktop/settings#autoFollowForm"]').click()
    expect(form.locator('[name=enabled]')).to_have_value('1')
    el('#autoFollowClear').click()
    expect(form.locator('[name=screener_enabled]')).not_to_be_checked()
    form.locator('[name=enabled]').select_option('0')
    with page.expect_response(ORIGIN + SAVE) as disabled:
        form.locator('button[type=submit]').click()
    config = disabled.value.json()['auto_follow']
    assert not config['enabled'] and config['conditions'] == {}
    assert client.get('/api/paper/auto-follow').json()['counts'] == {'pending': 3}
    assert not errors, errors


def main():
    logging.getLogger('robyn.logger').setLevel(logging.WARNING)
    channel = os.getenv('KRONOS_BROWSER_CHANNEL') or None
    screenshot = os.getenv('KRONOS_FOLLOW_SCREENSHOT')
    with offline_market_runtime():
        import webui.robyn_app as routes
        from data_store import connection, screener_history
        from webui.services import daily_history

        core = routes.webui_core
        now = dt.datetime.fromisoformat(seed_market(connection.get_conn())[-1] + 'T18:00:00')
        with TestClient(routes.app) as client, sync_playwright() as p:
            def dispatch(route):
                req = route.request
                path = urlsplit(req.url).path
                if not req.url.startswith(ORIGIN + '/'):
                    return route.abort()
                if req.method == 'POST' and path in (RESEARCH, SAVE, MATCH):
                    result = client.post(path, json_data=req.post_data_json or {})
                elif req.method == 'GET' and (path == '/api/settings' or path.startswith(
                        ('/desktop/', '/static/', '/api/paper/'))):
                    result = client.get(path)
                else:
                    return route.fulfill(json=dict(ok=True, success=True, stocks=[], items=[], dims={}, jobs=[], reports=[]))
                return route.fulfill(status=result.status_code, body=result.content,
                                     content_type=result.headers.get('Content-Type') or 'application/json')

            browser = p.chromium.launch(channel=channel)
            context = browser.new_context(viewport={'width': 1440, 'height': 1000}, service_workers='block')
            context.add_init_script("localStorage.setItem('kronos_risk_ack_v1','1')")
            context.route('**/*', dispatch)
            try:
                with (patch.object(screener_history, 'MIN_MARKET', 64),
                      patch.object(daily_history, 'last_closed_day', return_value=now.date()),
                      patch.object(core.PAPER_TRADING_SERVICE, '_quote_provider', lambda _: {}),
                      patch.object(core.PAPER_TRADING_SERVICE, '_now_fn', lambda: now),
                      patch.object(core.AUTO_FOLLOW_SERVICE, '_now_fn', lambda: now)):
                    exercise(context.new_page(), client, screenshot)
            finally:
                context.close()
                browser.close()
                connection.close_conn()
    print('Offline paper follow browser checks passed.')


if __name__ == '__main__':
    main()
