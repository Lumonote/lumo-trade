"""六种日线形态的可解释默认规则；只使用截至末根的价格与成交量。

这些阈值是本项目的工程定义，不复刻截图未公开的评分，不代表回测结论。
回调幅度指 (峰价 - 谷价) / 峰价。所有价格比较先计算后展示舍入。
"""
from __future__ import annotations

import math
from functools import lru_cache


PATTERN_NAMES = {
    "n_reversal": "N字反转",
    "volume_left_peak": "倍量过左峰",
    "ma_convergence": "均线粘合",
    "box_breakout": "箱体突破",
    "old_duck_head": "老鸭头",
    "strong_trend": "强势趋势",
}


def _number(value):
    try:
        value = float(value)
        return value if math.isfinite(value) and value > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def close_mean(values):
    """均线比较统一消除浮点尾差，不按展示的两位小数判定。"""
    return round(math.fsum(values) / len(values), 12)


def pattern_features(bars):
    """返回六个布尔值与命中依据；所需历史或原始字段不足时不命中。

    最大回看120根。均线类只需要收盘价，价格形态要求真实高低价，
    量价形态额外要求有效成交量；不以收盘价代填缺失高低价。
    """
    rows = sorted(bars or [], key=lambda r: str(r.get("date", "")))[-120:]
    result = {key: False for key in PATTERN_NAMES}
    evidence = {}
    result["pattern_evidence"] = evidence
    size = len(rows)
    dates = [str(row.get("date") or "") for row in rows]
    if any(not date for date in dates) or len(set(dates)) != size:
        return result
    closes = [_number(row.get("close")) for row in rows]
    highs = [_number(row.get("high")) for row in rows]
    lows = [_number(row.get("low")) for row in rows]
    volumes = [_number(row.get("volume")) for row in rows]

    def valid(values, start, end=None):
        end = size if end is None else end
        return 0 <= start < end <= size and all(v is not None for v in values[start:end])

    def prices(start, end=None):
        end = size if end is None else end
        return (valid(closes, start, end) and valid(highs, start, end)
                and valid(lows, start, end)
                and all(lows[i] <= closes[i] <= highs[i] for i in range(start, end)))

    @lru_cache(maxsize=None)
    def ma(period, index=None):
        index = size - 1 if index is None else index
        start = index - period + 1
        return close_mean(closes[start:index + 1]) if valid(closes, start, index + 1) else None

    def cross(short, long, index, up=True):
        before_s, before_l, now_s, now_l = ma(short, index - 1), ma(long, index - 1), ma(short, index), ma(long, index)
        if None in (before_s, before_l, now_s, now_l):
            return False
        return (before_s <= before_l and now_s > now_l) if up else (before_s >= before_l and now_s < now_l)

    def hit(key, text):
        result[key] = True
        evidence[key] = PATTERN_NAMES[key] + "·" + text

    # 均线粘合：连续3根四线间距≤3%，当前多头排列且较5根前进一步收拢。
    current = [ma(p) for p in (5, 10, 20, 60)]
    if all(v is not None for v in current):
        a, b, c, d = current
        spread = (a / d - 1) * 100
        old = [ma(p, size - 6) for p in (5, 10, 20, 60)]
        recent = [[ma(p, i) for p in (5, 10, 20, 60)] for i in range(size - 3, size)]
        if (all(v is not None for v in old) and a > b > c > d
                and all(all(v is not None for v in values) and max(values) <= min(values) * 1.03 for values in recent)
                and a / d <= max(old) / min(old)):
            hit("ma_convergence", f"MA5>10>20>60·连续3根间距≤3%·当前{spread:.2f}%≤5根前{(max(old) / min(old) - 1) * 100:.2f}%")
        if (all(v is not None for v in old) and closes[-1] > a > b > c > d
                and all(now > prev for now, prev in zip(current, old))
                and a / d > old[0] / old[3]):
            hit("strong_trend", f"MA5>10>20>60·四线5日向上·间距{old[0] / old[3] * 100 - 100:.2f}%→{spread:.2f}%")

    # 箱体只使用突破日前20根，当前K线不可参与箱顶/箱底计算。
    if prices(size - 21) and valid(volumes, size - 6):
        top, bottom = max(highs[-21:-1]), min(lows[-21:-1])
        height = top - bottom
        sideways = (height > 0 and abs(closes[-2] - closes[-21]) <= height * 0.5
                    and all(max(highs[start:end]) >= top - height * 0.2
                            and min(lows[start:end]) <= bottom + height * 0.2
                            for start, end in ((size - 21, size - 11), (size - 11, size - 1))))
        mean_volume = sum(volumes[-6:-1]) / 5
        if sideways and top <= bottom * 1.15 and closes[-1] > top and volumes[-1] > mean_volume:
            hit("box_breakout", f"20日箱幅{(top / bottom - 1) * 100:.2f}%·收盘>{top:.3f}·突破量{volumes[-1] / mean_volume:.2f}倍")

    # 倍量过左峰：最近10根内发生的首次收盘上穿；随后不能收回峰下。
    for breakout in range(size - 1, max(59, size - 11), -1):
        start = breakout - 60
        if not prices(start) or not valid(volumes, start):
            continue
        peak = max(range(start, breakout), key=lambda i: (highs[i], i))
        level = highs[peak]
        mean_volume = sum(volumes[breakout - 5:breakout]) / 5
        if (breakout - peak >= 5 and closes[breakout - 1] <= level < closes[breakout]
                and volumes[breakout] >= mean_volume * 2 and volumes[breakout] > volumes[peak]
                and all(value > level for value in closes[breakout:])):
            hit("volume_left_peak", f"{size - 1 - breakout}根前突破左峰{level:.3f}·突破量{volumes[breakout] / mean_volume:.2f}倍·较峰量{volumes[breakout] / volumes[peak]:.2f}倍")
            break

    if size < 65 or not prices(size - 65):
        return result
    ma60, prior_ma60 = ma(60), ma(60, size - 6)
    if ma60 is None or prior_ma60 is None or ma60 <= prior_ma60:
        return result

    # N字结构：底→峰→更高的底→突破。峰前/峰后各至少间隔两根。
    peak = max(range(size - 40, size - 3), key=lambda i: (highs[i], i))
    base = min(range(peak - 20, peak), key=lambda i: lows[i])
    trough = min(range(peak + 1, size - 1), key=lambda i: lows[i])
    level, floor = highs[peak], lows[trough]
    if (base <= peak - 2 and trough >= peak + 2 and level >= max(highs[peak + 1:size - 1])
            and level >= lows[base] * 1.08 and level * 0.8 <= floor <= level * 0.97
            and floor > lows[base] and lows[-1] >= floor and closes[-2] <= level < closes[-1]):
        hit("n_reversal", f"前段涨{(level / lows[base] - 1) * 100:.2f}%·回调{(1 - floor / level) * 100:.2f}%·低点抬高·MA60上行·收盘突破{level:.3f}")

    # 老鸭头：鸭颈(短线依次上穿MA60)→鸭头→缩量回调死叉→近期再金叉。
    # 至少3根的整个回调段均量必须收缩，且峰后至最新各根最低价不破当日MA60。
    for peak in range(size - 7, max(59, size - 31), -1):
        if not prices(peak - 20) or not valid(volumes, peak - 5):
            continue
        level = highs[peak]
        if level < max(highs[peak - 5:size - 3]):
            continue
        base = min(range(peak - 20, peak), key=lambda i: lows[i])
        head_mas = [ma(period, peak) for period in (5, 10, 60)]
        if (base > peak - 2 or level < lows[base] * 1.08 or any(value is None for value in head_mas)
                or not head_mas[0] > head_mas[1] > head_mas[2]):
            continue
        neck_start = max(60, peak - 60)
        if not all(any(cross(period, 60, i) for i in range(neck_start, peak + 1)) for period in (5, 10)):
            continue
        for golden in range(size - 1, max(peak + 3, size - 4), -1):
            if not cross(5, 10, golden) or not any(cross(5, 10, i, False) for i in range(peak + 1, golden)):
                continue
            pullback = range(peak + 1, golden)
            floor = min(lows[i] for i in pullback)
            baseline_volume = sum(volumes[peak - 5:peak]) / 5
            pullback_volume = sum(volumes[i] for i in pullback) / len(pullback)
            if (level * 0.8 <= floor <= level * 0.97
                    and all(ma(60, i) is not None and lows[i] >= ma(60, i) for i in range(peak + 1, size))
                    and pullback_volume <= baseline_volume * 0.8
                    and closes[-1] > ma(5) > ma(10) > ma60):
                hit("old_duck_head", f"鸭颈上穿MA60·回调{(1 - floor / level) * 100:.2f}%·缩量至{pullback_volume / baseline_volume:.2f}倍·{size - 1 - golden}根前MA5再金叉MA10")
                return result
    return result
