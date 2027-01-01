"""用信号收盘时已知的市场和龙头榜信息，逐季估计反弹延续概率。"""
from itertools import groupby

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from analysis.rebound_learning import _period


MIN_DAYS = 40


def _diffusion(p, t):
    """当日有至少五只有效非 ST 成员的申万二级行业中，等权上涨的行业占比。"""
    sector, change = p['industry'][t], p['returns'][t]
    valid = ((p['allowed'][t] == 1) & np.isfinite(change) & (change >= -1)
             & np.isfinite(sector) & (sector > 0) & (sector < len(p['sectors'])))
    ids = sector[valid].astype(int)
    count = np.bincount(ids)
    active = count >= 5
    if not active.any():
        return np.nan
    gains = np.bincount(ids, weights=change[valid])
    return float(np.mean(gains[active] > 0))


def _target(market, t):
    # D+1 收盘入场，不包含信号日至入场日的涨跌。退出时仍上涨且多数日站稳。
    window = np.asarray(market[t+1:t+7], dtype=float)
    if len(window) != 6 or not np.all(np.isfinite(window) & (window > 0)):
        return None
    return int(window[-1] > window[0] and np.sum(window[1:] > window[0]) >= 3)


def _observations(p, ticks, indicators, features):
    market = np.asarray(p['market'], dtype=float)
    flows = np.asarray([d['flow'] for d in indicators], dtype=float)
    diffusion = np.asarray([_diffusion(p, t) for t in ticks])
    vectors, forecasts = [], []
    for i, (t, d, board) in enumerate(zip(ticks, indicators, features, strict=True)):
        today = diffusion[i]
        prices = market[max(0, t-4):t+1]
        priced = len(prices) == 5 and np.all(np.isfinite(prices) & (prices > 0))
        if priced and d['index'] != prices[-1]:
            raise ValueError('沪深300收盘与信号日指标不一致')
        confirm = (priced and prices[-1] > prices.mean()
                   and np.sum(np.diff(prices[-4:]) > 0) >= 2 and today >= .5)
        forecasts.append(dict(prob=.5, ready=False, diffusion=float(today) if np.isfinite(today) else 0.,
                              confirm=bool(confirm)))
        if not priced or i < 5 or not d['ma60'] or d['ma60'] <= 0:
            vectors.append(None)
            continue
        weak = float(prices[-1] < d['ma60'])
        flow = flows[i-2:i+1].mean()
        spread = diffusion[i-2:i+1].mean()
        strength = np.mean([r['strength'] for r in board.values()]) if board else .5
        # 弱势日也共享全市场样本，另以交互项估计弱势下资金和行业扩散的差异。
        x = np.asarray([prices[-1]/d['ma60']-1, d['ret5'], prices[-1]/prices.mean()-1,
                        confirm, flow, flow-flows[i-5:i-2].mean(), today, spread, strength,
                        weak, weak*flow, weak*(spread-.5)], dtype=float)
        vectors.append(x if np.isfinite(x).all() else None)
    return vectors, forecasts


def predict(p, indicators, features):
    """返回逐日观测和实际训练记录。全状态合并，至少 40 个双类成熟样本才启用。

    只在预测季度开始前生成已经实现的标签。2026 年共用年初模型和标准化参数。
    不具备预测条件时 ready=False，prob=.5，不应据此触发交易。
    """
    calendar = p['days']
    days = [d['day'] for d in indicators]
    if not days and not features:
        return [], []
    dates = {day: t for t, day in enumerate(calendar)}
    offset = dates.get(days[0]) if days else None
    if (len(features) != len(days) or offset is None or calendar != sorted(set(calendar))
            or calendar[offset:offset+len(days)] != days):
        raise ValueError('信号、榜内特征和行情日历未对齐')
    ticks = range(offset, offset+len(days))
    vectors, forecasts = _observations(p, ticks, indicators, features)
    history, labels, log = [], [], []
    cursor = 0
    with threadpool_limits(limits=1):
        for start, group in groupby(range(len(days)), key=lambda i: _period(days[i])):
            indices = list(group)
            while cursor < indices[0]:
                t = ticks[cursor]
                if t+6 >= len(calendar) or calendar[t+6] >= start:
                    break
                y = _target(p['market'], t)
                if y is not None and vectors[cursor] is not None:
                    history.append(cursor)
                    labels.append(y)
                cursor += 1
            if len(history) < MIN_DAYS or len(set(labels)) < 2:
                continue
            model = make_pipeline(StandardScaler(), LogisticRegression(C=.05, max_iter=500))
            model.fit(np.vstack([vectors[i] for i in history]), labels)
            log.append(dict(state='反弹延续', train_days=len(history), samples=len(labels),
                            train_start=days[history[0]], train_end=days[history[-1]],
                            label_end=calendar[ticks[history[-1]]+6], predict_start=days[indices[0]],
                            predict_end=days[indices[-1]], frozen=start.startswith('2026')))
            for i in indices:
                if vectors[i] is not None:
                    prob = model.predict_proba(vectors[i][None, :])[0, 1]
                    forecasts[i].update(prob=float(prob), ready=True)
    return forecasts, log
