"""A股盈利收益率与中国国债收益率的同日描述性比较。"""
from __future__ import annotations

from bisect import bisect_right
import datetime as dt
import math

from analysis.market_health_fusion import iso


SOURCES = [
    {"name": "指数每日估值 / TuShare index_dailybasic",
     "url": "https://tushare.pro/document/2?doc_id=128"},
    {"name": "中国10年期国债收益率 / 财政部中国国债收益率曲线",
     "url": "https://yield.chinabond.com.cn/cbweb-czb-web/czb/showHistory?locale=cn_ZH&nameType=1"},
    {"name": "中国国债收益率曲线编制说明 / 发布时点",
     "url": "https://yield.chinabond.com.cn/cbweb-czb-web/czb/bzcxsmDown?locale=cn_ZH"},
]
NOTES = [
    "盈利收益率 = 100 / 正PE_TTM（%）；股债收益率差 = 盈利收益率 − 同日中国10年期国债收益率（百分点）。仅使用所选A股指数，不混入其他指数估值。",
    "E/P是按当前价格衡量的过去12个月盈利收益率，不是ROE、ROIC、分红率或未来股票收益率；国债收益率是无风险利率基准，不是企业实际融资成本或WACC。",
    "点位视图：隐含盈利代理 = 指数收盘 / PE_TTM；等收益率参考点位 = 隐含盈利代理 /（国债收益率 / 100）。仅在价格、PE和国债收益率均为正时展示；它与收益率差是同一关系的代数变换，不是独立信号。",
    "等收益率参考线未计盈利增长、分红留存和额外股票风险补偿，不是合理价、目标价或底部；参考截图没有公开公式，本项目不声称复刻原模型。",
    "穿越仅确认连续有效交易观测中利差由负转正或由正转负的日期；等于零时等待下一非零值，缺失即重置。穿越日期不是收益率精确相等的盘中时刻，也不是买卖建议。",
    "利差分位使用配对日前五个自然年的有效观测，排除配对日，至少252个样本；相同数值采用中位秩。分位描述历史相对位置，不代表上涨概率。",
    "同日估值与国债严格配对，不补零、不前填、不跨缺口连线。冲突重复日期及显式无效或晚于快照的发布日期失效；缺少原始发布日期的历史只作描述性比较。",
    "中国国债收益率曲线编制说明列明每工作日约17:30发布；本模型同日配对供盘后观察，不能假定A股15:00收盘时该日国债收益率已经可得。",
    "指数成分、估值统计和历史数据可能修订，未还原完整历史发布版本；E/P与国债名义利率并非相同风险或现金流口径，差值不是可靠的预期股票风险溢价，也不是无前视偏差交易回测。",
]


def _finite(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _observations(records, field, end, *, positive=False):
    """A conflicting or invalid duplicate invalidates the entire observation date."""
    values = {}
    for record in records or []:
        if not isinstance(record, dict):
            continue
        date = iso(record.get("date"))
        if not date or date > end:
            continue
        value = _finite(record.get(field))
        if positive and value is not None and value <= 0:
            value = None
        if record.get("published_on") is not None:
            published = iso(record["published_on"])
            if not published or published > end:
                value = None
        if date not in values:
            values[date] = value
        elif values[date] != value:
            values[date] = None
    return values


def build_return_cost(prices, valuations, bonds, end, *, sessions=None):
    """Compare historical observed rates, preserving gaps when marking sign changes."""
    end = iso(end)
    if not end:
        raise ValueError("企业回报与资金成本模型需要有效快照截止日")
    price = _observations(prices, "value", end, positive=True)
    pe = _observations(valuations, "pe_ttm", end, positive=True)
    bond = _observations(bonds, "value", end)
    dates = sorted({day for value in sessions if (day := iso(value)) and day <= end}) if sessions is not None else sorted(
        day for day, value in price.items() if value is not None)
    rows, events, previous = [], [], None
    for date in dates:
        p, multiple, rate = price.get(date), pe.get(date), bond.get(date)
        earnings_yield = _finite(100 / multiple) if multiple is not None else None
        spread = _finite(earnings_yield - rate) if earnings_yield is not None and rate is not None else None
        earnings_proxy = _finite(p / multiple) if p is not None and multiple is not None else None
        reference_price = _finite(earnings_proxy / (rate / 100)) if earnings_proxy is not None and rate is not None and rate > 0 and rate / 100 > 0 else None
        row = {"date": date, "price": p, "pe_ttm": multiple, "earnings_yield": earnings_yield,
               "cn10y": rate, "spread": spread, "earnings_proxy": earnings_proxy,
               "reference_price": reference_price, "paired": spread is not None}
        rows.append(row)
        if spread is None:
            previous = None
        elif spread != 0:
            if previous is not None and (spread > 0) != (previous["spread"] > 0):
                events.append({"date": date, "previous_date": previous["date"],
                               "direction": "up" if spread > 0 else "down", "spread": spread,
                               "previous_spread": previous["spread"], "earnings_yield": earnings_yield,
                               "cn10y": rate, "price": p, "reference_price": reference_price})
            previous = row
    paired = [row for row in rows if row["paired"]]
    latest = dict(paired[-1]) if paired else None
    if latest:
        day = dt.date.fromisoformat(latest["date"])
        cutoff = day.replace(year=day.year - 5, day=28 if day.month == 2 and day.day == 29 else day.day).isoformat()
        history = [row["spread"] for row in paired[:-1] if row["date"] >= cutoff]
        latest["history_samples"] = len(history)
        latest["spread_percentile"] = (100 * (sum(value < latest["spread"] for value in history)
                                            + .5 * sum(value == latest["spread"] for value in history)) / len(history)
                                       if len(history) >= 252 else None)
    return {"version": 1, "available": bool(paired), "as_of": end,
            "comparison_date": dates[-1] if dates else None,
            "start": paired[0]["date"] if paired else None,
            "latest_date": latest["date"] if latest else None, "observations": len(paired),
            "rows": rows, "latest": latest,
            "lag_sessions": len(dates) - bisect_right(dates, latest["date"]) if latest else None,
            "events": events, "notes": list(NOTES), "sources": [dict(source) for source in SOURCES]}
