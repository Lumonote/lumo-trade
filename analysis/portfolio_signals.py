"""组合研究的默认条件和收盘时点风格。所有参数均为可检验的研究假设。"""
from __future__ import annotations

import math
from copy import deepcopy


# 可编辑的条件交给筛选器；只有低波动和强势股回撤需要额外的价格窗口。
_TEMPLATES = {
    'low_vol': dict(name='低波动稳健', period=10, conditions=dict(
        market=dict(exclude_st=True, pct_min=-2, pct_max=2), flow=dict(streak_days=1))),
    'rebound': dict(name='超跌反弹', period=3, conditions=dict(
        market=dict(exclude_st=True, exclude_limit_up=True, pct_min=0), flow=dict(streak_days=1),
        preset=dict(labels=['oversold_rebound'], mode='all'))),
    'reversal': dict(name='强势反转', period=2, conditions=dict(
        market=dict(exclude_st=True), sector='peers',
        preset=dict(labels=['yang_through', 'vol_shrink'], mode='all', shrink_ratio=.5))),
    'trend': dict(name='趋势突破', period=5, conditions=dict(
        market=dict(exclude_st=True), sector='hot_net', flow=dict(net_rate_min=5),
        preset=dict(labels=['ma_trend', 'vol_shrink'], mode='all', shrink_ratio=.5))),
    'accum': dict(name='主力吸筹', period=5, conditions=dict(
        market=dict(exclude_st=True, pct_min=-2, pct_max=2), flow=dict(streak_days=3),
        preset=dict(labels=['vol_shrink'], mode='all', shrink_ratio=.5))),
    'leader': dict(name='龙头回调', period=5, conditions=dict(
        market=dict(exclude_st=True, pct_min=-4, pct_max=1), flow=dict(streak_days=1))),
}
STYLES = tuple(_TEMPLATES)


def style_leg(style, period=None):
    """旧单策略保留原有持有周期，独立复制每份可编辑条件。"""
    leg = deepcopy(_TEMPLATES[style])
    if period is not None:
        leg['period'] = period
    return dict(leg, style=style, weight=100)


def extra_plans():
    """补齐四个独立模板和六策略组合。强势反转、趋势突破沿用已有入口。"""
    plans = []
    for style in ('low_vol', 'rebound', 'accum', 'leader'):
        leg = style_leg(style)
        plans.append(dict(id=style, name=leg['name'], legs=[leg], execution='realistic'))
    # 固定权重对照取近似等权，动态权重由信号日的市场状态决定。
    legs = [dict(style_leg(style), weight=17 if i < 4 else 16) for i, style in enumerate(STYLES)]
    plans.append(dict(id='adaptive', name='六策略动态组合', legs=legs,
                      policy=dict(allocation='dynamic'), execution='realistic'))
    return plans


def _valid_price(value):
    return isinstance(value, (int, float)) and value > 0 and math.isfinite(value)


def match_style(style, bars, quote):
    """bars 为截至信号日的连续复权日线。其余风格仅使用筛选表单里的条件。"""
    if not style:
        return True
    if style not in STYLES:
        raise ValueError('不支持的子策略风格')
    if style not in ('low_vol', 'leader'):
        return True
    if len(bars) < 21:
        return False
    closes = [bar.get('close') for bar in bars[-21:]]
    if not all(map(_valid_price, closes)):
        return False
    if style == 'leader':
        # 用近期涨幅和回撤代理强势股，不能据此断言行业排名第一。
        gain = closes[-1] / closes[0] - 1
        pullback = 1 - closes[-1] / max(closes[1:])
        return gain >= .10 - 1e-12 and .02 - 1e-12 <= pullback <= .10 + 1e-12
    # 20 个日收益率的总体方差。避免为每只股票构造数据框。
    total = squares = 0.
    for prev, price in zip(closes, closes[1:]):
        change = price / prev - 1
        total += change
        squares += change * change
    return squares / 20 - (total / 20) ** 2 <= .015 ** 2 + 1e-12


def regime(breadth, market_return, index_closes):
    """上涨家数占比取 0~1，市场平均涨跌幅为百分点，指数窗口含当日收盘。"""
    if (breadth is None or not 0 <= breadth <= 1 or market_return is None
            or not math.isfinite(market_return)):
        return 'halt'
    if breadth <= .15 and market_return <= -2:
        return 'halt'
    if breadth <= .30 or market_return <= -1:
        return 'risk_off'
    # 上涨广度和涨幅同时确认后，用昨日指数相对前 20 日高点区分修复与强市。
    if breadth < .60 or market_return < .5 or not index_closes or len(index_closes) < 21:
        return 'neutral'
    window = index_closes[-21:]
    if not all(map(_valid_price, window)) or window[-1] <= window[-2]:
        return 'neutral'
    if window[-2] <= max(window[:-1]) * .95:
        return 'recovery'
    return 'risk_on' if window[-1] >= sum(window[1:]) / 20 else 'neutral'
