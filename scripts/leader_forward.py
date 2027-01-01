"""单策略收盘账户。信号日锁定持有期、延持上限和趋势回撤阈值。"""
from __future__ import annotations

import math

from analysis.portfolio_execution import Expiry, _Book, _performance, _stats, transaction_fees
from analysis.portfolio_policy import normalize
from scripts.compound_forward import _inputs
from scripts.cycle_audit import _fee, _trace
from scripts.regime_forward import _enter, _orders
from scripts.reversal_validation import _can_fill, _equal, _number, _period, _require
from scripts.rotation_review import PERIODS, SIZING
from scripts.validate_reversal import CAPITAL, LEG, RULES


_TRAIL = '趋势回撤'


def _extension_reason(min_gain):
    gain = f'扣费后收益率高于 {min_gain*100:g}%' if min_gain else '扣费后盈利'
    return gain+'且收盘不低于十日均线'


def _validate(frames, periods, extensions, trails, cost, min_gain):
    _inputs(frames, periods)
    _require(all(x in PERIODS for x in periods), '持有期只支持 5、10、15 日')
    _require(len(extensions) == len(trails) == len(frames), '每日参数与行情须等长')
    _require(all(type(x) is int and x in (0, 5, 10, 15) for x in extensions), '延持上限无效')
    _require(all(_number(x) in (0, .05, .08, .12) for x in trails), '趋势回撤参数无效')
    _require(_number(cost) >= 0, '费率无效')
    _require(_number(min_gain) >= 0, '延持净收益率门槛须为非负数')


def _fresh(q):
    return (q and q.reference and q.reference > 0 and q.volume and q.volume > 0
            and math.isfinite(q.volume) and q.close and q.close > 0 and math.isfinite(q.close))


def _above(q, days):
    """今日复权收盘归一为 1，逆推前 days-1 个收盘。缺历史时不触发。"""
    returns = q.returns
    if not returns or len(returns) < days-1:
        return None
    price = total = 1.
    for i in range(1, days):
        pct = returns[-i]
        if pct is None or not math.isfinite(pct) or pct <= -100:
            return None
        price /= 1+pct/100
        total += price
    return total <= days+1e-12


def _decide(book, frame, t, extensions, trails, approved, min_gain):
    events = []
    for code, lot in book.held.items():
        if t >= lot.due or lot.trigger:
            continue
        signal = lot.start-1
        trail = trails[signal]
        at_expiry = t+1 == lot.due
        armed = trail and lot.mfe >= .05-1e-12
        if not at_expiry and not armed:
            continue
        q = frame['quotes'].get(code)
        if (armed and _fresh(q)
                and lot.value < lot.qty*lot.entry*(1+lot.mfe)*(1-trail-1e-12)
                and _above(q, 5) is False):
            lot.trigger, lot.due = _TRAIL, t+1
            book.rule_days[code] = frame['day']
            events.append(dict(code=code, action='卖出', reason=_TRAIL))
        elif at_expiry:
            key = (lot.buy, code)
            count = approved.get(key, 0)
            if (count < extensions[signal] and _can_fill(q, 'close', 'sell')
                    and lot.value-transaction_fees(lot.value, 'sell', book.policy, book.cost)
                    > lot.basis*(1+min_gain)+1e-8
                    and _above(q, 10)):
                lot.due += 1
                approved[key] = count+1
                events.append(dict(code=code, action='延持', reason=_extension_reason(min_gain)))
            else:
                events.append(dict(code=code, action='卖出', reason='到期'))
    return events


def forward(frames, periods, extensions, trails, *, cost=.2, verify_ledger=True, min_gain=0.):
    """到期前收盘的预计双边扣费收益率须严格高于 min_gain 才可延持一天。趋势卖单优先。"""
    _validate(frames, periods, extensions, trails, cost, min_gain)
    policy = normalize(dict(RULES, max_positions=5, price_type='close', **SIZING))
    leg = dict(LEG, period=periods[0])
    book = _Book([leg], policy, CAPITAL, cost, expiry=Expiry('close'), risk_period=5)
    curve, orders, events, approved, peak = [], [], [], {}, 1.
    by_day = {}
    for t, frame in enumerate(frames):
        by_day[frame['day']] = t
        book.advance(t, frame)
        leg['period'] = periods[t]
        events.append(_decide(book, frame, t, extensions, trails, approved, min_gain))
        book.plan(t, frame, None)
        orders.append([dict(code=o['code'], amount=o['amount']) for o in book.pending])
        equity = book.equity
        nav = equity/CAPITAL
        peak = max(peak, nav)
        curve.append(dict(day=frame['day'], nav=nav, dd=nav/peak-1, cash=book.cash,
                          positions=len(book.held), exposure=(equity-book.cash)/equity))
    for trade in book.trades:
        trade.update(base_period=periods[by_day[trade['signal']]],
                     extended=approved.get((trade['buy'], trade['code']), 0))
    holdings = [p.holding(equity, t) for p in book.held.values()]
    summary = dict(**_stats(book.trades), **_performance(curve), end_value=round(equity, 2),
                   fees=book.fees, cost_drag=book.fees/CAPITAL, cash=book.cash,
                   realized_pnl=sum(book.realized), unrealized_pnl=sum(h['pnl'] for h in holdings),
                   pending=len(holdings), frozen=sum(o['amount'] for o in book.pending), counts=dict(book.counts))
    result = dict(summary=summary, curve=curve, trades=book.trades[::-1], holdings=holdings,
                  rebalance=book.rebalance(t), daily_orders=orders, daily_events=events)
    if verify_ledger:
        verify(result, frames, periods, extensions, trails, cost=cost, min_gain=min_gain)
    return result


def _check_path(lot, buy, frames, periods, extensions, trails, cost, expected, min_gain):
    """只按原买入、行情和信号日参数推算退出，不读取报告中的卖出日、峰值或延持天数。"""
    code = lot['code']
    base, limit, trail = periods[buy-1], extensions[buy-1], trails[buy-1]
    principal = lot['entry']*lot['qty']
    basis = principal+_fee(principal, cost)
    peak = value = principal
    due, t, extended, trigger = buy+base, buy+1, 0, None
    while t < min(due, len(frames)):
        frame = frames[t]
        q = frame['quotes'].get(code)
        if _fresh(q):
            value = value/q.reference*q.close
            peak = max(peak, value)
            if (trail and peak/principal >= 1.05-1e-12 and 1-value/peak > trail+1e-12
                    and _above(q, 5) is False):
                expected[t][code] = ('卖出', _TRAIL)
                trigger, due = frame['day'], t+1
                break
        if t+1 == due:
            if (extended < limit and _can_fill(q, 'close', 'sell')
                    and value-_fee(value, cost, True)-basis > basis*min_gain+1e-8 and _above(q, 10)):
                due += 1
                extended += 1
                expected[t][code] = ('延持', _extension_reason(min_gain))
            else:
                expected[t][code] = ('卖出', '到期')
        t += 1
    return due, extended, trigger


def verify(report, frames, periods, extensions, trails, *, cost=.2, min_gain=0.):
    """核对每日决定、挂单、成交和净值。复用独立的整手、费用、复权与延期核算。"""
    _validate(frames, periods, extensions, trails, cost, min_gain)
    curve, trades, orders = report['curve'], report['trades'], report['daily_orders']
    index = {f['day']: i for i, f in enumerate(frames)}
    _require(list(index) == [p['day'] for p in curve], '账户日历不一致')
    ledger = [dict(held={}, buys={}, sales=[]) for _ in frames]
    decisions = [{} for _ in frames]
    records, pending, fees, blocked = {}, {}, 0., 0
    for closed, lots in ((True, trades), (False, report['holdings'])):
        for lot in lots:
            buy, code = index.get(lot['buy'], -1), lot['code']
            _require(buy > 0, '买入日前无有效信号')
            records[lot['buy'], code] = lot
            due, extra, trigger = _check_path(lot, buy, frames, periods, extensions, trails, cost, decisions, min_gain)
            reason = _TRAIL if trigger else '到期'
            if closed:
                _require(lot['base_period'] == periods[buy-1] and lot['extended'] == extra
                         and lot['exit_reason'] == reason and lot.get('trigger_day') == trigger,
                         f'{code} 信号日周期、延持或退出触发不符')
                # 已独立确定委托日，按该到期日复算首个可交易收盘。
                lot = dict(lot, exit_reason='到期')
                lot.pop('trigger_day', None)
            elif due <= len(frames):
                pending[code] = (reason, trigger, lot['value'])
            fee, skipped = _trace(lot, closed, frames, index, ledger, cost, due-buy)
            fees += fee
            blocked += skipped
    cash, peak = CAPITAL, 1.
    for t, (row, items, planned, events) in enumerate(zip(curve, ledger, orders, report['daily_events'], strict=True)):
        day = row['day']
        _require(len(events) == len(decisions[t]) and decisions[t] ==
                 {e['code']: (e['action'], e['reason']) for e in events}, f'{day} 卖出或延持事件不符')
        if t:
            for order in orders[t-1]:
                _enter(order, frames[t], frames[t-1], records, t+periods[t-1], cost)
        cash -= math.fsum(items['buys'].values())
        _require(cash >= -1e-6, '开仓透支')
        cash += math.fsum(proceeds for _, proceeds, _ in items['sales'])
        value = math.fsum(v for _, v, _ in items['held'].values())
        equity = cash+value
        nav = equity/CAPITAL
        peak = max(peak, nav)
        for key, expected in dict(cash=cash, positions=len(items['held']), nav=nav,
                                  dd=nav/peak-1, exposure=value/equity).items():
            _equal(row[key], expected, day+' '+key)
        _orders(planned, frames[t], items['held'], cash, equity, 90)
    _require(not records, '买入没有对应的冻结委托')
    final_buys = []
    for order in report['rebalance']:
        _require(order['price_type'] == 'close', '期末委托须按收盘执行')
        if order['action'] == 'buy':
            final_buys.append(dict(code=order['code'], amount=order['amount']))
        else:
            _require(order['action'] == 'sell' and order['code'] in pending, '期末卖单不符')
            reason, trigger, amount = pending.pop(order['code'])
            _require(order['reason'] == reason and order.get('trigger_day') == trigger, '期末触发记录不符')
            _equal(order['amount'], amount, '期末卖单金额')
    _require(not pending and final_buys == orders[-1], '期末委托遗漏')
    summary = report['summary']
    stats = _period(curve, 1., trades, CAPITAL)
    for key in ('n', 'wins', 'win_rate', 'account_return', 'max_dd', 'max_positions',
                'capital_utilization', 'realized_pnl'):
        _equal(summary[key], stats[key], key)
    floating = math.fsum(h['pnl'] for h in report['holdings'])
    _equal(summary['unrealized_pnl'], floating, '浮动损益')
    _equal(summary['cash'], cash, '期末现金')
    _equal(summary['end_value'], equity, '期末权益', .00501)
    _equal(summary['fees'], fees, '费用')
    _equal(summary['counts'].get('exit_blocked', 0), blocked, '卖出受阻次数')
    _equal(equity-CAPITAL, stats['realized_pnl']+floating, '累计损益', .0001)
