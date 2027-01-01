"""按已结束的一年选择配置，再对两条同日净值曲线作配对检验。

选参只读取传入的训练报告。训练窗与之后的评估窗由调用方按时间隔离。
"""
from __future__ import annotations

import math

import numpy as np


MIN_TRADES = 30
MIN_EXPOSURE = .05
BLOCK = 20
DRAWS = 5000
SEED = 42


def describe_selection() -> str:
    return (
        '仅用此前完整一年的训练报告。至少平仓30笔且平均资金利用率达到5%的配置参与评分比较。'
        '分数为100 ×（账户收益率 − 0.75 × 最大回撤绝对值 + 0.10 ×（盈利段占比 − 0.5）），'
        '各比率均用小数。将交易日按时间等分四段，余数从第一段起各多分一天。'
        '以首日前净值到段末净值的增量严格大于零为盈利，第一段以1为基数，少于四日不加减一致性分。'
        '选取最高分，若无配置满足门槛则选平仓笔数最多的配置。同分或回退时同笔数均按预定顺序取首个。'
    )


def _curve(report):
    curve = report['curve']
    if not curve:
        raise ValueError('净值曲线不能为空')
    dates = [point['day'] for point in curve]
    if any(x >= y for x,y in zip(dates, dates[1:])):
        raise ValueError('交易日须严格递增且唯一')
    values = np.asarray([point['nav'] for point in curve], dtype=float)
    if values.ndim != 1 or not np.isfinite(values).all() or (values <= 0).any():
        raise ValueError('净值须为有限正数')
    return dates, values


def _score(summary, values):
    ret, dd = summary['account_return'], summary['max_dd']
    if not math.isfinite(ret) or not math.isfinite(dd):
        raise ValueError('收益和最大回撤须为有限数')
    consistency = 0.
    if len(values) >= 4:
        # 第一段从初始本金起算。各段间承接上一段期末，保留跨段的持仓损益。
        ends = [1.] + [part[-1] for part in np.array_split(values, 4)]
        positive = sum(hi > lo for lo,hi in zip(ends, ends[1:]))
        consistency = .1 * (positive/4 - .5)
    return float(100 * (ret - .75 * abs(dd) + consistency))


def score(report: dict) -> float:
    """给出原始分数。成交笔数和资金利用率门槛由 select_config 单独检查。"""
    return _score(report['summary'], _curve(report)[1])


def select_config(candidates: list[dict]) -> int:
    """返回固定顺序的下标，训练窗不同的报告不允许混合选优。"""
    if not candidates:
        raise ValueError('候选配置不能为空')
    expected = None
    eligible, counts = {}, []
    for i, report in enumerate(candidates):
        days, values = _curve(report)
        if expected is None:
            expected = days
        elif days != expected:
            raise ValueError('候选配置的训练交易日不一致')
        summary = report['summary']
        n, exposure = summary['n'], summary['capital_utilization']
        if type(n) is not int or n < 0 or not math.isfinite(exposure) or exposure < 0:
            raise ValueError('平仓笔数或资金利用率无效')
        counts.append(n)
        if n >= MIN_TRADES and exposure >= MIN_EXPOSURE:
            eligible[i] = _score(summary, values)
    if eligible:
        return max(eligible, key=eligible.get)
    return max(range(len(counts)), key=counts.__getitem__)


def paired(before: dict, after: dict) -> dict:
    """后减前的日均对数收益差和 95% 循环分块百分位区间，单位 bp/日。

    每日成对相减后抽样，保留空仓日与块内的时间依赖。区间只描述该段历史，
    未校正多次选参或市场制度变化，也不独立验证未来表现。
    """
    days, base = _curve(before)
    other, target = _curve(after)
    if days != other:
        raise ValueError('配对曲线的交易日不一致')
    n = len(days)
    if n <= BLOCK:
        raise ValueError('交易日数须超过20日，否则无法估计整块重采样的误差')
    diff = 10000 * np.diff(np.log(target)-np.log(base), prepend=0.)
    # 循环窗口前缀和，整块与尾块均独立抽起点，最后一块只取不足20日的余数。
    prefix = np.cumsum(np.r_[0., diff, diff[:BLOCK-1]])
    count, tail = divmod(n, BLOCK)
    rng = np.random.default_rng(SEED)
    starts = rng.integers(n, size=(DRAWS, count + int(tail > 0)))
    full = starts[:, :count]
    totals = (prefix[full+BLOCK] - prefix[full]).sum(axis=1)
    if tail:
        last = starts[:, -1]
        totals += prefix[last+tail] - prefix[last]
    low, high = np.quantile(totals/n, [.025, .975])
    return dict(mean=float(diff.mean()), low=float(low), high=float(high))
