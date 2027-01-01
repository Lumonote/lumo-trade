"""单策略连续账户，按当日收盘风险信号安排次日收盘退出。"""
from __future__ import annotations

from collections import deque
from decimal import Decimal
import math

from analysis.portfolio_execution import Expiry, _Book, _performance, _stats, transaction_fees
from analysis.portfolio_policy import normalize
from scripts.cycle_audit import _fee
from scripts.leader_forward import _fresh
from scripts.regime_forward import _enter, _orders, _validate
from scripts.reversal_validation import _can_fill, _equal, _number, _period, _require
from scripts.rotation_review import SIZING
from scripts.validate_reversal import CAPITAL, LEG, RULES


_STOP = '亏损退出'
_INDEPENDENT = '个股独立风险'
_CUT = '主动降仓'


def _inputs(frames, periods, targets, stops, cost):
    _validate(frames, periods, targets, cost)
    _require(len(stops) == len(frames) and all(_number(s) >= 0 for s in stops),
             '每日亏损阈值须与行情等长且为非负数')
    _require(all('independent' not in f or isinstance(f['independent'], (set, frozenset)) for f in frames),
             '个股独立风险名单须为集合')
    _require(all(type(f.get('entry_only', False)) is bool for f in frames), 'entry_only 须为布尔值')
    for frame in frames:
        budget = frame.get('budget')
        if budget is None:
            continue
        _require(isinstance(budget, (tuple, list)) and len(budget) == 4, '预算须包含四项参数')
        stock, risk, threshold, factor = budget
        _require(0 <= _number(stock) <= 100 and 0 <= _number(risk) <= 100
                 and _number(threshold) >= 0 and 0 <= _number(factor) <= 1, '预算、回撤阈值或缩减比例无效')


def _budget(frame, target, dd):
    spec = frame.get('budget')
    if spec is None:
        return dict(target=target, stock=SIZING['stock_cap'], risk=SIZING['risk_pct'], dd=dd, cut=False)
    stock, risk, threshold, factor = spec
    cut = -dd+1e-12 >= threshold
    if cut:
        # 防止 90 × 0.7 以二进制浮点数表示时比 63 小一个舍入单位。
        target = math.floor(target*factor+1e-12)
        stock *= factor
        risk *= factor
    return dict(target=target, stock=stock, risk=risk, dd=dd, cut=cut)


def _decide(book, frame, t, target, stop):
    events, eligible = [], []
    independent = frame.get('independent')
    reduce_position = target < 90 and not frame.get('entry_only', False)
    for code, lot in book.held.items():
        if lot.due == t+1:
            events.append(dict(code=code, action='卖出', reason='到期'))
        elif lot.due > t+1 and (stop or reduce_position):
            fee = transaction_fees(lot.value, 'sell', book.policy, book.cost)
            net = (lot.value-fee-lot.basis)/lot.basis
            eligible.append((net, code, lot))

    def schedule(lot, reason):
        lot.due, lot.trigger = t+1, reason
        book.rule_days[lot.code] = frame['day']
        events.append(dict(code=lot.code, action='卖出', reason=reason))

    remaining = []
    for net, code, lot in eligible:
        if (stop and net <= -stop+1e-12 and (independent is None or code in independent)
                and _fresh(frame['quotes'].get(code))):
            schedule(lot, _STOP if independent is None else _INDEPENDENT)
        elif reduce_position:
            remaining.append((net, code, lot))
    if remaining:
        excess = math.fsum(lot.value for _, _, lot in remaining) - book.equity*target/100
        for _, _, lot in sorted(remaining):
            if excess <= 1e-8:
                break
            schedule(lot, _CUT)
            excess -= lot.value
    return events


def forward(frames, periods, targets, stops, *, cost=.2, verify_ledger=True):
    """按信号日锁定期限。当日有 independent 名单时，仅对名单内股票触发亏损退出。

    空集关闭当日亏损退出，缺少该字段则沿用全部持仓。到期和主动降仓不受名单影响。
    entry_only 为真时，目标只约束新增买单，已排定的卖单照常执行。
    budget 为单股上限、风险预算（均为百分数）、20 日回撤阈值及缩减系数（均为小数）。
    """
    _inputs(frames, periods, targets, stops, cost)
    policy = normalize(dict(RULES, max_positions=5, price_type='close', **SIZING))
    leg = dict(LEG, period=periods[0])
    book = _Book([leg], policy, CAPITAL, cost, expiry=Expiry('close'), risk_period=5)
    curve, orders, events, peak = [], [], [], 1.
    budgets = [] if any(f.get('budget') is not None for f in frames) else None
    window = deque([1.], maxlen=20)
    for t, frame in enumerate(frames):
        book.advance(t, frame)
        leg['period'] = periods[t]
        equity = book.equity
        nav = equity/CAPITAL
        target = targets[t]
        if budgets is not None:
            window.append(nav)
            current = _budget(frame, target, nav/max(window)-1)
            budgets.append(current)
            target = current['target']
            policy['stock_cap'], policy['risk_pct'] = current['stock'], current['risk']
        policy['cash_pct'] = 100-target
        events.append(_decide(book, frame, t, target, stops[t]))
        book.plan(t, frame, None)
        orders.append([dict(code=o['code'], amount=o['amount']) for o in book.pending])
        peak = max(peak, nav)
        curve.append(dict(day=frame['day'], nav=nav, dd=nav/peak-1, cash=book.cash,
                          positions=len(book.held), exposure=(equity-book.cash)/equity))
    holdings = [p.holding(equity, t) for p in book.held.values()]
    summary = dict(**_stats(book.trades), **_performance(curve), end_value=round(equity, 2),
                   fees=book.fees, cost_drag=book.fees/CAPITAL, cash=book.cash,
                   realized_pnl=sum(book.realized), unrealized_pnl=sum(h['pnl'] for h in holdings),
                   pending=len(holdings), frozen=sum(o['amount'] for o in book.pending), counts=dict(book.counts))
    result = dict(summary=summary, curve=curve, trades=book.trades[::-1], holdings=holdings,
                  rebalance=book.rebalance(t), daily_orders=orders, daily_events=events)
    if budgets is not None:
        result['budgets'] = budgets
    if verify_ledger:
        verify(result, frames, periods, targets, stops, cost=cost)
    return result


def _expected(held, frame, t, equity, target, stop, reasons, cost):
    """从独立盯市值求次日到期、亏损和降仓清单，已在途的卖单不再参与排名。"""
    day = frame['day']
    events = [dict(code=c, action='卖出', reason='到期') for c, p in held.items() if p.due == t+1]
    returns = {}
    for code, pos in held.items():
        if pos.due <= t+1:
            continue
        net = (pos.value-_fee(pos.value, cost, True)-pos.basis)/pos.basis
        if (stop and -net >= stop-1e-12 and _fresh(frame['quotes'].get(code))
                and ('independent' not in frame or code in frame['independent'])):
            pos.due, pos.trigger = t+1, day
            reasons[code] = _INDEPENDENT if 'independent' in frame else _STOP
            events.append(dict(code=code, action='卖出', reason=reasons[code]))
        else:
            returns[code] = net
    if target < 90 and not frame.get('entry_only', False):
        while math.fsum(held[c].value for c in returns) > equity*target/100+1e-8:
            code = min(returns, key=lambda c: (returns[c], c))
            del returns[code]
            held[code].due, held[code].trigger = t+1, day
            reasons[code] = _CUT
            events.append(dict(code=code, action='卖出', reason=_CUT))
    return events


def _settle(pos, reason, day, t, price, cost):
    trade = pos.record
    _require(trade.get('sell') == day and trade['delayed'] == t-pos.due and trade['exit_reason'] == reason
             and trade.get('trigger_day') == pos.trigger, f"{day} {trade['code']} 卖出日期、触发或原因不符")
    fee = _fee(pos.value, cost, True)
    proceeds = pos.value-fee
    pnl = round(proceeds-pos.basis, 8)
    for key, expected in dict(exit=price, fees=pos.buy_fee+fee, basis=pos.basis,
                              pnl=pnl, net=round(pnl/pos.basis, 12)).items():
        _equal(trade[key], expected, day+' '+key)
    return proceeds, fee


def _check_budget(frame, record, target, navs):
    """按独立复算的账户净值重建预算，不以报告回撤决定是否降档。"""
    dd = navs[-1]/max(navs[-20:])-1
    spec = frame.get('budget')
    stock, risk = SIZING['stock_cap'], SIZING['risk_pct']
    cut = False
    if spec is not None:
        stock, risk, threshold, factor = spec
        cut = dd <= -threshold+1e-12
        if cut:
            target = int(Decimal(str(factor))*target)
            stock, risk = stock*factor, risk*factor
    _require(type(record['target']) is int and record['target'] == target and record['cut'] is cut,
             frame['day']+' 预算目标或回撤降档错误')
    for key, value in dict(stock=stock, risk=risk, dd=dd).items():
        _equal(record[key], value, frame['day']+' 预算 '+key)
    return target, stock, risk


def _check_orders(planned, frame, held, cash, equity, target, stock, risk):
    """核验总预算、单股上限以及按五日波动估计的风险预算。"""
    codes = {o['code'] for o in planned}
    _require(len(codes) == len(planned) and not codes.intersection(held) and len(codes)+len(held) <= 5,
             '委托重复或超过持仓上限')
    _require(not codes or (frame['available'][0] and codes <= frame['signals'][0].keys()), '委托缺少信号')
    if frame['regime'] == 'risk_off':
        target = min(target, 30)
    elif frame['regime'] not in ('risk_on', 'neutral', 'recovery'):
        target = 0
    available = max(0., cash-equity*(100-target)/100)
    _require(math.fsum(o['amount'] for o in planned) <= available+1e-6, '委托超出总预算')
    for order in planned:
        returns = frame['quotes'][order['code']].returns or ()
        distance = 10.
        if len(returns) >= 10 and all(type(x) in (float, int) and math.isfinite(x) for x in returns):
            mean = math.fsum(returns)/len(returns)
            variance = math.fsum((x-mean)**2 for x in returns)/(len(returns)-1)
            if variance > 1e-14:
                distance = math.sqrt(variance*5)
        limit = equity*risk/max(distance, .01) if risk else equity
        _require(0 < _number(order['amount']) <= min(limit, equity*stock/100)+1e-6,
                 '单股委托超过持仓或风险预算')


def verify(report, frames, periods, targets, stops, *, cost=.2):
    """仅用冻结买单与原行情重建账户，复核卖出优先级、整手成交、费用、资金及期末委托。"""
    _inputs(frames, periods, targets, stops, cost)
    curve, orders, events = report['curve'], report['daily_orders'], report['daily_events']
    lots = report['trades']+report['holdings']
    records = {(x['buy'], x['code']): x for x in lots}
    _require(len(records) == len(lots), '重复买入记录')
    held, reasons, cash, peak, fees, blocked = {}, {}, CAPITAL, 1., 0., 0
    budgeted = any(f.get('budget') is not None for f in frames)
    _require(('budgets' in report) == budgeted and (not budgeted or len(report['budgets']) == len(frames)),
             '预算记录缺失或长度不符')
    navs = [1.]
    for t, (frame, point, planned, decisions) in enumerate(zip(frames, curve, orders, events, strict=True)):
        day = frame['day']
        _require(point['day'] == day, '交易日期不符')
        if t:
            for order in orders[t-1]:
                pos = _enter(order, frame, frames[t-1], records, t+periods[t-1], cost)
                if pos:
                    cash -= pos.basis
                    fees += pos.buy_fee
                    held[order['code']] = pos
            _require(cash >= -1e-6, '开仓透支现金')
        for code, pos in list(held.items()):
            q = frame['quotes'].get(code)
            if pos.record['buy'] != day and _fresh(q):
                pos.value = pos.value/q.reference*q.close
            if pos.due <= t:
                if not _can_fill(q, 'close', 'sell'):
                    blocked += 1
                    continue
                proceeds, fee = _settle(pos, reasons.pop(code, '到期'), day, t, q.close, cost)
                cash += proceeds
                fees += fee
                del held[code]
        value = math.fsum(p.value for p in held.values())
        equity = cash+value
        nav = equity/CAPITAL
        peak = max(peak, nav)
        for key, expected in dict(cash=cash, positions=len(held), nav=nav, dd=nav/peak-1,
                                  exposure=value/equity).items():
            _equal(point[key], expected, day+' '+key)
        target = targets[t]
        if budgeted:
            navs.append(nav)
            target, stock, risk = _check_budget(frame, report['budgets'][t], target, navs)
            _check_orders(planned, frame, held, cash, equity, target, stock, risk)
        else:
            _orders(planned, frame, held, cash, equity, target)
        _require(decisions == _expected(held, frame, t, equity, target, stops[t], reasons, cost),
                 day+' 卖出规则或顺序不符')
    _require(not records and len(held) == len(report['holdings']), '遗漏成交或持仓错误')
    for pos in held.values():
        _require('sell' not in pos.record, '仍在持仓中却记录卖出')
        _equal(pos.record['value'], pos.value, '持仓市值')
        _equal(pos.record['pnl'], pos.value-pos.basis, '持仓浮盈')
        _equal(pos.record['weight'], pos.value/equity, '持仓占比')
    pending = {c: p for c, p in held.items() if p.due <= t+1}
    final_buys = []
    for order in report['rebalance']:
        _require(order['price_type'] == 'close', '委托必须收盘执行')
        code = order['code']
        if order['action'] == 'buy':
            final_buys.append(dict(code=code, amount=order['amount']))
        else:
            pos = pending.pop(code, None)
            _require(order['action'] == 'sell' and pos is not None and order.get('trigger_day') == pos.trigger
                     and order['reason'] == reasons.get(code, '到期'), '期末卖单或触发日不一致')
            _equal(order['amount'], pos.value, '期末卖单市值')
    _require(not pending and final_buys == orders[-1], '期末委托缺失或不一致')
    summary = report['summary']
    stats = _period(curve, 1., report['trades'], CAPITAL)
    for key in ('n', 'wins', 'win_rate', 'account_return', 'max_dd', 'max_positions',
                'capital_utilization', 'realized_pnl'):
        _equal(summary[key], stats[key], key)
    floating = math.fsum(p.value-p.basis for p in held.values())
    _equal(summary['unrealized_pnl'], floating, '浮动损益')
    _equal(summary['cash'], cash, '期末现金')
    _equal(summary['end_value'], equity, '期末权益', .00501)
    _equal(summary['fees'], fees, '交易费用')
    _equal(summary['frozen'], math.fsum(o['amount'] for o in orders[-1]), '冻结金额')
    _equal(summary['counts'].get('exit_blocked', 0), blocked, '卖出受阻次数')
    _equal(equity-CAPITAL, stats['realized_pnl']+floating, '累计损益', .0001)
