"""投资组合菜单、历史快照和模拟账户的离线契约。"""
import datetime as dt
import importlib
import threading
import time
from collections import Counter

import pytest

from analysis.screener_portfolio import Portfolio, Quote
from data_store import connection, kv_repo, screener_history as source
from tests.screener_research_fixture import seed_market
from webui.services import screener_replay as replay
from webui.services import screener_research_service as research


def test_portfolio_menu_and_assets_are_available_by_default(tmp_path, monkeypatch, isolated_price_db):
    from robyn.testing import TestClient

    monkeypatch.setenv('KRONOS_USER_DIR', str(tmp_path))
    module = importlib.import_module('webui.robyn_app')
    api = '/api/screener/research'
    with TestClient(module.app) as client:
        for page in ('features', 'screener', 'portfolio'):
            response = client.get('/desktop/' + page)
            assert response.status_code == 200
            html = response.text
            assert html.count('href="/desktop/portfolio"') == 1
            assert html.index('/desktop/screener') < html.index('/desktop/portfolio') < html.index('/desktop/paper_trading')
            assert ('id="scrResearch"' in html) == (page == 'portfolio')
            assert ('lumo_screener_research.js' in html) == (page == 'portfolio')
            assert ('lumo_screener_research.css' in html) == (page == 'portfolio')
            assert ('id="scrRunBtn"' in html) == (page in ('portfolio', 'screener'))
            assert ('id="scrToPortfolio"' in html) == (page == 'screener')
            if page == 'portfolio':
                assert '<h1>投资组合</h1>' in html and '计算胜率' in html
                assert html.count('data-preset="') == 24
                assert '前300只' not in html
        for suffix in ('.js', '.css'):
            assert client.get('/static/lumo_screener_research'+suffix).status_code == 200
        response = client.post(api, json_data={'action':'init'})
        assert response.status_code == 200
        assert len(response.json()['builtins']) == 6
        assert client.post(api, json_data={'action':'start'}).status_code == 400


def test_plans_are_private_and_builtins_immutable(isolated_price_db):
    send = research.dispatch
    plans = send({'action':'init'})['builtins']
    assert [p['id'] for p in plans] == ['mix','flow','reversal','golden','inflow','trend']
    for p in plans:
        replay.validate(p['legs'])
    assert len(replay.sc.PRESET_KEYS) == 24
    assert [(l['period'],l['weight']) for l in plans[0]['legs']] == [(3,50),(5,50)]
    with pytest.raises(ValueError):
        send(dict(plans[0], action='save'))
    with pytest.raises(ValueError):
        send(dict(action='delete', id='mix'))
    saved = send(dict(action='save',name='组合一',legs=plans[0]['legs']))['plan']
    with pytest.raises(ValueError):
        send(dict(action='save', name='组合一', legs=saved['legs']))
    saved['legs'][0]['weight'],saved['legs'][1]['weight'] = 30,70
    p = send(dict(saved, action='save',name='组合二'))['plan']
    assert send({'action':'init'})['plans'] == [p]
    assert p['legs'][1]['weight'] == 70
    assert not send(dict(action='delete',id=p['id']))['plans']


@pytest.mark.parametrize('changes', [dict(weight=99), dict(period=4), dict(weight=True),
    dict(conditions={'preset':{'labels':['bad']}}), dict(conditions={'flow':{'streak_days':0}}),
    dict(conditions={'market':{'pct_min':2,'pct_max':1}}),dict(conditions={'quant':{'buy_min':31}}),
    dict(conditions={'unknown':{}}), dict(conditions={'sector':'future'}),
    dict(conditions={'preset':{'shrink_ratio':1.1}}), dict(conditions={'flow':{'net_rate_min':float('nan')}})])
def test_reject_invalid_leg(changes):
    with pytest.raises(ValueError):
        replay.validate([dict(replay.builtins()[1]['legs'][0], **changes)])


def test_dates_and_costs(monkeypatch):
    monkeypatch.setattr(research.daily_history, 'last_closed_day',lambda:dt.date(2024,5,31))
    request = dict(legs=replay.builtins()[0]['legs'], months=3, mode='backtest')
    assert research._spec(request)['start'] == '2024-02-29'
    for delta in [dict(months=0,start='2024-01-01',end='2024-06-01'), dict(cost=-1),dict(months=4),
                  dict(months=0,start='2021-01-01',end='2024-02-01'),dict(capital=0),dict(sort='bad')]:
        with pytest.raises(ValueError):
            research._spec({**request, **delta})


def quote(price=10, ref=10, **kwargs):
    return Quote('样本',price,kwargs.get('pct',0),ref,ref*1.1,ref*.9,kwargs.get('net',10),5,True)


def test_trade_dates_overlap_limits_and_net_value():
    days = ['d'+str(i) for i in range(7)]
    book = Portfolio([dict(name='样本',period=2,weight=100)],days,.002,30000)
    book.advance({},[{'a':'A','b':'B','c':'C'}],100)
    book.advance({'a':quote(),'b':quote(11)},[{'a':'again'}],101)
    book.advance({'a':quote(10.5)},[{}],102)
    book.advance({'a':quote(9.45,10.5)},[{}],103)
    book.advance({},[{}],104)
    book.advance({'a':quote(10.2,9.45)},[{'a':'late'}],105)
    book.advance({},[{}],106)
    report = book.report()
    s = report['summary']
    assert s['n'] == s['wins'] == 1 and s['win_rate'] == 1
    assert s['mean'] == pytest.approx(.018)
    assert s['counts'] == dict(blocked=2,overlap=1,delayed=1,tail=1)
    assert s['end_value'] == 30060
    assert s['max_dd'] == pytest.approx((1-.055/9)/(1+.05/9)-1)
    assert report['curve'][4]['nav'] == report['curve'][3]['nav']
    assert report['curve'][-1]['benchmark'] == 1.06
    assert [report['trades'][0][k] for k in ('signal','buy','sell','delayed')] == ['d0','d1','d5',2]
    assert [p['period'] for p in report['periods']] == [2,3,5,10]
    assert report['periods'][-1]['win_rate'] is None


def test_report_includes_benchmark_and_risk_metrics():
    days = ['d'+str(i) for i in range(7)]
    book = Portfolio([dict(name='样本',period=2,weight=100)],days,.002,30000)
    book.advance({},[{'a':'A','b':'B','c':'C'}],100)
    book.advance({'a':quote(),'b':quote(11)},[{'a':'again'}],101)
    book.advance({'a':quote(10.5)},[{}],102)
    book.advance({'a':quote(9.45,10.5)},[{}],103)
    book.advance({},[{}],104)
    book.advance({'a':quote(10.2,9.45)},[{'a':'late'}],105)
    book.advance({},[{}],106)
    s = book.report()['summary']
    assert s['benchmark_return'] == pytest.approx(.06)
    assert s['excess_return'] == pytest.approx(s['account_return'] - .06)
    assert s['annualized_return'] == pytest.approx((1+s['account_return'])**(242/7)-1, abs=1e-6)
    assert s['sharpe'] is not None and s['calmar'] is not None
    assert s['cost_drag'] == pytest.approx((1/9) * .002, rel=1e-6)
    assert 0 < s['capital_utilization'] <= 1
    assert s['max_positions'] >= s['avg_positions'] >= 0


def test_two_accounts_have_independent_capital_and_ex_rights_returns():
    legs = [dict(name=str(i),period=2,weight=w) for i,w in enumerate((70,30))]
    book = Portfolio(legs, ['a','b','c','d'],0,30000)
    book.advance({},[{'a':'A'},{'b':'B'}],None)
    book.advance({'a':quote(),'b':quote()},[{},{}],None)
    book.advance({'a':quote(5,5),'b':quote()},[{},{}],None)
    book.advance({'a':quote(5.25,5),'b':quote(9.5)},[{},{}],None)
    s = book.report()['summary']
    assert (s['win_rate'],s['mean'],s['end_value']) == (.5,0,30200)


def test_peer_rank_excludes_the_candidate():
    quotes, sectors = {}, {}
    for i in range(10):
        for j in range(11):
            code = f'{i}-{j}'
            sectors[code] = ('2026-01-01', str(i))
            quotes[code] = quote(pct=i,net=-1)
    quotes['0-0'] = quote(pct=100,net=100)
    assert replay.peers(quotes, sectors)['0-0'] == ('0',0,-10,0)


def test_date_unit_and_snapshot_cutoff(isolated_price_db, monkeypatch):
    db = isolated_price_db
    monkeypatch.setattr(source,'MIN_MARKET',2)
    day, late = '2026-01-07','2026-01-08'
    rows = [dict(ts_code=code,trade_date=day,close=10,name='样本',pct_change=1,net_amount=20000,amount_unit='元')
            for code in ('600001.SH','600002.SH')]
    for d in (day, late):
        kv_repo.set_('market_capital','raw:moneyflow_dc:'+d,rows)
    assert replay.latest_day(db,late) == day
    assert source.flow_rows(db,day)['600001.SH']['net_amount'] == 2
    assert not source.flow_rows(db,late)
    db.execute('INSERT INTO hot_sector_snapshot(trade_date,created_at,board_count,stock_count) VALUES (?,?,10,1)',
               (day,late+'T09:20'))
    assert not source.sectors(db,day,late+'T09:15')[0]
    assert source.sectors(db,day,late+'T09:30')[0]
    units = Counter()
    extra = [(9,11,9,10,20000,None)]
    assert source._merge_bar(day,10,{},extra,units)['volume'] is None
    for _ in range(5):
        source._merge_bar(day,10,{'vol':200},extra,units)
    assert source._merge_bar(day,10,{},extra,units)['volume'] == 200
    assert source._merge_bar(day,10,{},extra+[(9,11,9,10,80,1)],units)['volume'] is None


def test_score_does_not_require_qualification(monkeypatch):
    monkeypatch.setattr(replay.accumulation_detector,'detect',lambda *args,**kw:dict(qualified=False,score=51))
    cond = dict(accum=dict(score_min=50))
    assert replay._filters('a',quote(),cond,{}, {'a':[]})
    cond['accum']['qualified_only'] = True
    assert replay._filters('a',quote(),cond,{}, {'a':[]}) is False


@pytest.fixture
def market(isolated_price_db, monkeypatch):
    monkeypatch.setattr(source, 'MIN_MARKET', 64)
    days = seed_market(isolated_price_db)
    monkeypatch.setattr(research.daily_history, 'last_closed_day', lambda:dt.date.fromisoformat(days[-1]))
    yield isolated_price_db, days
    research._pool.submit(connection.close_conn).result(timeout=10)
    research._cache.clear()
    research._jobs.clear()


def complete(job):
    deadline = time.monotonic() + 10
    while job['status'] == 'running' and time.monotonic() < deadline:
        time.sleep(.02)
        job = research.dispatch(dict(action='status',id=job['id']))
    assert job['status'] != 'running'
    return job


def test_job_caching_restore_and_pagination(market):
    db, days = market
    request = dict(action='start', mode='backtest', legs=replay.builtins()[1]['legs'], months=1)
    send = research.dispatch
    done = complete(send(request))
    assert done['status'] == 'done' and not done['cached']
    r = done['result']
    assert r['summary']['n'] > 50 and r['summary']['win_rate'] == 1
    assert r['universe'] == 64 and r['end'] == days[-1]
    assert 'trades' not in r and len(r['periods']) == 4
    assert send({'action':'init'})['last']
    assert isinstance(kv_repo.get(research._NAMESPACE,'last_report')[0], str)
    cached = complete(send(request))
    assert cached['cached'] and cached['result'] == r
    first = send(dict(action='trades', id=cached['id']))
    second = send(dict(action='trades', id=cached['id'], offset=50))
    assert len(first['trades']) == 50 and first['total'] == r['summary']['n']
    assert second['trades'] and second['trades'][0] not in first['trades']
    restored = send(dict(action='restore'))
    assert restored['result'] == r
    assert send(dict(action='trades', id=restored['id'])) == first
    db.execute('UPDATE hot_sector_board SET change_pct=-2')
    rerun = complete(send(request))
    assert not rerun['cached'] and rerun['result']['summary']['win_rate'] is None


def test_screen_reuses_only_unchanged_history(market):
    db, days = market
    send = research.dispatch
    request = dict(action='start', mode='screen', legs=replay.builtins()[1]['legs'])
    screen = complete(send(request))['result']
    assert screen['updated_at'] == days[-1] and screen['returned'] == 64
    assert screen['stocks'][0]['code'] == '600063'
    assert not any('未覆盖完整起始' in note for note in screen['notes'])
    old = research._cache['latest']
    assert complete(send(dict(request,legs=replay.builtins()[3]['legs'])))['result']['returned'] == 0
    assert research._cache['latest'][0] is old[0]
    db.execute('UPDATE moneyflow_dc SET net_amount=-1 WHERE trade_date=?',(days[-1],))
    assert complete(send(request))['result']['returned'] == 0
    assert research._cache['latest'][0] is not old[0]


def test_cancel_before_saving_and_supersede(market,monkeypatch):
    entered, release = threading.Event(), threading.Event()
    def pause(db,spec,progress,check,cache):
        entered.set()
        assert release.wait(5)
        check()
        return dict(notes=[], trades=[])
    monkeypatch.setattr(replay,'replay',pause)
    send = research.dispatch
    request = dict(action='start',mode='backtest',months=3,legs=replay.builtins()[0]['legs'])
    job = send(request)
    assert entered.wait(5)
    send(dict(action='cancel',id=job['id']))
    release.set()
    assert complete(job)['status'] == 'cancelled'
    assert send({'action':'init'})['last'] is None
    second = send(request)
    assert complete(second)['status'] == 'done'
    with pytest.raises(ValueError):
        send(dict(action='status',id=job['id']))


def test_fill_rejects_stale_data_and_writes_only_selected_days(isolated_price_db,monkeypatch):
    from webui.services import sector_depth_service

    db = isolated_price_db
    monkeypatch.setattr(source,'MIN_MARKET',1)
    today = '2026-01-07'
    calls = []
    def rows(method, **kwargs):
        calls.append(method)
        if method == 'trade_cal':
            return [dict(is_open=1,cal_date=d) for d in ('20260107','20260108')]
        if method == 'index_daily':
            return [dict(ts_code='000300.SH', trade_date=today, close=3100)]
        assert kwargs['trade_date'] == '20260107'
        if method == 'moneyflow_dc':
            return [dict(ts_code='600001.SH',trade_date='20260106',net_amount=5,name='前日',close=10,pct_change=1)]
        assert method == 'daily'
        return [dict(ts_code='600001.SH',trade_date=today,open=10,high=11,low=9,close=10,pre_close=10,pct_chg=0,vol=7)]
    monkeypatch.setattr(sector_depth_service, '_records', rows)
    notes = source.fill_missing(db,today,today,replay.builtins()[0]['legs'],lambda *args:None)
    assert any('日期不符' in note for note in notes)
    assert db.execute('SELECT count(*) FROM moneyflow_dc').fetchone()[0] == 0
    assert db.execute('SELECT count(*) FROM trade_calendar').fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM market_daily WHERE trade_date='20260107'").fetchone()[0] == 2
    source.fill_missing(db,today,today,replay.builtins()[0]['legs'],lambda *args:None)
    assert calls.count('daily') == calls.count('index_daily') == 1
