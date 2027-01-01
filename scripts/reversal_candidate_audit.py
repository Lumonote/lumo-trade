"""同日候选筛选归因。每张观察名单按单票独立建账、已平仓笔等权，不代表组合收益。"""
from __future__ import annotations

from datetime import date
from itertools import islice
import math

from analysis.portfolio_execution import buy_lot, transaction_fees
from scripts.validate_reversal import CAPITAL, RULES


_BUDGET = CAPITAL * RULES['stock_cap'] / 100
_COST = .2


def _positive(value):
    return value is not None and math.isfinite(value) and value > 0


def _outcome(frames, buy, code, period):
    """每笔只读买入日起的价格。买入受阻不补位，年末未完成的买卖不计入胜率。"""
    if buy == len(frames):
        return 'pending', None
    q = frames[buy]['quotes'].get(code)
    if (not q or not _positive(q.volume) or not _positive(q.close)
            or (q.upper and q.close >= q.upper-1e-6)):
        return 'blocked', None
    qty, fee = buy_lot(_BUDGET, q.close, RULES, _COST)
    if not qty:
        return 'blocked', None
    value = qty * q.close
    basis = value + fee
    for t in range(buy+1, len(frames)):
        q = frames[t]['quotes'].get(code)
        if not q or not _positive(q.volume) or not _positive(q.reference):
            continue
        units = value / q.reference
        if t >= buy+period:
            price = q.open if period == 6 else q.close
            if _positive(price) and (not q.lower or price > q.lower+1e-6):
                gross = units * price
                proceeds = gross - transaction_fees(gross, 'sell', RULES, _COST)
                return 'closed', round(round(proceeds-basis, 8) / basis, 12)
        if _positive(q.close):
            value = units * q.close
    return 'pending', None


def _stats(results):
    net = [ret for status, ret in results if status == 'closed']
    n, wins = len(net), sum(ret > 0 for ret in net)
    return dict(n=n, wins=wins, win_rate=wins/n if n else None,
                mean=math.fsum(net)/n if n else None,
                blocked=sum(s == 'blocked' for s, _ in results),
                pending=sum(s == 'pending' for s, _ in results))


def compare_candidates(before: list[dict], after: list[dict], period: int) -> dict:
    """比较单年度共同信号日的各自前五名，次日收买，D+6 开卖或 D+10 收卖。

    每个信号独立分配含费一万元，不占用后续信号的名额或资金，同一股票可重复出现。
    日期交集只用于筛选归因，无法反映过滤掉整天信号或账户仓位变化的效果。
    """
    if type(period) is not int or period not in (6, 10):
        raise ValueError('候选复核仅支持 6 日或 10 日方案')
    if len(before) != len(after):
        raise ValueError('两组交易日不一致')
    common_days = before_days = after_days = 0
    raw, filtered = [], []
    last = ''
    for i, (left, right) in enumerate(zip(before, after)):
        day = left['day']
        if (day != right['day'] or date.fromisoformat(day).isoformat() != day
                or day <= last or (last and day[:4] != last[:4])):
            raise ValueError('交易日须逐日对齐、同年且严格递增')
        last = day
        if left['quotes'] is not right['quotes'] and left['quotes'] != right['quotes']:
            raise ValueError(f'{day} 两组行情不一致')
        a, b = left['signals'][0], right['signals'][0]
        if not b.keys() <= a.keys():
            raise ValueError(f'{day} 过滤后候选须为原始候选的子集')
        has_a = bool(a and left.get('available', [True])[0])
        has_b = bool(b and right.get('available', [True])[0])
        before_days += has_a
        after_days += has_b
        if not (has_a and has_b):
            continue
        common_days += 1
        # 重合股票复用单笔结果，只按各自原排名记账，不按收益或股票代码重新排序。
        outcomes = {}
        for signals, results in ((a, raw), (b, filtered)):
            for code in islice(signals, 5):
                if code not in outcomes:
                    outcomes[code] = _outcome(before, i+1, code, period)
                results.append(outcomes[code])
    return dict(common_days=common_days, before_days=before_days, after_days=after_days,
                before=_stats(raw), after=_stats(filtered))
