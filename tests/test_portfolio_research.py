"""整手组合、历史版本、离线对照在相同市场下的端到端契约。"""
import datetime as dt
import json
import time

import pytest

from data_store import connection, kv_repo, screener_history
from analysis.screener_portfolio import Quote
from scripts.compare_portfolio import compare, export, panels
from tests.screener_research_fixture import seed_market
from webui.services import screener_replay as replay, screener_research_service as service


@pytest.fixture
def market(isolated_price_db, monkeypatch):
    monkeypatch.setattr(screener_history, 'MIN_MARKET', 8)
    days = seed_market(isolated_price_db, size=8)
    monkeypatch.setattr(service.daily_history, 'last_closed_day', lambda: dt.date.fromisoformat(days[-1]))
    yield isolated_price_db, days
    service._pool.submit(connection.close_conn).result(timeout=10)
    service._jobs.clear()
    service._cache.clear()


def finish(request):
    result = service.dispatch(dict(request, action='start'))
    until = time.monotonic() + 15
    while result['status'] == 'running' and time.monotonic() < until:
        time.sleep(.01)
        result = service.dispatch(dict(action='status', id=result['id']))
    assert result['status'] == 'done', result
    return result['result']


def test_diagnostics_save_and_version_history(market):
    _, dates = market
    init = service.dispatch(dict(action='init'))
    assert init['policy_defaults']['max_positions'] == 10
    legs = init['builtins'][1]['legs']
    saved = service.dispatch(dict(action='save', legs=legs, execution='realistic', policy=dict(daily_limit=2),
                                  name='研究组合', reason='首个样本'))['plan']
    request = dict(saved, mode='backtest', start=dates[0], end=dates[-1], planId=saved['id'], objective='win')
    report = finish(request)
    assert report['legacy']['summary']['n'] > report['summary']['n'] > 0
    assert report['summary']['max_positions'] <= 10
    assert len(report['periods']) == 4
    assert not report['optimization']['passed']
    assert len(report['analytics']['scenarios']) >= 6
    assert report['analytics']['rolling']
    assert service.dispatch({'action': 'restore'})['result'] == report
    new = service.dispatch(dict(saved, action='save', policy=dict(daily_limit=1), reason='限制开仓'))['plan']
    versions = service.dispatch(dict(action='versions', id=new['id']))['versions']
    assert [row['version'] for row in versions] == [2, 1]
    assert versions[1]['metrics']['account_return'] == report['summary']['account_return']
    assert versions[1]['plan']['policy']['daily_limit'] == 2
    assert 'metrics' not in versions[0]
    assert versions[0]['reason'] == '限制开仓'
    assert service.dispatch(dict(action='init'))['plans'] == [new]
    service.dispatch(dict(action='delete', id=new['id']))
    assert not kv_repo.range_keys(service._NAMESPACE, 'version:', 'version:~')


def test_upgrade_preserves_previous_parameters_and_missing_sort(market):
    db, dates = market
    plan = dict(id='old', name='旧组合', legs=replay.builtins()[1]['legs'])
    kv_repo.set_(service._NAMESPACE, 'plan:old', plan)
    assert service.dispatch(dict(action='init'))['plans'][0]['execution'] == 'legacy'
    service.dispatch(dict(plan, action='save', execution='realistic'))
    history = service.dispatch(dict(action='versions', id='old'))['versions']
    assert history[-1]['plan']['execution'] == 'legacy'
    report = finish(dict(plan, mode='backtest', months=1, execution='realistic', sort='opp_score'))
    assert report['legacy']['summary']['n'] and report['summary']['n'] == 0
    assert report['summary']['missing_days'] > 0 and not report['rebalance']
    assert report['end'] == dates[-1]
    assert not db.in_transaction


@pytest.mark.parametrize('delta', [dict(execution='x'), dict(sort=[]), dict(policy={'risk_gate':1}),
                                   dict(policy={'stock_cap':101}), dict(objective='hidden')])
def test_reject_bad_request_before_job(market, delta):
    with pytest.raises(ValueError):
        service.dispatch({**dict(action='start', mode='backtest', months=1, execution='realistic',
                                 legs=replay.builtins()[0]['legs']), **delta})


def test_paired_report_does_not_modify_account(market, tmp_path):
    db, dates = market
    before = db.total_changes
    results, sources = [], []
    for adaptive in (False, True):
        spec, frames, meta = panels(db, dates[0], dates[-1], 100000, .2, adaptive)
        results.extend(compare(spec, frames, meta, adaptive))
        sources.append(meta)
    export(tmp_path, results, sources)
    assert db.total_changes == before
    assert len(json.loads((tmp_path/'results.json').read_text())['experiments']) == 7
    assert '六策略' in (tmp_path/'组合回测对照.md').read_text()
    assert len((tmp_path/'每日净值.csv').read_text().splitlines()) == 1 + 14*len(dates)
    assert len((tmp_path/'逐笔平仓.csv').read_text().splitlines()) == 1 + sum(
        r[k]['summary']['n'] for r in results for k in ('before', 'after'))


def test_sparse_history_keeps_late_exits_and_new_signals():
    q = Quote('样本', 10, 0, 10, 11, 9, 0, 0, True, open=10, volume=1)
    tracking = {}
    prices = {'600000': q}
    assert replay._tracked_quotes(prices, [prices], tracking) == prices
    for _ in range(11):
        assert replay._tracked_quotes(prices, [{}], tracking) == prices
    assert replay._tracked_quotes({}, [{}], tracking) == {}
    q.open = 9
    assert replay._tracked_quotes(prices, [{}], tracking) == prices
    q.open = 10
    assert replay._tracked_quotes(prices, [{}], tracking) == prices
    assert replay._tracked_quotes(prices, [{}], tracking) == {}
    assert replay._tracked_quotes(prices, [prices], tracking) == prices


def test_rsi_sort_works_without_technical_filter(market):
    _, dates = market
    spec = dict(legs=replay.builtins()[1]['legs'], execution='realistic', sort='rsi')
    screen = finish(dict(spec, mode='screen'))
    assert screen['stocks'] and all(row['rsi'] is not None for row in screen['stocks'])
    backtest = finish(dict(spec, mode='backtest', start=dates[0], end=dates[-1]))
    assert backtest['summary']['n'] > 0
