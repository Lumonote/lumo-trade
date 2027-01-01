"""按季训练的截面排名模型。日期轴应包含每个交易日，个股缺失收益须保留为 NaN。"""

from datetime import date
from itertools import groupby

import numpy as np
from scipy.stats import rankdata
from sklearn.ensemble import HistGradientBoostingRegressor
from threadpoolctl import threadpool_limits


_MIN_DAYS = 100
_WINDOW = 252
_MAX_SAMPLES = 60_000
_SEED = 42


def _percentiles(values):
    if len(values) == 1:
        return np.array([0.5], dtype=np.float32)
    return ((rankdata(values, method="average") - 1) / (len(values) - 1)).astype(np.float32)


def _eligible(features, valid):
    # 仅使用信号日可知的信息。不可用未来是否停牌筛选预测对象。
    return np.flatnonzero(valid & ((features >= 0) & (features <= 1)).all(axis=1))


def _labels(features, returns, valid, day):
    """D+1 收盘买入，D+6 收盘计价。先在完整有效截面排名，再抽样。"""
    cols = _eligible(features[day], valid[day])
    window = returns[day + 2:day + 7, cols]
    if len(window) != 5:
        raise ValueError("五日标签尚未完整实现")
    usable = (np.isfinite(window) & (window >= -1)).all(axis=0)
    cols = cols[usable]
    if len(cols) < 2:
        return None
    growth = np.prod(1.0 + window[:, usable].astype(np.float64), axis=0)
    return cols, _percentiles(growth)


def _fit(features, labels):
    # 限制单日采样量，避免候选数量较大的交易日主导训练。
    rng = np.random.default_rng(_SEED)
    quota = _MAX_SAMPLES // len(labels)
    count = sum(min(quota, len(cols)) for cols, _ in labels.values())
    x = np.empty((count, features.shape[2]), dtype=np.float32)
    y = np.empty(count, dtype=np.float32)
    pos = 0
    for day, (cols, ranks) in labels.items():
        if len(cols) > quota:
            sample = rng.choice(len(cols), size=quota, replace=False)
            cols, ranks = cols[sample], ranks[sample]
        end = pos + len(cols)
        x[pos:end] = features[day, cols]
        y[pos:end] = ranks
        pos = end
    model = HistGradientBoostingRegressor(
        learning_rate=0.08, max_iter=32, max_depth=3, max_leaf_nodes=8,
        max_bins=63, min_samples_leaf=30, l2_regularization=2.0,
        early_stopping=False, random_state=_SEED,
    )
    return model.fit(x, y), count


def predict(features, returns, days, valid):
    """返回逐日分位分数及训练日志，未预测位置为 NaN。

    每季初回看最近 252 个已可计算标签的信号日，至少需要 100 个有效截面。
    2026 年统一在年初拟合一次，之后不再用当年标签重训。
    """
    features, returns, valid = map(np.asarray, (features, returns, valid))
    if (features.ndim != 3 or not features.shape[2] or features.shape[0] != len(days)
            or features.shape[:2] != returns.shape or valid.shape != returns.shape
            or valid.dtype.kind != "b"):
        raise ValueError("特征、收益、日期和布尔候选掩码的维度或类型不匹配")
    dates = [date.fromisoformat(day) for day in days]
    if (any(d.year < 2023 or d.year > 2026 for d in dates)
            or any(a >= b for a, b in zip(dates, dates[1:]))):
        raise ValueError("交易日须在 2023 至 2026 年内严格递增")

    def period(i):
        d = dates[i]
        return d.year, 0 if d.year == 2026 else (d.month - 1) // 3

    scores = np.full(returns.shape, np.nan, dtype=np.float32)
    labels = {}
    log = []
    next_signal = 0
    with threadpool_limits(limits=1):
        for (year, _), group in groupby(range(len(days)), key=period):
            indices = list(group)
            start = indices[0]
            # 当 D + 6 < start 时，整个标签窗口才已在本期开始前结束。
            stop = start - 6
            if stop < _MIN_DAYS:
                continue
            first = max(0, stop - _WINDOW)
            labels = {d: pair for d, pair in labels.items() if d >= first}
            for d in range(max(next_signal, first), stop):
                pair = _labels(features, returns, valid, d)
                if pair is not None:
                    labels[d] = pair
            next_signal = stop
            if len(labels) < _MIN_DAYS:
                continue
            model, count = _fit(features, labels)
            log.append({
                "train_start": days[min(labels)], "train_end": days[max(labels)],
                "label_end": days[max(labels) + 6], "train_days": len(labels),
                "predict_start": days[start], "predict_end": days[indices[-1]],
                "samples": count, "frozen": year == 2026,
            })
            for day in indices:
                cols = _eligible(features[day], valid[day])
                if len(cols):
                    scores[day, cols] = _percentiles(model.predict(features[day, cols]))
    return scores, log
