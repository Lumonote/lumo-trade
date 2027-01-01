"""个股相对脆弱度。只使用信号收盘及此前信息，不根据持仓盈亏定级。"""
from __future__ import annotations

import numpy as np


def _peer_day(p, t, out):
    """当日可交易、非 ST 的同行等权收益，每只股票均先扣除自己。"""
    groups = p['industry'][t]
    change = p['returns'][t]
    amount = p['amount'][t]
    valid = ((p['allowed'][t] == 1) & (groups > 0) & (groups < len(p['sectors']))
             & (groups == np.floor(groups)) & np.isfinite(change) & (change > -1)
             & np.isfinite(amount) & (amount > 0))
    labels = groups[valid].astype(int)
    n = np.bincount(labels)[labels] - 1
    other = np.bincount(labels, weights=change[valid])[labels] - change[valid]
    out[valid] = np.divide(other, n, out=np.full(len(n), np.nan), where=n >= 10)


def _scores(p, t, cols, peers):
    index = np.asarray(p['market'][t-5:t+1], dtype=float)
    if not np.isfinite(index).all() or (index <= 0).any():
        return np.zeros(len(cols))
    sector = peers[:, cols]
    stock = p['returns'][t-4:t+1, cols]
    market = index[1:] / index[:-1] - 1
    # 前收采用面板已校正的除权参考价，不能用未复权收盘价相除。
    value = (1. + stock).prod(axis=0)
    peer_value = (1. + sector).prod(axis=0)
    gap = np.minimum(index[-1] / index[0], peer_value) - value
    valid = (np.isfinite(sector).all(axis=0) & (value < 1 - 1e-12)
             & (gap >= .02 - 1e-12))
    # 按十分之一累加，0.6 和 0.8 分档边界不依赖浮点加法顺序。
    points = 3 + 2 * (gap >= .05 - 1e-12)
    weak = (stock < 0) & (stock < sector - 1e-12) & (stock < market[:, None] - 1e-12)
    points += 3 * (weak.sum(axis=0) >= 3)
    money = p['flow'][t-2:t+1, cols]
    points += (np.isfinite(money).all(axis=0) & ((money < 0).sum(axis=0) >= 2)
               & (money.sum(axis=0, dtype=float) < 0))
    if t >= 20:
        amount = p['amount'][t-20:t, cols]
        points += ((stock[-1] <= -.02 + 1e-12) & np.isfinite(amount).all(axis=0)
                   & (amount > 0).all(axis=0)
                   & (p['amount'][t, cols] >= 1.5 * amount.mean(axis=0, dtype=float)))
    return np.where(valid, points / 10., 0.)


def risk_scores(p, rows) -> list[dict[str, float]]:
    """每日覆盖本期及前 16 期名单并集。无有效五日两组对照时返回 0。

    5 日累计下跌且相对沪深 300 和同行均落后至少 2 个百分点得 0.3，均落后
    至少 5 个百分点另加 0.2。至少 3 日下跌并同时跑输两者加 0.3。近 3 日
    至少 2 日净流出且合计为负加 0.1。当日跌幅至少 2% 且成交额达到此前
    20 日均值的 1.5 倍加 0.1。无资金或量能证据不加相应分数。
    """
    dates = {day: i for i, day in enumerate(p['days'])}
    symbols = {code: col for col, code in enumerate(p['symbols'])}
    # 五行环形缓冲区，避免为长区间保留全市场所有同行收益。
    recent = np.full((5, len(symbols)), np.nan)
    previous = -1
    results = []
    for i, row in enumerate(rows):
        t = dates.get(row['day'])
        if t is None or t <= previous:
            raise ValueError('名单日期须在交易日历内，且严格递增')
        for d in range(max(previous + 1, t - 4), t + 1):
            recent[d % 5].fill(np.nan)
            _peer_day(p, d, recent[d % 5])
        previous = t
        result = dict.fromkeys((c for r in rows[max(0, i-16):i+1] for c in r['picks']), 0.)
        codes = [code for code in result if code in symbols]
        if t >= 5 and codes:
            cols = [symbols[code] for code in codes]
            peers = recent[np.arange(t - 4, t + 1) % 5]
            result.update(zip(codes, _scores(p, t, cols, peers).tolist()))
        results.append(result)
    return results
