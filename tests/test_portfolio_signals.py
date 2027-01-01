"""组合模板、收盘窗口和市场状态的离线契约。"""
import pytest

from analysis.portfolio_signals import STYLES, extra_plans, match_style, regime, style_leg
from analysis.screener_portfolio import Quote
from tests.screener_research_fixture import seed_market
from webui.services import screener_replay as replay


def test_portfolio_presets_keep_original_filters_and_independent_copies():
    plans = {plan['id']: plan for plan in extra_plans()}
    assert set(plans) == {'low_vol', 'rebound', 'accum', 'leader', 'adaptive'}
    for plan in plans.values():
        replay.validate(plan['legs'])
        assert plan['execution'] == 'realistic'
    adaptive = plans['adaptive']
    assert adaptive['policy'] == {'allocation': 'dynamic'}
    assert tuple(leg['style'] for leg in adaptive['legs']) == STYLES
    assert [leg['period'] for leg in adaptive['legs']] == [10, 3, 2, 5, 5, 5]
    originals = {p['id']: p['legs'][0] for p in replay.builtins()}
    assert originals['reversal']['period'] == 5
    assert originals['trend']['period'] == 3
    assert originals['reversal']['conditions'] == adaptive['legs'][2]['conditions'] == dict(
        market=dict(exclude_st=True), sector='peers',
        preset=dict(labels=['yang_through', 'vol_shrink'], mode='all', shrink_ratio=.5))
    assert originals['trend']['conditions'] == adaptive['legs'][3]['conditions'] == dict(
        market=dict(exclude_st=True), sector='hot_net', flow=dict(net_rate_min=5),
        preset=dict(labels=['ma_trend', 'vol_shrink'], mode='all', shrink_ratio=.5))
    plans['rebound']['legs'][0]['conditions']['preset']['labels'].clear()
    assert adaptive['legs'][1]['conditions']['preset']['labels'] == ['oversold_rebound']
    assert style_leg('rebound')['conditions']['preset']['labels'] == ['oversold_rebound']
    with pytest.raises(ValueError, match='风格'):
        replay.validate([dict(style_leg('trend'), style='other')])


def _bars(prices):
    return [dict(date=f'2026-01-{i+1:02}', close=p, high=p, low=p-.1, open=p-.1,
                 volume=200 if i == 2 else 80) for i, p in enumerate(prices)]


@pytest.mark.parametrize('style,prices,streak,hit', [
    ('low_vol', [10] * 20 + [10.1], 1, True),
    ('low_vol', [10, 11] * 10 + [11], 1, False),
    ('rebound', [10] * 16 + [8] * 4 + [8.1], 1, True),
    ('rebound', [10] * 16 + [9] * 4 + [9.1], 1, False),
    ('reversal', [10] * 20 + [10.05], 1, True),
    ('trend', [10] * 20 + [10.1], 1, True),
    ('accum', [10] * 20 + [10.1], 3, True),
    ('accum', [10] * 20 + [10.1], 2, False),
    ('leader', [10] * 18 + [12, 11.5, 11.2], 1, True),
    ('leader', [10] * 18 + [12, 11.9, 12], 1, False),
])
def test_style_combines_with_native_filters(style, prices, streak, hit):
    conditions = style_leg(style)['conditions']
    previous, close = prices[-2:]
    quote = Quote('样本', close, 100*(close/previous-1), previous, previous*1.1, previous*.9,
                  500, 6, True, streak)
    ctx = dict(peers={'600000': ('同行', 1, 4000, .9)}, snapshot=True, hot={'600000': [('板块', 1, 10)]})
    hits = replay._filters('600000', quote, conditions, ctx, {})
    bars = _bars(prices)
    matched = isinstance(hits, list) and match_style(style, bars, quote)
    if matched:
        matched = isinstance(replay._match(conditions, '600000', bars, hits, False), dict)
    assert matched is hit


@pytest.mark.parametrize('style', ['low_vol', 'leader'])
def test_price_filter_requires_complete_trailing_window(style):
    bars = _bars([10] * 18 + [12, 11.5, 11.2] if style == 'leader' else [10] * 21)
    assert match_style(style, [{'close': None}] + bars, None)
    assert not match_style(style, bars[1:], None)
    bars[10]['close'] = float('nan')
    assert not match_style(style, bars, None)


def test_market_regime_requires_confirmation_and_does_not_bridge_gaps():
    up = [100] * 20 + [101]
    assert regime(.15, -2, up) == 'halt'
    assert regime(None, 1, up) == 'halt'
    assert regime(.3, -.2, up) == 'risk_off'
    assert regime(.5, .1, up) == 'neutral'
    assert regime(.7, .5, up) == 'risk_on'
    assert regime(.7, .5, [100] * 19 + [95, 96]) == 'recovery'
    assert regime(.7, .5, [100] * 19 + [95, 94]) == 'neutral'
    assert regime(.7, .5, up[1:]) == 'neutral'
    assert regime(.7, .5, [None] + up[1:]) == 'neutral'
    assert regime(.7, .5, [None] + up) == 'risk_on'


def test_adaptive_screen_reproduces_last_historical_signal(isolated_price_db, monkeypatch):
    db = isolated_price_db
    days = seed_market(db, size=6)
    monkeypatch.setattr(replay.source, 'MIN_MARKET', 5)
    legs = next(p['legs'] for p in extra_plans() if p['id'] == 'adaptive')
    spec = dict(legs=legs, start=days[21], end=days[-1], cost=.2, capital=100000)
    frames = []
    replay.replay(db, dict(spec, mode='backtest'), lambda *args: None, lambda: None, frames_out=frames)
    result = replay.replay(db, dict(spec, mode='screen', execution='realistic', follow=True),
                           lambda *args: None, lambda: None)
    assert result['frame']['signals'] == frames[-1]['signals']
    assert result['regime'] == frames[-1]['regime']
    assert result['total_matched'] == 6
    assert all(row['legs'] == [0, 3, 4] for row in result['stocks'])
