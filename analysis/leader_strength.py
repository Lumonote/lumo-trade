"""冻结名单内的同业领先度和行业持续性。行业划分及价格、资金均截至各自交易日。"""
from __future__ import annotations

import numpy as np


_WINDOW = 20
_MIN_PEERS = 10


def _rank(value, others):
    """相对其他样本的平均分位，同值各计半分。"""
    if not len(others):
        return .5
    diff = others - value
    return float(((diff < -1e-12).sum() + .5 * (np.abs(diff) <= 1e-12).sum()) / diff.size)


def _universe(p, t):
    """金额单位万元，采用当日可见的有效分类及近 20 个连续交易日。"""
    history = slice(t - _WINDOW + 1, t + 1)
    amount, changes = p['amount'][history], p['returns'][history]
    sector = p['industry'][t]
    return ((p['allowed'][t] == 1) & (sector > 0) & (sector < len(p['sectors']))
            & (sector == np.floor(sector)) & np.isfinite(p['flow'][t])
            & (amount[-1] >= 2000) & (amount.min(axis=0) > 0)
            & np.isfinite(amount).all(axis=0) & (amount.mean(axis=0, dtype=float) >= 4000)
            & np.isfinite(changes).all(axis=0) & (changes.min(axis=0) > -1))


def _cross_section(p, t, cols, groups, counts):
    """同一天全市场的五个个股特征及行业合计，不依赖当前入选哪些股票。"""
    returns = p['returns'][t - _WINDOW + 1:t + 1, cols]
    path = np.cumprod(1. + returns, axis=0, dtype=float)
    short = np.prod(1. + returns[-5:], axis=0, dtype=float) - 1
    long = path[-1] - 1
    amount, flow = p['amount'][t, cols].astype(float), p['flow'][t, cols].astype(float)
    values = np.column_stack((short, long, amount, flow / amount, path[-1] / path.max(axis=0)))
    parts = np.column_stack((short, long, returns[-1] > 0, flow, amount))
    totals = np.column_stack([np.bincount(groups, weights=v, minlength=len(counts)) for v in parts.T])
    sectors = np.zeros((len(counts), 4))
    live = counts >= _MIN_PEERS
    sectors[live, :3] = totals[live, :3] / counts[live, None]
    sectors[live, 3] = totals[live, 3] / totals[live, 4]
    return values, parts, totals, sectors


def _outperformance(p, t, col, group, active, counts, gains):
    """逐日使用当时属于目标行业的成员，行业与市场基准同时剔除目标股。"""
    past = slice(max(0, t - _WINDOW + 1), t + 1)
    valid = active[past, col]
    member = valid & (p['industry'][past, col] == group)
    own = np.where(valid, p['returns'][past, col], 0.)
    n = counts[past, group] - member
    m = counts[past].sum(axis=1) - valid
    peers = gains[past, group] - own * member
    market = gains[past].sum(axis=1) - own
    # 若没有行业外样本，或历史同行不足，按中性日处理且不连续计强。
    ready = (n >= _MIN_PEERS) & (m > n)
    stronger = ready & (peers * m - market * n > 1e-12 * n * m)
    misses = np.flatnonzero(~stronger)
    streak = len(stronger) - int(misses[-1]) - 1 if len(misses) else len(stronger)
    frequency = .5 + (stronger.sum() - ready.sum() * .5) / _WINDOW
    return float(frequency), streak


def features(p, rows) -> list[dict]:
    """按原名单、原顺序返回 0～1 的相对分数和近 20 日连续强于市场的天数。

    龙头分等权比较 5/20 日复合收益、成交额、净流入率和距 20 日收盘高点的相对位置。
    行业分等权比较剔除本股后的同行 5/20 日平均收益、当日上涨广度、净流入率及
    近 20 日跑赢市场的频率。同行少于 10 只时分数线性向 0.5 收缩。
    """
    if not rows:
        return []
    dates = {day: i for i, day in enumerate(p['days'])}
    codes = {code: j for j, code in enumerate(p['symbols'])}
    labels = p['sectors']
    if any(row['day'] not in dates for row in rows):
        raise ValueError('冻结名单日期不在行情面板内')
    days = [dates[row['day']] for row in rows]
    if any(a >= b for a, b in zip(days, days[1:])):
        raise ValueError('冻结名单日期须递增且不重复')
    active = np.zeros((days[-1] + 1, len(codes)), dtype=bool)
    counts = np.zeros((len(active), len(labels)), dtype=np.int64)
    gains = np.zeros_like(counts, dtype=float)
    output = []
    start = max(_WINDOW - 1, days[0] - _WINDOW + 1)
    for row, t in zip(rows, days):
        # 即使某日名单为空，仍须记录当日行业成员和涨幅，供以后连续性计算使用。
        for d in range(start, t + 1):
            active[d] = _universe(p, d)
            ids = p['industry'][d, active[d]].astype(int)
            counts[d] = np.bincount(ids, minlength=len(labels))
            gains[d] = np.bincount(ids, weights=p['returns'][d, active[d]], minlength=len(labels))
        start = max(_WINDOW - 1, t + 1)
        result = {}
        output.append(result)
        if not row['picks']:
            continue
        cols = np.flatnonzero(active[t])
        groups = p['industry'][t, cols].astype(int)
        if len(cols):
            values, parts, totals, sectors = _cross_section(p, t, cols, groups, counts[t])
        for code in row['picks']:
            col = codes.get(code)
            raw = p['industry'][t, col] if col is not None else 0
            group = int(raw) if 0 < raw < len(labels) and raw == int(raw) else 0
            record = dict(leader=.5, persistence=.5, streak=0, industry=str(labels[group]) if group else '')
            result[code] = record
            if col is None or not active[t, col] or counts[t, group] <= 1:
                continue
            i = np.searchsorted(cols, col)
            peers = groups == group
            peers[i] = False
            leader = _rank(values[i], values[peers])
            n = counts[t, group] - 1
            sums = totals[group] - parts[i]
            sector = np.r_[sums[:3] / n, sums[3] / sums[4]]
            others = counts[t] >= _MIN_PEERS
            others[group] = False
            relative = _rank(sector, sectors[others])
            frequency, streak = _outperformance(p, t, col, group, active, counts, gains)
            confidence = min(1., n / _MIN_PEERS)
            record.update(leader=float(.5 + confidence * (leader - .5)),
                          persistence=float(.5 + confidence * ((4 * relative + frequency) / 5 - .5)),
                          streak=streak)
    return output
