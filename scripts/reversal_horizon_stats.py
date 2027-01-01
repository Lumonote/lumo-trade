"""在同一组交易日上比较 6 日与其他持有期，保留全部空仓日。"""
from datetime import date
from itertools import product

import numpy as np


def _bootstrap(delta, length, draws, rng):
    """用循环前缀和抽取连续区块，32 列共用同一组抽样日期。"""
    n, p = delta.shape
    count, tail = divmod(n, length)
    centered = delta - delta.mean(axis=0)
    sums = np.vstack((np.zeros(p), np.cumsum(np.vstack((centered, centered[:length])), axis=0)))
    blocks = sums[length:length+n] - sums[:n]
    errors = np.zeros((draws, p))
    for _ in range(count):
        errors += blocks[rng.integers(n, size=draws)]
    if tail:
        starts = rng.integers(n, size=draws)
        errors += sums[starts+tail] - sums[starts]
    errors /= n
    se = errors.std(axis=0, ddof=1)
    fixed = (se < 1e-15) | (np.ptp(delta, axis=0) < 1e-15)
    errors[:, fixed] = 0.
    se[fixed] = 0.
    scaled = np.divide(errors, se, out=np.zeros_like(errors), where=se>0)
    critical = float(np.quantile(np.abs(scaled).max(axis=1), .95))
    lo, hi = np.quantile(errors, [.025, .975], axis=0)
    return critical, lo, hi, se


def analyze(rows, *, draws=5000, seed=42):
    """输入 4 种成交时点 × 9 个周期。输出单位为每天的对数收益差，小数乘一万为基点。"""
    if len(rows) != 36 or type(draws) is not int or draws < 4000:
        raise ValueError('需 36 组净值，且至少重采样 4000 次')
    dates = list(rows[0]['dates'])
    if (len(dates) <= 20 or any(date.fromisoformat(d).isoformat() != d for d in dates)
            or any(a >= b for a, b in zip(dates, dates[1:]))):
        raise ValueError('日期必须严格递增且超过最长区块的 20 日')
    returns = {}
    names = {}
    for row in rows:
        b, s, h = row['buy'], row['sell'], row['period']
        key = b, s, h
        if key in returns or type(h) is not int or h not in range(2, 11):
            raise ValueError('持有期重复或不在 2 至 10 日')
        if b not in ('open','close') or s not in ('open','close'):
            raise ValueError('买卖时点无效')
        if list(row['dates']) != dates:
            raise ValueError('不同策略的交易日期不一致')
        nav = np.asarray(row['nav'], dtype=float)
        if nav.shape != (len(dates),) or not np.isfinite(nav).all() or (nav <= 0).any() or nav[0] != 1:
            raise ValueError('净值需从 1 开始，每日一条有限正值')
        returns[key] = np.diff(np.log(nav), prepend=0.)
        if h == 6:
            names[b,s] = row['name']

    comparisons, columns = [], []
    for b, s in product(('open','close'), repeat=2):
        for h in range(2, 11):
            if h == 6:
                continue
            diff = returns[b,s,6] - returns[b,s,h]
            columns.append(diff)
            comparisons.append(dict(name=names[b,s], buy=b, sell=s, period=h,
                                    mean=float(diff.mean()), blocks={}))
    delta = np.column_stack(columns)
    critical = {}
    rng = np.random.default_rng(seed)
    for length in (10, 20):
        c, lower, upper, se = _bootstrap(delta, length, draws, rng)
        critical[str(length)] = c
        for i, item in enumerate(comparisons):
            avg, err = item['mean'], float(se[i])
            item['blocks'][str(length)] = dict(low=avg+float(lower[i]), high=avg+float(upper[i]),
                                                sim_low=avg-c*err, sim_high=avg+c*err, se=err)
    return dict(days=len(dates), start=dates[0], end=dates[-1], draws=draws, seed=seed,
                comparisons=comparisons, critical=critical, notes=[
                    '按 6 日减同买卖时点的其他周期计算日均对数收益差，含首日零收益和全部空仓日。单位为小数，乘 10000 转为基点。',
                    '所有列配对抽取同一组循环连续区块，末块截至原长度。low/high 是逐对探索性 95% 百分位区间。',
                    'sim_low/sim_high 用本组块长下 32 列标准化重采样误差绝对值最大值的 95% 分位数构造近似同时区间。零方差列区间退化为点。',
                    '两种块长分别计算，未调整跨块长选优或过去试验。仅衡量本段历史内的不确定性，不能当作样本外验证。',
                ])
