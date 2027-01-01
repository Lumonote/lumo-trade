"""市场环境指标。输入为含预热日的逐日面板，输出从 2023 年首个交易日起按日对齐。"""
from __future__ import annotations

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view


def _lag(values, periods):
    previous = np.full(len(values), np.nan)
    previous[periods:] = values[:-periods]
    return previous


def _mean(values, periods):
    result = np.full(len(values), np.nan)
    if len(values) >= periods:
        result[periods - 1:] = sliding_window_view(values, periods).mean(axis=1)
    return result


def _ratio(values, base):
    return np.divide(values, base, out=np.full(len(values), np.nan), where=base > 0)


def _breadth20(changes, active):
    # 只按实际交易日连续的 20 个收益连乘。窗口内的除权用当日正式参考价处理。
    breadth = np.full(len(changes), np.nan)
    if len(changes) >= 20:
        gross = sliding_window_view(1. + changes, 20, axis=0).prod(axis=-1)
        valid = active[19:] & np.isfinite(gross) & (gross > 0)
        breadth[19:] = _ratio((valid & (gross > 1. + 1e-12)).sum(axis=1), valid.sum(axis=1))
    return breadth


def _industry_flow(labels, sector, net, matched):
    # 行业编号 0 表示未分类，仍保留在全市场的资金及成交额统计中。
    valid = matched & (sector > 0) & (sector < len(labels))
    amounts = np.bincount(sector[valid].astype(int), weights=net[valid], minlength=len(labels))
    positive = np.flatnonzero(amounts > 0)
    if not len(positive):
        return 0., []
    top = positive[np.argsort(-amounts[positive], kind='stable')[:5]]
    return float(amounts[top].sum() / amounts[positive].sum()), [str(labels[i]) for i in top]


def indicators(p) -> list[dict]:
    """均线与收益截至当日，量能比较基准截至昨日。所有比例为小数，缺窗口或分母返回 None。

    样本为面板内当日有交易的非 ST 股票。资金覆盖按股票数计算，净流入比例按
    同时具备成交额和资金数据的样本汇总。申万二级行业集中度仅计当日可识别的行业。
    """
    days = p['days']
    index = np.asarray(p['market'], dtype=float)
    close, ref = p['close'], p['ref']
    amount, net = p['amount'], p['flow']
    changes = p['returns']
    active = ((p['allowed'] == 1) & np.isfinite(close) & (close > 0)
              & np.isfinite(ref) & (ref > 0) & np.isfinite(changes))
    count = active.sum(axis=1)
    breadth = _ratio((active & (changes > 0)).sum(axis=1), count)
    upper, lower = p['upper'], p['lower']
    # 归档用 1,000,000 和 0.01 作为无限价日上下界，不能把这种下界当跌停。
    limited = (active & (upper < 1_000_000) & (upper > ref) & (ref > lower) & (lower > 0))
    up = (limited & (np.abs(close - upper) < 1e-6)).sum(axis=1)
    down = (limited & (np.abs(close - lower) < 1e-6)).sum(axis=1)
    priced = active & np.isfinite(amount) & (amount > 0)
    matched = priced & np.isfinite(net)
    turnover = amount.sum(axis=1, dtype=float, where=priced)
    matched_amount = amount.sum(axis=1, dtype=float, where=matched)
    matched_flow = net.sum(axis=1, dtype=float, where=matched)
    ma60 = _mean(index, 60)
    series = dict(index=index, ma20=_mean(index, 20), ma60=ma60, ma120=_mean(index, 120),
                  ret5=_ratio(index, _lag(index, 5)) - 1,
                  ret20=_ratio(index, _lag(index, 20)) - 1,
                  ret60=_ratio(index, _lag(index, 60)) - 1,
                  slope=_ratio(ma60, _lag(ma60, 10)) - 1,
                  breadth=breadth, breadth5=_mean(breadth, 5), breadth20=_breadth20(changes, active),
                  turnover=_ratio(turnover, _lag(_mean(turnover, 20), 1)),
                  flow=_ratio(matched_flow, matched_amount), coverage=_ratio(matched.sum(axis=1), count))
    output = []
    for t, day in enumerate(days):
        if day < '2023-01-01':
            continue
        concentration, leaders = _industry_flow(p['sectors'], p['industry'][t], net[t], matched[t])
        values = {k: float(x[t]) if np.isfinite(x[t]) else None for k, x in series.items()}
        output.append(dict(day=str(day), count=int(count[t]), limit_up=int(up[t]),
                           limit_down=int(down[t]), concentration=concentration, leaders=leaders, **values))
    return output
