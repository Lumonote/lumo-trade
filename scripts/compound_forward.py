"""离线单策略连续账户。每天只接收当日已知的信号和期限，不在此选择参数。"""
from __future__ import annotations

from datetime import date
import math

from analysis.portfolio_execution import Expiry, _Book, _performance, _stats
from analysis.portfolio_policy import normalize
from scripts.cycle_audit import _trace
from scripts.reversal_validation import _equal, _period, _require
from scripts.validate_reversal import CAPITAL, LEG, RULES


_COST = .2
_LIMIT = 5


def _inputs(frames, periods):
    _require(frames and len(frames) == len(periods), '行情和信号日持有期须非空且等长')
    last = ''
    for frame, period in zip(frames, periods, strict=True):
        day = frame['day']
        _require(date.fromisoformat(day).isoformat() == day and day > last, '交易日须严格递增')
        _require(type(period) is int and (2 <= period <= 10 or period == 15),
                 f'{day} 持有期仅支持 2 至 10 日或 15 日')
        _require(len(frame['signals']) == len(frame['available']) == 1, f'{day} 仅支持单策略信号')
        last = day


def verify(report, frames, periods, *, cost=_COST):
    """从原信号日、成交股数和收盘行情重建现金与持仓，跨季度不重置。"""
    _inputs(frames, periods)
    curve, trades = report['curve'], report['trades']
    index = {f['day']: i for i, f in enumerate(frames)}
    _require(list(index) == [p['day'] for p in curve], '账户交易日与行情不符')
    events = [dict(held={}, buys={}, sales=[]) for _ in frames]
    fees = blocked = 0
    for closed, lots in ((True, trades), (False, report['holdings'])):
        for lot in lots:
            buy = index.get(lot['buy'], -1)
            _require(buy > 0, '买入日前无可用信号')
            fee, skipped = _trace(lot, closed, frames, index, events, cost, periods[buy-1])
            fees += fee
            blocked += skipped
    cash, peak, previous = CAPITAL, 1., set()
    for point, event in zip(curve, events, strict=True):
        buys, held = event['buys'], event['held']
        _require(not previous.intersection(buys) and len(previous)+len(buys) <= _LIMIT,
                 '重复买入或超过持股上限')
        cash -= math.fsum(buys.values())
        _require(cash >= -1e-6, '开仓资金透支')
        cash += math.fsum(proceeds for _, proceeds, _ in event['sales'])
        value = math.fsum(amount for _, amount, _ in held.values())
        equity = cash+value
        nav = equity/CAPITAL
        peak = max(peak, nav)
        for key, expected in dict(cash=cash, nav=nav, positions=len(held),
                                  exposure=value/equity, dd=nav/peak-1).items():
            _equal(point[key], expected, point['day']+' '+key)
        previous = set(held)
    stats = _period(curve, 1., trades, CAPITAL)
    summary = report['summary']
    for key in ('n', 'wins', 'win_rate', 'account_return', 'max_dd', 'max_positions',
                'capital_utilization', 'realized_pnl'):
        _equal(summary[key], stats[key], key)
    floating = math.fsum(h['pnl'] for h in report['holdings'])
    _equal(summary['unrealized_pnl'], floating, '浮动损益')
    _equal(summary['fees'], fees, '费用')
    _equal(summary['cash'], cash, '期末现金')
    _equal(summary['end_value'], equity, '期末权益', .00501)
    _equal(summary['counts'].get('exit_blocked', 0), blocked, '卖出受阻次数')
    _equal(equity-CAPITAL, stats['realized_pnl']+floating, '账户损益合计', .0001)


def forward(frames, periods, *, sizing=None, cost=_COST, stagger=False):
    """信号日 T 冻结周期，D=T+1 收盘买入，D+周期收盘起尝试卖出。"""
    _inputs(frames, periods)
    sizing = {} if sizing is None else sizing
    _require(set(sizing) <= {'stock_cap','theme_cap','risk_pct','industry_cap'}, '仅允许调整仓位上限和风险预算')
    _require(math.isfinite(cost) and cost >= 0, '费率无效')
    policy = normalize(dict(RULES, max_positions=_LIMIT, price_type='close', **sizing))
    if stagger:
        policy['daily_limit'] = 1
    next_order = 0
    leg = dict(LEG, period=periods[0])
    book = _Book([leg], policy, CAPITAL, cost, expiry=Expiry('close'), risk_period=5)
    curve, peak = [], 1.
    for t, (frame, period) in enumerate(zip(frames, periods, strict=True)):
        # 先按昨日确认的周期执行挂单，成交后到期日写入持仓。今日周期只影响新挂单。
        book.advance(t, frame)
        leg['period'] = period
        if t >= next_order:
            book.plan(t, frame, [book.health(0)])
            if stagger and book.pending:
                next_order = t+max(1,period//_LIMIT)
        equity = book.equity
        nav = equity/CAPITAL
        peak = max(peak, nav)
        curve.append(dict(day=frame['day'], nav=nav, dd=nav/peak-1, cash=book.cash,
                          positions=len(book.held), exposure=(equity-book.cash)/equity))
    holdings = [lot.holding(equity, t) for lot in book.held.values()]
    summary = dict(**_stats(book.trades), **_performance(curve), end_value=round(equity, 2),
                   fees=book.fees, cost_drag=book.fees/CAPITAL, cash=book.cash,
                   realized_pnl=sum(book.realized), unrealized_pnl=sum(h['pnl'] for h in holdings),
                   pending=len(holdings), frozen=sum(o['amount'] for o in book.pending), counts=dict(book.counts))
    result = dict(summary=summary, curve=curve, trades=book.trades[::-1], holdings=holdings,
                  rebalance=book.rebalance(t))
    verify(result, frames, periods, cost=cost)
    return result
