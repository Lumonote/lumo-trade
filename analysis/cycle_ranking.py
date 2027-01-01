"""信号收盘时点的截面选股。收益用小数，资金与成交额均用万元。"""
from __future__ import annotations

import numpy as np

from analysis.portfolio_signals import style_leg


def _percentile(values):
    """中点百分位。并列股票均取所在区间的中点，唯一样本和全体并列均为 50。"""
    _, inverse, counts = np.unique(values, return_inverse=True, return_counts=True)
    centers = (np.cumsum(counts) - counts / 2) * (100 / len(values))
    return centers[inverse.reshape(-1)]


def _daily_limit(style, change):
    market = style_leg(style)['conditions']['market']
    return ((change >= market['pct_min'] / 100 - 1e-12)
            & (change <= market['pct_max'] / 100 + 1e-12))


def _cross_section(changes, amount, flow, peer, eligible):
    """在共同的有效股票池上计算分位和风格条件，避免候选数改变分数口径。"""
    changes = np.asarray(changes, dtype=float)
    if changes.ndim != 2 or changes.shape[1] != 20:
        raise ValueError('需提供每只股票截至当日的 20 个连续交易日收益')
    n = len(changes)
    amount, flow, peer, eligible = (
        np.asarray(x, dtype=float) for x in (amount, flow, peer, eligible))
    if any(x.shape != (n,) for x in (amount, flow, peer, eligible)):
        raise ValueError('所有截面字段必须与股票数一致且为一维数组')
    factors = np.zeros((n, 5), dtype=float)
    masks = {style: np.zeros(n, bool) for style in ('reversal', 'low_vol', 'leader')}
    valid = ((eligible == 1) & np.isfinite(changes).all(axis=1) & (changes > -1).all(axis=1)
             & np.isfinite(amount) & (amount > 0) & np.isfinite(flow)
             & np.isfinite(peer) & (peer >= 0) & (peer <= 1))
    rows = np.flatnonzero(valid)
    if not len(rows):
        return factors, masks
    history = changes[rows]
    with np.errstate(over='ignore', under='ignore', invalid='ignore', divide='ignore'):
        # 首个累计值对应过去 20 个收盘中的第一天，回撤高点不含起算日前收。
        path = np.cumprod(1 + history, axis=1)
        gain = path[:, -1] - 1
        pullback = 1 - path[:, -1] / path.max(axis=1)
        variance = history.var(axis=1)
        risk = np.sqrt(np.sum(history * history, axis=1))
        trend = np.divide(gain, risk, out=np.zeros_like(gain), where=risk > 0)
        net_ratio = flow[rows] / amount[rows]
    good = (np.isfinite(trend) & np.isfinite(pullback) & np.isfinite(variance)
            & np.isfinite(net_ratio) & (path[:, -1] > 0))
    rows = rows[good]
    if not len(rows):
        return factors, masks
    variance, gain, pullback = variance[good], gain[good], pullback[good]
    factors[rows] = np.column_stack((
        _percentile(-variance), np.minimum(_percentile(trend[good]), 90.),
        _percentile(net_ratio[good]), _percentile(peer[rows]), _percentile(amount[rows]),
    ))
    liquid = (amount[rows] >= 5000) & (flow[rows] > 0)
    today = changes[rows, -1]
    masks['reversal'][rows] = True  # 原反转信号由调用方提供，不参与宽基排名。
    masks['low_vol'][rows] = liquid & _daily_limit('low_vol', today) & (variance <= .015 ** 2 + 1e-12)
    masks['leader'][rows] = (liquid & _daily_limit('leader', today) & (gain >= .10 - 1e-12)
                             & (pullback >= .02 - 1e-12) & (pullback <= .10 + 1e-12))
    return factors, masks


def factor_matrix(changes, amount, flow, peer, eligible) -> np.ndarray:
    """返回 N×5 百分位矩阵，依次为低波、风险调整趋势（封顶 90）、净流入占比、同行强度、成交额。

    全部有效宽基股票参与排名，不按风格过滤。无效行保留原来的位置并全置零。
    """
    return _cross_section(changes, amount, flow, peer, eligible)[0]


def score_styles(changes, amount, flow, peer, eligible, reversal):
    """按五项等权计算各风格的分数，未入选的行置零。"""
    factors, masks = _cross_section(changes, amount, flow, peer, eligible)
    reversal = np.asarray(reversal, dtype=float)
    if reversal.shape != (len(factors),):
        raise ValueError('所有截面字段必须与股票数一致且为一维数组')
    masks['reversal'] &= reversal == 1
    scores = factors.mean(axis=1)
    return {style: (mask, np.where(mask, scores, 0.)) for style, mask in masks.items()}


def describe_ranking() -> str:
    return (
        '在信号日的有效宽基股票池内，对 20 日低波动、风险调整趋势、当日净流入占成交额比例、'
        '剔除个股后的同行涨幅分位和成交额分别计算百分位，五项等权，同值取平均秩。'
        '风险调整趋势用 20 日复合收益除以每日收益平方和的平方根，横截面超过第 90 百分位不再加分。'
        '原反转信号不另加交易额或净流入限制。低波和龙头均要求当日净流入为正且成交额至少 5000 万元。'
        '低波要求当日涨跌幅在 −2% 至 2% 之间，20 日收益总体标准差不超过 1.5%。'
        '龙头回调要求当日涨跌幅在 −4% 至 1% 之间，20 日累计上涨至少 10%，'
        '相对近 20 个收盘高点回撤 2% 至 10%。分数衡量相对排序，不能视为盈利概率。'
    )
