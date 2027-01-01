"""离线仓位控制回放。收盘确认目标和期限，挂单次日收盘生效。"""
from __future__ import annotations

from dataclasses import dataclass
import math

from analysis.portfolio_execution import Expiry, _Book, _performance, _stats
from analysis.portfolio_policy import normalize
from scripts.compound_forward import _inputs
from scripts.cycle_audit import _fee
from scripts.reversal_validation import _can_fill, _equal, _number, _period, _require
from scripts.rotation_review import PERIODS, SIZING
from scripts.validate_reversal import CAPITAL, LEG, RULES


_LIMIT = 5
_REDUCE = '风险降仓'


def _validate(frames, periods, targets, cost):
    _inputs(frames, periods)
    _require(len(frames) == len(targets) and all(type(x) is int and 0 <= x <= 90 for x in targets),
             '每日目标仓位须与行情等长且为 0 至 90 的整数')
    _require(all(x in PERIODS for x in periods), '持有期只支持 5、10、15 日')
    _require(_number(cost) >= 0, '费率无效')


def _reduce(book, t, day, target):
    # 明日已到期及此前已触发的卖单继续执行，不重复计算其市值。
    candidates = [lot for lot in book.held.values() if lot.due > t+1]
    excess = math.fsum(lot.value for lot in candidates) - book.equity*target/100
    for lot in sorted(candidates, key=lambda p: (-p.value, p.code)):
        if excess <= 1e-8:
            break
        lot.due, lot.trigger = t+1, _REDUCE
        book.rule_days[lot.code] = day
        excess -= lot.value


def forward(frames, periods, targets, *, cost=.2, verify_ledger=True):
    """每笔锁定信号日周期。目标不超过 30% 时整只减仓，待卖资金和名额均不提前复用。"""
    _validate(frames, periods, targets, cost)
    policy = normalize(dict(RULES, max_positions=_LIMIT, price_type='close', **SIZING))
    leg = dict(LEG, period=periods[0])
    book = _Book([leg], policy, CAPITAL, cost, expiry=Expiry('close'), risk_period=5)
    curve, orders, peak = [], [], 1.
    for t, frame in enumerate(frames):
        book.advance(t, frame)
        leg['period'] = periods[t]
        target = targets[t]
        policy['cash_pct'] = 100-target
        if target <= 30 and book.held:
            _reduce(book, t, frame['day'], target)
        # 健康开关关闭。风险开关和单票、行业、波动率等限额沿用原配置。
        book.plan(t, frame, None)
        orders.append([dict(code=o['code'], amount=o['amount']) for o in book.pending])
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
                  rebalance=book.rebalance(t), daily_orders=orders)
    if verify_ledger:
        verify(result, frames, periods, targets, cost=cost)
    return result


@dataclass
class _Position:
    record: dict
    basis: float
    buy_fee: float
    value: float
    due: int
    trigger: str | None = None


def _enter(order, frame, prior, records, due, cost):
    code = order['code']
    q = frame['quotes'].get(code)
    if not _can_fill(q, 'close', 'buy'):
        return None
    budget = order['amount']+1e-8
    # 独立求含买入费用的最大整手股数，不调用引擎的手数计算。
    qty = int(budget/(100*q.close))*100
    while qty and qty*q.close+_fee(qty*q.close, cost) > budget:
        qty -= 100
    if not qty:
        return None
    lot = records.pop((frame['day'], code), None)
    _require(lot is not None and lot['qty'] == qty and lot['leg'] == 0, f'{code} 买入股数不一致')
    if 'sell' in lot:
        _require(lot['signal'] == prior['day'], f'{code} 信号日不符')
    _equal(lot['entry'], q.close, f'{code} 买入收盘价')
    gross = qty*q.close
    fee = _fee(gross, cost)
    return _Position(lot, gross+fee, fee, gross, due)


def _sell(pos, t, day, price, cost):
    lot = pos.record
    _require(lot.get('sell') == day and lot['delayed'] == t-pos.due
             and lot['exit_reason'] == (_REDUCE if pos.trigger else '到期')
             and lot.get('trigger_day') == pos.trigger, f"{day} {lot['code']} 退出时点、触发日或原因不符")
    fee = _fee(pos.value, cost, True)
    proceeds = pos.value-fee
    pnl = round(proceeds-pos.basis, 8)
    for key, value in dict(exit=price, basis=pos.basis, fees=pos.buy_fee+fee, pnl=pnl,
                           net=round(pnl/pos.basis, 12)).items():
        _equal(lot[key], value, day+' '+key)
    return proceeds, fee


def _orders(orders, frame, held, cash, equity, target):
    codes = {o['code'] for o in orders}
    _require(len(codes) == len(orders) and not codes.intersection(held) and len(codes)+len(held) <= _LIMIT,
             '委托重复或超过持仓上限')
    _require(not codes or (frame['available'][0] and codes <= frame['signals'][0].keys()),
             '委托缺少当日信号')
    if frame['regime'] == 'risk_off':
        target = min(target, 30)
    elif frame['regime'] not in ('risk_on', 'neutral', 'recovery'):
        target = 0
    for order in orders:
        _require(0 < _number(order['amount']) <= equity*SIZING['stock_cap']/100+1e-6, '单只委托金额不符')
    budget = max(0., cash-equity*(100-target)/100)
    _require(math.fsum(o['amount'] for o in orders) <= budget+1e-6, '买入超出目标或使用了未到账卖款')


def verify(report, frames, periods, targets, *, cost=.2):
    """从冻结买单逐日独立推算成交、目标降仓、延期、现金和复权持仓，核对报告。"""
    _validate(frames, periods, targets, cost)
    curve, trades, orders = report['curve'], report['trades'], report['daily_orders']
    all_lots = trades + report['holdings']
    records = {(x['buy'], x['code']): x for x in all_lots}
    _require(len(records) == len(all_lots), '重复成交记录')
    held, cash, peak, fees, blocked = {}, CAPITAL, 1., 0., 0
    for t, (frame, point, planned) in enumerate(zip(frames, curve, orders, strict=True)):
        day = frame['day']
        _require(day == point['day'], '交易日历不一致')
        if t:
            for order in orders[t-1]:
                pos = _enter(order, frame, frames[t-1], records, t+periods[t-1], cost)
                if pos:
                    cash -= pos.basis
                    fees += pos.buy_fee
                    held[order['code']] = pos
            _require(cash >= -1e-6, '买入透支现金')
        for code, pos in list(held.items()):
            q = frame['quotes'].get(code)
            if (pos.record['buy'] != day and q and q.reference and q.reference > 0
                    and q.volume and q.volume > 0 and math.isfinite(q.volume)
                    and q.close and q.close > 0 and math.isfinite(q.close)):
                pos.value = pos.value/q.reference*q.close
            if pos.due <= t:
                if not _can_fill(q, 'close', 'sell'):
                    blocked += 1
                    continue
                proceeds, fee = _sell(pos, t, day, q.close, cost)
                cash += proceeds
                fees += fee
                del held[code]
        value = math.fsum(pos.value for pos in held.values())
        equity = cash+value
        nav = equity/CAPITAL
        peak = max(peak, nav)
        for key, expected in dict(cash=cash, positions=len(held), exposure=value/equity,
                                  nav=nav, dd=nav/peak-1).items():
            _equal(point[key], expected, day+' '+key)
        if targets[t] <= 30:
            # 从未挂卖单的持仓中逐个移走市值最大的股票，等市值按代码升序。
            keep = {c: p for c, p in held.items() if p.due > t+1}
            while math.fsum(p.value for p in keep.values()) > equity*targets[t]/100+1e-8:
                code = min(keep, key=lambda c: (-keep[c].value, c))
                pos = keep.pop(code)
                pos.due, pos.trigger = t+1, day
        _orders(planned, frame, held, cash, equity, targets[t])
    _require(not records and len(held) == len(report['holdings']), '遗漏成交或期末持仓数量不符')
    pending = {c: p for c, p in held.items() if p.due <= t+1}
    for code, pos in held.items():
        _require('sell' not in pos.record, f'{code} 不应平仓')
        _equal(pos.record['value'], pos.value, '持仓市值')
        _equal(pos.record['pnl'], pos.value-pos.basis, '持仓浮盈')
    final_buys = []
    for order in report['rebalance']:
        _require(order['price_type'] == 'close', '委托必须在收盘执行')
        if order['action'] == 'buy':
            final_buys.append(dict(code=order['code'], amount=order['amount']))
        else:
            pos = pending.pop(order['code'], None)
            _require(order['action'] == 'sell' and pos is not None and order.get('trigger_day') == pos.trigger
                     and order['reason'] == (_REDUCE if pos.trigger else '到期'), '期末卖单或触发日不一致')
            _equal(order['amount'], pos.value, '期末卖单市值')
    _require(not pending and final_buys == orders[-1], '期末委托缺失或不一致')
    summary = report['summary']
    stats = _period(curve, 1., trades, CAPITAL)
    for key in ('n', 'wins', 'win_rate', 'account_return', 'max_dd', 'max_positions',
                'capital_utilization', 'realized_pnl'):
        _equal(summary[key], stats[key], key)
    floating = math.fsum(pos.value-pos.basis for pos in held.values())
    _equal(summary['unrealized_pnl'], floating, '浮动损益')
    _equal(summary['cash'], cash, '期末现金')
    _equal(summary['end_value'], equity, '期末权益', .00501)
    _equal(summary['fees'], fees, '交易费用')
    _equal(summary['frozen'], math.fsum(o['amount'] for o in orders[-1]), '冻结金额')
    _equal(summary['counts'].get('exit_blocked', 0), blocked, '卖出受阻次数')
    _equal(equity-CAPITAL, stats['realized_pnl']+floating, '累计损益', .0001)
