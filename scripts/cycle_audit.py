"""多策略共用一个 10 万元账户，按原始信号、成交记录和行情独立对账。"""
from __future__ import annotations

from datetime import date
import math

from scripts.reversal_validation import _can_fill, _closed, _equal, _number, _period, _require
from scripts.validate_reversal import CAPITAL, RULES


_LIMIT = 5


def _fee(gross, cost, sell=False):
    commission = max(RULES['min_fee'], gross * max(0., cost-RULES['stamp_tax']) / 200)
    rate = RULES['slippage'] + RULES['impact'] + (RULES['stamp_tax'] if sell else 0.)
    return round(commission + gross*rate/100, 2)


def _signal(frame, leg, code):
    _require(type(leg) is int and 0 <= leg < len(frame['signals']) and frame['available'][leg]
             and code in frame['signals'][leg], f"{frame['day']} {code} 对应策略缺少有效信号")


def _trace(lot, closed, frames, index, events, cost, period):
    """从实际入场股数出发追踪复权市值。卖出必须发生在到期后首个可成交的收盘。"""
    code, leg, qty = lot['code'], lot['leg'], lot['qty']
    buy = index[lot['buy']]
    _require(buy > 0 and type(qty) is int and qty > 0 and qty % 100 == 0, f'{code} 买入日或股数无效')
    _signal(frames[buy-1], leg, code)
    if closed:
        _require(lot['signal'] == frames[buy-1]['day'] and lot['exit_reason'] == '到期'
                 and 'trigger_day' not in lot, f'{code} 买入信号日或退出原因错误')
    q = frames[buy]['quotes'].get(code)
    _require(_can_fill(q, 'close', 'buy'), f'{code} 买入受阻')
    _equal(lot['entry'], q.close, f'{code} 买入收盘价')
    value = qty*q.close
    buy_fee = _fee(value, cost)
    basis = value+buy_fee
    _require(code not in events[buy]['buys'], f'{code} 同日重复买入')
    events[buy]['buys'][code] = basis
    due, blocked, price = buy+period, 0, q.close
    for t in range(buy, len(frames)):
        frame = frames[t]
        q = frame['quotes'].get(code)
        if t >= due:
            if _can_fill(q, 'close', 'sell'):
                _require(closed and lot['sell'] == frame['day'] and type(lot['delayed']) is int
                         and lot['delayed'] == t-due, f'{code} 应在到期后首个可成交收盘卖出，延期不符')
                gross = value/q.reference*q.close
                fee = _fee(gross, cost, True)
                proceeds = gross-fee
                pnl = round(proceeds-basis, 8)
                for key, expected in dict(exit=q.close, basis=basis, fees=buy_fee+fee,
                                          pnl=pnl, net=round(pnl/basis, 12)).items():
                    _equal(lot[key], expected, f'{code} {key}')
                events[t]['sales'].append((leg, proceeds, pnl))
                return buy_fee+fee, blocked
            blocked += 1
        if (t > buy and q and q.reference and q.reference > 0 and q.volume and q.volume > 0
                and math.isfinite(q.volume) and q.close and q.close > 0 and math.isfinite(q.close)):
            price = q.close
            value = value/q.reference*price
        _require(code not in events[t]['held'], f'{code} 跨策略重复持有')
        events[t]['held'][code] = (leg, value, value-basis)
    _require(not closed, f'{code} 未到期或始终无法卖出')
    for key, expected in dict(value=value, pnl=value-basis, price=price, days=len(frames)-1-buy).items():
        _equal(lot[key], expected, f'{code} 期末持仓 {key}')
    return buy_fee, blocked


def _ledger(report, events):
    branches = report['branches']
    realized = [0.] * len(branches)
    leg_peak, leg_dd = [1.] * len(branches), [0.] * len(branches)
    cash, peak = CAPITAL, 1.
    previous = {}
    for row, event in zip(report['curve'], events, strict=True):
        held, buys = event['held'], event['buys']
        # 昨日冻结的买入预算不能透支今日卖出所得或复用尚未腾出的持仓名额。
        _require(not previous.keys() & buys.keys() and len(previous)+len(buys) <= _LIMIT,
                 f"{row['day']} 重复开仓或超过 5 只持仓")
        cash -= math.fsum(buys.values())
        _require(cash >= -1e-6, f"{row['day']} 买入透支现金")
        for leg, proceeds, pnl in event['sales']:
            realized[leg] += pnl
            cash += proceeds
        floating = [0.] * len(branches)
        invested = [0.] * len(branches)
        for leg, value, pnl in held.values():
            floating[leg] += pnl
            invested[leg] += value
        value = math.fsum(invested)
        equity = cash+value
        nav = equity/CAPITAL
        peak = max(peak, nav)
        for key, expected in dict(cash=cash, nav=nav, positions=len(held), exposure=value/equity,
                                  dd=nav/peak-1).items():
            _equal(row[key], expected, row['day']+' '+key)
        _require(len(row['contributions']) == len(row['leg_nav']) == len(branches), '策略净值列数不符')
        for i, branch in enumerate(branches):
            contribution = (realized[i]+floating[i])/CAPITAL
            relative = 1+contribution*100/branch['weight'] if branch['weight'] else 1.
            leg_peak[i] = max(leg_peak[i], relative)
            leg_dd[i] = min(leg_dd[i], relative/leg_peak[i]-1)
            _equal(row['contributions'][i], contribution, f'{i} 策略贡献')
            _equal(row['leg_nav'][i], relative, f'{i} 策略净值')
        previous = held
    for i, branch in enumerate(branches):
        stats = _closed([x for x in report['trades'] if x['leg'] == i])
        stats.update(unrealized_pnl=floating[i], pnl=realized[i]+floating[i],
                     current_weight=invested[i]/equity, contribution=row['contributions'][i],
                     account_return=row['leg_nav'][i]-1, max_dd=leg_dd[i])
        for key, expected in stats.items():
            _equal(branch[key], expected, f'{i} 策略 {key}')
    return cash, equity, math.fsum(floating)


def _orders(report, frame, cash, equity, period):
    holdings = {h['code']: h for h in report['holdings']}
    for h in holdings.values():
        _equal(h['weight'], h['value']/equity, '期末持仓占比')
    due = {code for code, h in holdings.items() if h['days'] >= period-1}
    pending = {}
    for order in report['rebalance']:
        code = order['code']
        _require(order['price_type'] == 'close' and _number(order['amount']) > 0, '期末委托时点或金额错误')
        if order['action'] == 'buy':
            _signal(frame, order['leg'], code)
            _require(code not in holdings and code not in pending and order['signal'] == frame['day'],
                     f'{code} 期末买入委托错误')
            pending[code] = order['amount']
        else:
            _require(order['action'] == 'sell' and code in due and order['reason'] == '到期'
                     and order['leg'] == holdings[code]['leg'], f'{code} 期末卖出委托错误')
            _equal(order['amount'], holdings[code]['value'], f'{code} 期末卖出金额')
            due.remove(code)
    _require(not due and len(holdings)+len(pending) <= _LIMIT and sum(pending.values()) <= cash+1e-6,
             '遗漏卖出委托、期末超仓或委托透支')
    _equal(report['summary']['frozen'], math.fsum(pending.values()), '期末冻结资金')


def _annual(curve, trades):
    stats = _period(curve, 1., trades, CAPITAL)
    del stats['start_value'], stats['end_value'], stats['unrealized_change']
    values = [1.] + [r['nav'] for r in curve]
    changes = [end/start-1 for start, end in zip(values, values[1:])]
    mean = math.fsum(changes)/len(changes)
    sigma = math.sqrt(math.fsum((x-mean)**2 for x in changes)/max(1, len(changes)-1))
    annual = values[-1]**(242/len(curve))-1
    gains = math.fsum(max(t['pnl'], 0) for t in trades)
    losses = math.fsum(max(-t['pnl'], 0) for t in trades)
    winning = math.fsum(t['basis'] for t in trades if t['pnl'] > 0)
    stats.update(annualized_return=annual, sharpe=mean*math.sqrt(242)/sigma if sigma > 1e-12 else None,
                 calmar=annual/abs(stats['max_dd']) if stats['max_dd'] < 0 else None,
                 avg_positions=math.fsum(row['positions'] for row in curve)/len(curve),
                 profit_factor=gains/losses if losses else None,
                 weighted_win_rate=winning/math.fsum(t['basis'] for t in trades) if trades else None)
    return stats


def audit(report, frames, cost=.2, *, period=10):
    """区间首日空仓，跨年延续现金、持仓与净值高点。全策略统一按 D+period 收盘到期。"""
    try:
        _require(type(period) is int and 2 <= period <= 10, '持有周期须为 2 至 10 的整数')
        branches, curve, trades = report['branches'], report['curve'], report['trades']
        _require(_number(cost) >= 0 and branches and all(type(b['period']) is int and b['period'] == period
                                                        for b in branches), '费率或持有期限错误')
        days = [f['day'] for f in frames]
        _require(days and days == sorted(set(days)) == [r['day'] for r in curve]
                 and all(date.fromisoformat(d).isoformat() == d for d in days), '行情与账户日期不一致')
        _require(all(len(f['signals']) == len(f['available']) == len(branches) for f in frames),
                 '行情与策略数量不一致')
        index = {day: i for i, day in enumerate(days)}
        events = [dict(held={}, buys={}, sales=[]) for _ in days]
        fees = blocked = 0
        for closed, lots in ((True, trades), (False, report['holdings'])):
            for lot in lots:
                fee, skipped = _trace(lot, closed, frames, index, events, cost, period)
                fees += fee
                blocked += skipped
        cash, equity, floating = _ledger(report, events)
        _orders(report, frames[-1], cash, equity, period)
        summary = report['summary']
        stats = _annual(curve, trades)
        stats.update(fees=fees, cash=cash, pending=len(report['holdings']), cost_drag=fees/CAPITAL,
                     unrealized_pnl=floating, missing_days=sum(not all(f['available']) for f in frames))
        for key, expected in stats.items():
            _equal(summary[key], expected, key)
        _equal(summary['end_value'], equity, '期末权益', .00501)
        _equal(equity-CAPITAL, stats['realized_pnl']+floating, '账户累计损益', .0001)
        _equal(summary['counts'].get('exit_blocked', 0), blocked, '卖出受阻次数')
        _equal(summary['counts'].get('delayed', 0), sum(t['delayed'] > 0 for t in trades), '延期卖出笔数')
    except (KeyError, TypeError, IndexError, AttributeError, ZeroDivisionError) as exc:
        raise ValueError(f'账户字段缺失或格式错误 {exc}') from exc
