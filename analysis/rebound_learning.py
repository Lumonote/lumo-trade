"""按市场状态独立拟合龙头榜内的五日相对收益，不读取榜外股票的行情。"""

from collections import Counter
from datetime import date
from itertools import groupby

import numpy as np
from scipy.stats import rankdata
from sklearn.linear_model import Ridge
from threadpoolctl import threadpool_limits


STATES = ('上涨', '震荡', '下跌', '反弹')
MIN_DAYS = 18


def _rank(values):
    """按列计算当日榜内分位，并列取平均，缺失因子或单个候选取中性分。"""
    ranks = rankdata(values, axis=0, method='average', nan_policy='omit')
    span = np.isfinite(ranks).sum(axis=0) - 1
    return np.divide(ranks - 1, span, out=np.full_like(ranks, .5, dtype=float),
                     where=(span > 0) & np.isfinite(ranks))


def _features(p, t, cols, records):
    sectors = Counter(r['industry'] for r in records if r['industry'])
    base = [[-r['original'], r['leader'], r['persistence'], r['streak'],
             r['excess5'], r['excess20'], r['strength'],
             sectors[r['industry']] if r['industry'] else np.nan] for r in records]
    if t < 19:
        raise ValueError('榜内量价因子需要至少20个交易日行情')
    ret = p['returns'][t-19:t+1, cols]
    amount = p['amount'][t-19:t+1, cols].astype(float)
    fast, slow = amount[-5:].mean(axis=0), amount.mean(axis=0)
    with np.errstate(divide='ignore', invalid='ignore'):
        x = np.column_stack((base, ret[-1], ret.std(axis=0),
                             amount[-1] / fast, fast / slow))
    x[~np.isfinite(x)] = np.nan
    return _rank(x)


def _target(p, t, cols):
    # 买入日须有收盘价。只复合 D+2 至 D+6 的复权收益，停牌缺失不补零。
    close = p['close'][t+1, cols]
    window = p['returns'][t+2:t+7, cols]
    ok = np.isfinite(close) & (close > 0) & (np.isfinite(window) & (window >= -1)).all(axis=0)
    if ok.sum() < 2:
        return None
    growth = np.prod(1. + window[:, ok].astype(float), axis=0)
    return ok, _rank(growth)


def _period(day):
    d = date.fromisoformat(day)
    if not 2023 <= d.year <= 2026:
        raise ValueError('信号日须在2023至2026年内')
    month = 1 if d.year == 2026 else 1 + 3 * ((d.month - 1) // 3)
    return date(d.year, month, 1).isoformat()


def predict(p, rows, states, info):
    """逐季返回每日代码分位字典和实际拟合日志，2026 全年使用年初模型。

    训练按信号日状态分组，至少 18 个已成熟的有效截面才拟合，否则保留原排名。
    预测期第一天之前已实现的标签也必须早于该期日历起点，允许输入跳过无榜日期。
    """
    calendar = p['days']
    dates = {day: i for i, day in enumerate(calendar)}
    symbols = {code: j for j, code in enumerate(p['symbols'])}
    days = [r['day'] for r in rows]
    if (len(states) != len(rows) or len(info) != len(rows) or set(states) - set(STATES)
            or days != sorted(set(days)) or any(day not in dates for day in days)):
        raise ValueError('信号日期、行情、市场状态或榜内特征未对齐')

    # 仅缓存每期榜上股票的截面，标签按到期顺序在下一次拟合前计算。
    history = {state: [] for state in STATES}
    panels = []
    cursor = 0
    scores, log = [], []
    with threadpool_limits(limits=1):
        for start, group in groupby(range(len(days)), key=lambda i: _period(days[i])):
            indices = list(group)
            while cursor < len(panels):
                t, cols, x = panels[cursor]
                if t + 6 >= len(calendar) or calendar[t+6] >= start:
                    break
                target = _target(p, t, cols)
                if target is not None:
                    ok, y = target
                    history[states[cursor]].append((t, x[ok], y))
                cursor += 1

            models = {}
            # 即使本季不会出现某种状态，也按相同标准拟合，避免偷看未来状态。
            for state, samples in history.items():
                if len(samples) < MIN_DAYS:
                    continue
                ticks, features, labels = zip(*samples)
                y = np.concatenate(labels)
                models[state] = Ridge(alpha=10., solver='cholesky').fit(np.vstack(features), y)
                log.append(dict(state=state, train_days=len(samples), samples=len(y),
                                train_start=calendar[ticks[0]], train_end=calendar[ticks[-1]],
                                label_end=calendar[ticks[-1]+6], predict_start=days[indices[0]],
                                predict_end=days[indices[-1]], frozen=start.startswith('2026')))

            for i in indices:
                codes = rows[i]['picks']
                if len(codes) != len(set(codes)) or set(codes) != set(info[i]):
                    raise ValueError('龙头榜代码重复或与特征不匹配')
                cols = np.asarray([symbols[c] for c in codes], dtype=int)
                t = dates[days[i]]
                x = (_features(p, t, cols, [info[i][c] for c in codes])
                     if codes else np.empty((0, 12)))
                panels.append((t, cols, x))
                model = models.get(states[i])
                ranks = x[:, 0] if model is None or not codes else _rank(model.predict(x))
                scores.append(dict(zip(codes, ranks.tolist())))
    return scores, log
