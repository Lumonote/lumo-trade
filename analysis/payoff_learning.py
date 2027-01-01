"""在每日龙头行业榜中，分开估计五日净胜率、条件盈亏和持仓期收盘浮亏。"""

from itertools import groupby

import numpy as np
from sklearn.linear_model import LogisticRegression, Ridge
from threadpoolctl import threadpool_limits

from analysis.rebound_learning import _features, _period


COST = .003
MIN_DAYS = 20
MIN_CLASS = 20


def _inputs(p, t, cols, records):
    # 榜内分位保留相对排序，补充绝对波动和超额幅度，以区分不同市场环境。
    ranks = _features(p, t, cols, records)
    r = p['returns'][t-19:t+1, cols]
    vol = r.std(axis=0)
    downside = np.sqrt(np.mean(np.minimum(r, 0.) ** 2, axis=0))
    extras = np.column_stack((
        np.tanh(vol / .04), np.tanh(downside / .03),
        .5 + .5*np.tanh([s['excess5'] / .05 for s in records]),
        .5 + .5*np.tanh([s['excess20'] / .10 for s in records]),
    ))
    extras[~np.isfinite(extras)] = .5
    return np.column_stack((ranks, extras))


def _targets(p, t, cols):
    """D+1 收盘买入。每个潜在收盘卖点只扣一次往返成本，MAE 不含日内低点。"""
    entry = p['close'][t+1, cols]
    r = p['returns'][t+2:t+7, cols]
    if len(r) != 5:
        raise ValueError('五日收益标签未成熟')
    ok = np.isfinite(entry) & (entry > 0) & (np.isfinite(r) & (r >= -1)).all(axis=0)
    net = np.cumprod(1. + r[:, ok].astype(float), axis=0) - 1. - COST
    return ok, net[-1], np.maximum(0., -net.min(axis=0))


def _magnitude(x, y):
    # 仅用训练期的条件分布估计上界，限制少量极端收益对幅度的影响。
    cap = np.quantile(y, .99)
    clipped = np.minimum(y, cap)
    model = Ridge(alpha=20., solver='cholesky').fit(x, clipped)
    return model, clipped.mean(), cap


def _fit(history):
    if len(history) < MIN_DAYS:
        return None
    _, features, returns, adverse = zip(*history)
    x, y = np.vstack(features), np.concatenate(returns)
    won = y > 0.
    if min(won.sum(), (~won).sum()) < MIN_CLASS:
        return None
    classifier = LogisticRegression(C=.1, max_iter=250, tol=1e-7).fit(x, won)
    return (classifier, won.mean(), _magnitude(x[won], y[won]),
            _magnitude(x[~won], -y[~won]), _magnitude(x, np.concatenate(adverse)))


def _estimate(model, x, codes):
    if model is None:
        # 占位值只用于保持同一输出结构，不参与模型筛选。
        return {c: dict(win=.5, gain=.03, loss=.03, ratio=1., edge=0., mae=.03, ready=False)
                for c in codes}
    classifier, prior, *amplitudes = model
    win = .8 * classifier.predict_proba(x)[:, 1] + .2 * prior
    gain, loss, mae = [np.maximum(.001, np.minimum(cap, .8*m.predict(x) + .2*mean))
                       for m, mean, cap in amplitudes]
    # 持仓期包含到期日，预期最大浮亏不能低于无条件到期亏损。
    mae = np.maximum(mae, (1. - win) * loss)
    output = {}
    values = np.column_stack((win, gain, loss, mae)).tolist()
    for c, (w, g, risk, a) in zip(codes, values, strict=True):
        output[c] = dict(win=w, gain=g, loss=risk, ratio=g/risk, edge=w*g-(1.-w)*risk,
                         mae=a, ready=True)
    return output


def predict(p, rows, info):
    """返回逐日个股预测字典列表、训练日志。未满足样本要求时 ready=False。

    单位为小数。每季初仅拟合已于上季末实现的标签，2026 年全年冻结模型。
    胜率和幅度预测向各自训练均值收缩 20%，幅度设 0.1% 下限以稳定比值。
    """
    calendar = p['days']
    dates = {day: i for i, day in enumerate(calendar)}
    symbols = {code: j for j, code in enumerate(p['symbols'])}
    days = [row['day'] for row in rows]
    if (len(rows) != len(info) or days != sorted(set(days))
            or any(day not in dates for day in days)):
        raise ValueError('榜单、行情日期或特征未对齐')

    history, panels, scores, log = [], [], [], []
    cursor = 0
    with threadpool_limits(limits=1):
        for start, group in groupby(range(len(rows)), key=lambda i: _period(days[i])):
            indices = list(group)
            while cursor < len(panels):
                t, cols, x = panels[cursor]
                if t+6 >= len(calendar) or calendar[t+6] >= start:
                    break
                ok, ret, mae = _targets(p, t, cols)
                if len(ret):
                    history.append((t, x[ok], ret, mae))
                cursor += 1
            model = _fit(history)
            if model is not None:
                log.append(dict(state='盈亏比', train_days=len(history),
                                samples=sum(len(h[2]) for h in history),
                                train_start=calendar[history[0][0]], train_end=calendar[history[-1][0]],
                                label_end=calendar[history[-1][0]+6], predict_start=days[indices[0]],
                                predict_end=days[indices[-1]], frozen=start.startswith('2026')))
            for i in indices:
                codes = rows[i]['picks']
                if len(codes) != len(set(codes)) or set(codes) != set(info[i]):
                    raise ValueError('龙头榜代码重复或与特征不匹配')
                if not codes:
                    scores.append({})
                    continue
                t = dates[days[i]]
                cols = np.array([symbols[c] for c in codes])
                x = _inputs(p, t, cols, [info[i][c] for c in codes])
                panels.append((t, cols, x))
                scores.append(_estimate(model, x, codes))
    return scores, log
