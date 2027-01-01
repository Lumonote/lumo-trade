"""强势反转的开仓环境。仅使用截至信号收盘的市场状态和沪深 300 价格。"""
from __future__ import annotations

import math


def market_level(regime: str, closes: list[float]) -> int:
    """0 暂停新买，1 仅温和档，2 两档均可。调用方需按交易日保留缺口。"""
    if regime not in ('neutral', 'risk_on', 'recovery') or not closes or len(closes) < 21:
        return 0
    prices = closes[-21:]
    if not all(type(x) in (int, float) and math.isfinite(x) and x > 0 for x in prices):
        return 0
    today = prices[-1]
    # 收盘不低于当日 20 日均线。累加价差使水平线的等号不受均值取整影响。
    above = math.fsum(today - x for x in prices[-20:]) >= 0
    # 相邻两日的 N 日均线之差为 (今日收盘 - N 个交易日前收盘) / N。
    rising_5 = today > prices[-6]
    rising_20 = today > prices[-21]
    if regime == 'recovery':
        return int(above or rising_5)
    if not above:
        return 0
    return 2 if rising_5 and rising_20 else 1


def describe_market() -> str:
    return (
        '以项目市场状态和沪深 300 趋势衡量风险偏好，未使用宏观统计数据。'
        '截至信号收盘须有连续 21 个交易日的有效指数收盘价，风险收缩、暂停或状态未知时停止新买。'
        '温和档要求指数收盘不低于 20 日均线，反弹修复期也允许 5 日均线较昨日上升时提前参与。'
        '严格档只在强势或中性市场参与，要求收盘不低于 20 日均线，且 5 日和 20 日均线同时较昨日上升。'
        '均线确认有滞后，可能错过反弹初期，开仓过滤不改变已有持仓的退出规则。'
    )
