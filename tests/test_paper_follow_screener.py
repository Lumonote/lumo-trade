"""模拟盘收盘选股用本机测试行情，不读取用户账户或联网。"""
import pytest

from data_store import screener_history
from tests.screener_research_fixture import seed_market
from webui.services import screener_research_service as research
from webui.services.paper_follow_screener import screen_candidates, validate_screen_config


@pytest.fixture
def market(isolated_price_db, monkeypatch):
    monkeypatch.setattr(screener_history, 'MIN_MARKET', 8)
    return seed_market(isolated_price_db, size=8)[-1]


def test_builtin_screen_uses_read_only_snapshot(market, isolated_price_db, monkeypatch):
    cfg = dict(portfolio_enabled=True, portfolio_id='flow')
    monkeypatch.setattr(research, '_new_job', lambda *_: pytest.fail('不应启动研究任务'))
    monkeypatch.setattr(screener_history, 'fill_missing', lambda *_: pytest.fail('不应联网补数'))
    validate_screen_config(cfg)
    initial = isolated_price_db.total_changes
    result = screen_candidates('portfolio', cfg, market)
    assert not isolated_price_db.in_transaction and isolated_price_db.total_changes == initial
    assert result['label'] == '资金持续流入' and result['updated_at'] == market
    assert len(result['stocks']) == 8
    first = result['stocks'][0]
    assert first['code'] == '600007' and first['name'] == '样本7'
    assert '资金持续流入' in first['reason'] and '样本板块' in first['reason']
    assert result['legs'][0]['period'] == 3 and result['policy']['price_type'] == 'close'
    assert result['frame']['day'] == market


def test_six_strategy_template_and_saved_order_mode(market):
    scan = screen_candidates('portfolio', dict(portfolio_id='adaptive'), market)
    assert len(scan['legs']) == len(scan['frame']['signals']) == 6
    assert scan['policy']['allocation'] == 'dynamic'
    saved = research.dispatch(dict(action='save', name='独立买点', legs=scan['legs'],
                                   policy=dict(price_type='open'), sort='main_net_wan'))['plan']
    result = screen_candidates('portfolio', dict(portfolio_id=saved['id'], screen_sort='opp_score'), market)
    assert result['policy']['price_type'] == 'open'
    assert result['sort'] == 'main_net_wan'


def test_saved_portfolio_resolves_current_legs_and_handles_deletion(market):
    legs = [dict(name='资金', period=3, weight=50, conditions={'flow': {'main_net_min': 4006}}),
            dict(name='涨幅', period=5, weight=50, conditions={'market': {'pct_min': .3}})]
    plan = research.dispatch(dict(action='save', name='自选组合', legs=legs))['plan']
    cfg = dict(portfolio_enabled=True, portfolio_id=plan['id'], screener_enabled=True,
               conditions={'flow': {'main_net_min': 4007}})
    validate_screen_config(cfg)
    screen = screen_candidates('portfolio', cfg, market)
    assert screen['label'] == '自选组合'
    assert len(screen['stocks']) == 8
    assert '资金 · 涨幅' in screen['stocks'][0]['reason']
    legs[1]['conditions']['market']['pct_min'] = 1
    research.dispatch(dict(plan, action='save'))
    assert len(screen_candidates('portfolio', cfg, market)['stocks']) == 2
    research.dispatch(dict(action='delete', id=plan['id']))
    with pytest.raises(ValueError, match='组合不存在'):
        validate_screen_config(cfg)
    with pytest.raises(ValueError, match='组合不存在'):
        screen_candidates('portfolio', cfg, market)
    rows = screen_candidates('screener', cfg, market)['stocks']
    assert [r['code'] for r in rows] == ['600007']


def test_discard_signals_if_portfolio_changes_during_screen(market, monkeypatch):
    dispatch = research.dispatch
    legs = [dict(name='资金', period=3, weight=100, conditions={'flow': {'main_net_min': 4006}})]
    plan = dispatch(dict(action='save', name='自选组合', legs=legs))['plan']

    def change_plan(data):
        result = dispatch(data)
        legs[0]['conditions']['flow']['main_net_min'] = 5000
        dispatch(dict(plan, action='save'))
        return result

    monkeypatch.setattr(research, 'dispatch', change_plan)
    with pytest.raises(ValueError, match='组合已更新'):
        screen_candidates('portfolio', dict(portfolio_id=plan['id']), market)


def test_screen_sort_and_stale_data(market, isolated_price_db):
    cfg = dict(screener_enabled=True, conditions={'flow': {'main_net_min': 4005}}, screen_sort='change_pct')
    validate_screen_config(cfg)
    result = screen_candidates('screener', cfg, market)
    assert result['label'] == '条件选股'
    assert [r['code'] for r in result['stocks']] == ['600005', '600006', '600007']
    with pytest.raises(ValueError, match='缺少所选排序字段'):
        screen_candidates('screener', dict(cfg, screen_sort='opp_score'), market)
    isolated_price_db.execute('DELETE FROM moneyflow_dc WHERE trade_date=?', (market,))
    with pytest.raises(ValueError, match='等待.*收盘数据'):
        screen_candidates('screener', cfg, market)
    assert not isolated_price_db.in_transaction


@pytest.mark.parametrize('conditions', [
    None, {}, {'market': {'exclude_st': True}}, {'tech': {'ma_bull': False}},
    {'market': {'exclude_limit_up': True}}, {'market': {'exclude_st': True, 'exclude_limit_up': True}},
    {'preset': {'mode': 'all'}}, {'accum': {'window': 20}}, {'flow': {'unknown': 1}},
    {'market': {'price_min': 100, 'price_max': 1}}, {'stocks': [{'code': '600001'}]},
])
def test_reject_empty_or_invalid_conditions(conditions):
    with pytest.raises(ValueError):
        validate_screen_config(dict(screener_enabled=True, conditions=conditions))


def test_sort_validation_and_zero_threshold():
    cfg = dict(screener_enabled=True, conditions={'market': {'pct_min': 0}})
    validate_screen_config(cfg)
    with pytest.raises(ValueError, match='排序字段'):
        validate_screen_config(dict(cfg, screen_sort='unknown'))
    validate_screen_config(dict(screener_enabled=False, portfolio_enabled=False))
