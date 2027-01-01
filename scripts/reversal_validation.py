"""独立核对强势反转回放，只使用传入的报告和行情，不重选参数。"""
from __future__ import annotations

import math
import random
from collections import defaultdict
from datetime import date


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _number(x):
    _require(type(x) in (int, float) and math.isfinite(x), '缺少有限数值')
    return x


def _equal(actual, expected, label, tolerance=1e-9):
    if expected is None:
        _require(actual is None, f'{label} 缺少样本时必须为空')
    else:
        _require(math.isclose(_number(actual), expected, rel_tol=1e-10, abs_tol=tolerance),
                 f'{label} 复核不符，记录 {actual}，复算 {expected}')


def _closed(trades):
    n = len(trades)
    wins = sum(t['net'] > 0 for t in trades)
    losses = sum(t['net'] < 0 for t in trades)
    return dict(n=n, wins=wins, losses=losses, flat=n-wins-losses,
                win_rate=wins/n if n else None, mean=math.fsum(t['net'] for t in trades)/n if n else None,
                realized_pnl=math.fsum(t['pnl'] for t in trades))


def _period(rows, start_nav, trades, capital):
    """年度起点为上一年末收盘权益。年内高点只从该起点记起，年末不强平。"""
    peak, dd = start_nav, 0.
    for row in rows:
        peak = max(peak, row['nav'])
        dd = min(dd, row['nav']/peak - 1)
    end_nav = rows[-1]['nav']
    closed = _closed(trades)
    return dict(**closed, start_value=start_nav*capital, end_value=end_nav*capital,
                account_return=end_nav/start_nav-1, max_dd=dd,
                unrealized_change=(end_nav-start_nav)*capital-closed['realized_pnl'],
                max_positions=max(r['positions'] for r in rows),
                capital_utilization=math.fsum(r['exposure'] for r in rows)/len(rows))


def _audit(report, capital, limit, period=5, *, allow_early=False):
    curve, summary = report['curve'], report['summary']
    trades, holdings = report['trades'], report['holdings']
    _require(len(report['branches']) == 1 and type(report['branches'][0]['period']) is int
             and report['branches'][0]['period'] == period, f'须为单策略固定持有 {period} 日的回放')
    days = [r['day'] for r in curve]
    _require(days and days == sorted(set(days)), '净值日期须非空且严格递增')
    _require(all(date.fromisoformat(d).isoformat() == d for d in days), '净值日期格式错误')
    index = {day: i for i, day in enumerate(days)}
    buys, sells = defaultdict(list), defaultdict(list)
    fees, periods = [], set()
    for t in trades:
        buy, sell = index[t['buy']], index[t['sell']]
        _require(buy == index[t['signal']] + 1 and buy < sell, '信号、买卖时点错误')
        _require(type(t['delayed']) is int and t['delayed'] >= 0, '卖出延期天数无效')
        if allow_early and 'trigger_day' in t:
            trigger = index[t['trigger_day']]
            _require(buy < trigger and trigger+1 < buy+period and sell-t['delayed'] == trigger+1,
                     '提前退出触发日、卖出日与延期天数不一致')
        else:
            _require(t['exit_reason'] == '到期' and 'trigger_day' not in t,
                     '固定持有回放不允许提前触发退出')
            periods.add(sell-buy-t['delayed'])
        basis = _number(t['basis'])
        _require(basis > 0 and _number(t['exit']) > 0, '卖出价或买入成本无效')
        _equal(t['net'], round(_number(t['pnl']) / basis, 12), '逐笔扣费收益', 1e-12)
        fees.append(_number(t['fees']))
        buys[buy].append((t, basis, t['fees']))
        sells[sell].append(t)
    _require(len(periods) <= 1 and periods <= {period, period+1}, '持有期限与延期天数不一致')
    for h in holdings:
        basis = _number(h['value']) - _number(h['pnl'])
        _require(basis > 0 and h['value'] > 0, '期末持仓金额无效')
        _equal(h['weight'], h['value'] / (capital*curve[-1]['nav']), '期末持仓占比')
        fees.append(basis - h['qty']*h['entry'])
        buys[index[h['buy']]].append((h, basis, fees[-1]))

    # 买入先占用现金，收盘卖出资金不可提前使用。卖出净回款由成本和净损益还原，
    # 不以最新股数乘卖价，避免把持有期除权参考价调整误判为差错。
    owned = set()
    cash, prev, peak = capital, 1., 1.
    daily = []
    for i, row in enumerate(curve):
        day = row['day']
        for lot, basis, total_fee in buys[i]:
            _require(i > 0 and lot['code'] not in owned, f'{day} 首日开仓或重复买入')
            _require(type(lot['qty']) is int and lot['qty'] > 0 and lot['qty'] % 100 == 0,
                     f'{day} 非整手买入')
            _require(_number(lot['entry']) > 0 and lot['leg'] == 0, f'{day} 入场价或策略无效')
            buy_fee = basis - lot['qty'] * lot['entry']
            _require(-1e-6 <= buy_fee <= total_fee+1e-6, f'{day} 买入费用错误')
            owned.add(lot['code'])
            cash -= basis
        _require(len(owned) <= limit and cash >= -.001, f'{day} 超过 {limit} 只持仓上限或资金透支')
        for trade in sells[i]:
            owned.remove(trade['code'])
            cash += trade['basis'] + trade['pnl']
        _equal(row['cash'], cash, f'{day} 现金', .001)
        _require(row['positions'] == len(owned), f'{day} 持仓数不一致')
        nav = _number(row['nav'])
        _require(nav > 0 and 0 <= _number(row['exposure']) <= 1 + 1e-10, f'{day} 净值或仓位无效')
        _equal(nav*capital*(1-row['exposure']), cash, f'{day} 资金利用率', .001)
        if not owned:
            _equal(cash, nav*capital, f'{day} 空仓权益', .001)
        _equal(math.fsum(row['contributions']), nav-1, f'{day} 策略损益贡献')
        peak = max(peak, nav)
        _equal(row['dd'], nav/peak-1, f'{day} 回撤')
        daily.append(nav/prev-1)
        prev = nav

    _require(owned == {h['code'] for h in holdings}, '期末持仓清单不一致')
    floating = math.fsum(h['pnl'] for h in holdings)
    value = math.fsum(h['value'] for h in holdings)
    total = _period(curve, 1., trades, capital)
    total.update(unrealized_pnl=floating, fees=math.fsum(fees), cash=cash, pending=len(holdings))
    _equal(total['end_value'], cash+value, '期末权益与现金持仓合计', .001)
    _equal(total['end_value']-capital, total['realized_pnl']+floating, '已实现与浮动损益合计', .001)
    _equal(math.prod(1+x for x in daily)-1, total['account_return'], '逐日复利')
    for key in ('n', 'wins', 'losses', 'flat', 'win_rate', 'mean', 'account_return', 'max_dd',
                'max_positions', 'capital_utilization', 'pending'):
        _equal(summary[key], total[key], key)
    for key in ('fees', 'cash', 'realized_pnl', 'unrealized_pnl', 'end_value'):
        _equal(summary[key], total[key], key, .00501 if key == 'end_value' else .001)
    _equal(summary['cost_drag'], total['fees']/capital, '费用占比')
    return total, daily, periods


def _delta(ten, five):
    return {key: five[key]-ten[key] if None not in (five[key], ten[key]) else None
            for key in ('win_rate', 'account_return', 'max_dd')}


def _bootstrap(ten, five):
    """配对差先按日期形成，再以连续交易日为块循环抽样，不滤除空仓或收益为零的日期。"""
    seed, draws = 20270101, 4000
    rng = random.Random(seed)
    diff = [b-a for a, b in zip(ten, five, strict=True)]
    n = len(diff)
    block = min(10, max(1, n//2))
    full, tail = divmod(n, block)
    doubled = diff + diff
    sums = [math.fsum(doubled[i:i+block]) for i in range(n)]
    remainders = [math.fsum(doubled[i:i+tail]) for i in range(n)]
    samples = []
    for _ in range(draws):
        total = math.fsum(sums[rng.randrange(n)] for _ in range(full))
        if tail:
            total += remainders[rng.randrange(n)]
        samples.append(total/n)
    samples.sort()
    return dict(seed=seed, draws=draws, days=n, block_days=block, exploratory=True,
                mean_daily_delta=math.fsum(diff)/n, ci95=[samples[99], samples[3899]],
                zero_days=diff.count(0.), both_flat_days=sum(x == y == 0 for x, y in zip(ten, five)),
                note='5 只减 10 只的账户日收益差，按日期配对并循环分块重采样。含首日及空仓日，'
                     'zero_days 为差值为零的天数。区间仅供探索，不是累计收益差或胜率差的区间。')


def validate_pair(ten, five, capital):
    """只校验两份原始账户报告。返回值均为 JSON 原生类型，收益和回撤使用小数。"""
    _require(_number(capital) > 0, '本金须为正数')
    try:
        ten_stats, ten_daily, ten_periods = _audit(ten, capital, 10)
        five_stats, five_daily, five_periods = _audit(five, capital, 5)
        _require(len(ten_periods | five_periods) <= 1, '两组到期撮合时点不同')
        days = [r['day'] for r in ten['curve']]
        _require(days == [r['day'] for r in five['curve']], '两组交易日未对齐')
        for a, b in zip(ten['curve'], five['curve']):
            _require(all(a[k] == b[k] for k in ('benchmark', 'available', 'regime')),
                     f"{a['day']} 两组基准或数据覆盖不一致")
        annual = []
        start = 0
        for end, day in enumerate(days, 1):
            year = day[:4]
            if end < len(days) and days[end][:4] == year:
                continue
            row = dict(year=year, start=days[start], end=day, days=end-start)
            for key, report in [('ten', ten), ('five', five)]:
                curve = report['curve']
                start_nav = curve[start-1]['nav'] if start > 0 else 1.
                sales = [t for t in report['trades'] if t['sell'][:4] == year]
                row[key] = _period(curve[start:end], start_nav, sales, capital)
            row['delta'] = _delta(row['ten'], row['five'])
            annual.append(row)
            start = end
        for key, stats in [('ten', ten_stats), ('five', five_stats)]:
            _equal(math.prod(1+y[key]['account_return'] for y in annual)-1, stats['account_return'], '逐年复利')
            for field in ('n', 'wins', 'losses', 'flat', 'realized_pnl'):
                _equal(math.fsum(y[key][field] for y in annual), stats[field], '年度合计 ' + field)
    except (KeyError, TypeError, IndexError, ZeroDivisionError) as exc:
        raise ValueError(f'回放记录缺字段或格式错误，无法复核 {exc}') from exc
    return dict(passed=True, start=days[0], end=days[-1], days=len(days), ten=ten_stats, five=five_stats,
                delta=_delta(ten_stats, five_stats), annual=annual, bootstrap=_bootstrap(ten_daily, five_daily),
                notes=['逐笔与账户复核通过仅代表报告内部一致，未独立核实原始行情或成交可得性。',
                       '年度收益衔接上一年末权益，期内回撤从当年起点重新计算。平仓按卖出日归属，浮动盈亏计入净值。'])


def _can_fill(quote, kind, side):
    price = getattr(quote, kind, None)
    volume = getattr(quote, 'volume', None)
    if not (price and math.isfinite(price) and price > 0 and volume and math.isfinite(volume) and volume > 0):
        return False
    if side == 'buy':
        return not quote.upper or price < quote.upper - 1e-6
    return bool(quote.reference and quote.reference > 0 and (not quote.lower or price > quote.lower + 1e-6))


def validate_timing(report, frames, capital, buy_kind, sell_kind, offset):
    """按信号次日 D 买入，独立核对 D+offset 首个可成交时点、持有期间市值及年度账目。"""
    _require(type(offset) is int and offset in (5, 6), '本金、买卖时点或持有天数无效')
    return _validate_execution(report, frames, capital, buy_kind, sell_kind, 5, offset)


def validate_horizon(report, frames, capital, buy_kind, sell_kind, period):
    """所有买卖时点均在买入日 D 后第 period 个交易日到期，不额外顺延开盘委托。"""
    return validate_walkforward(report, frames, capital, buy_kind, sell_kind, period, None)


def validate_walkforward(report, frames, capital, buy_kind, sell_kind, period, early_exit):
    """逐持仓重算首次提前退出信号和次日委托。规则必须无副作用，基准到期日为 D+period。"""
    _require(type(period) is int and 2 <= period <= 10, '持有周期须为 2 至 10 的整数')
    _require(early_exit is None or callable(early_exit), '提前退出规则须为函数或空值')
    result = _validate_execution(report, frames, capital, buy_kind, sell_kind, period, period, early_exit)
    result['quarterly'] = _slices(report, capital, result['total'], 'quarter')
    return result


def _slices(report, capital, total, field):
    def label_of(day):
        if field == 'year':
            return day[:4]
        return f"{day[:4]}Q{(int(day[5:7])-1)//3+1}"

    curve, rows = report['curve'], []
    start = 0
    for end, point in enumerate(curve, 1):
        day = point['day']
        label = label_of(day)
        if end < len(curve) and label_of(curve[end]['day']) == label:
            continue
        first = curve[start]['day']
        sales = [t for t in report['trades'] if first <= t['sell'] <= day]
        stats = _period(curve[start:end], curve[start-1]['nav'] if start else 1., sales, capital)
        rows.append({field: label, 'start': first, 'end': day, 'days': end-start, **stats})
        start = end
    _equal(math.prod(1+r['account_return'] for r in rows)-1, total['account_return'], '分期复利')
    for key in ('n', 'wins', 'losses', 'flat', 'realized_pnl'):
        _equal(math.fsum(r[key] for r in rows), total[key], '分期合计 ' + key)
    return rows


def _validate_execution(report, frames, capital, buy_kind, sell_kind, period, offset, early_exit=None):
    _require(_number(capital) > 0 and buy_kind in ('open', 'close') and sell_kind in ('open', 'close'),
             '本金、买卖时点或持有天数无效')
    try:
        total, _, periods = _audit(report, capital, 5, period, allow_early=early_exit is not None)
        curve = report['curve']
        days = [f['day'] for f in frames]
        _require(days == [p['day'] for p in curve], '行情日期与账户不一致')
        index = {d: i for i, d in enumerate(days)}
        _require(periods <= {offset}, '实际到期日不符')
        values = [0.] * len(days)
        blocked = 0
        pending_sales = {}
        for lot in report['trades'] + report['holdings']:
            code, buy = lot['code'], index[lot['buy']]
            source = frames[buy-1]
            _require(source['available'][0] and code in source['signals'][0], f'{code} 缺少前一日买入信号')
            quote = frames[buy]['quotes'].get(code)
            _require(_can_fill(quote, buy_kind, 'buy'), f'{code} 买入价涨停或无成交')
            _equal(lot['entry'], getattr(quote, buy_kind), f'{code} 买入时点价格')
            value = principal = lot['entry'] * lot['qty']
            stop = index[lot['sell']] if 'sell' in lot else len(days)
            due, reason, trigger_day, peak = buy+offset, '到期', None, 0.
            for t in range(buy, min(stop+1, len(days))):
                q = frames[t]['quotes'].get(code)
                _require(t != stop or t >= due, f'{code} 卖出早于规则触发后的可交易日')
                if t >= due:
                    fillable = _can_fill(q, sell_kind, 'sell')
                    if t == stop:
                        _require(fillable, f'{code} 卖出价跌停或无成交')
                        _require(lot['exit_reason'] == reason and lot.get('trigger_day') == trigger_day
                                 and lot['delayed'] == t-due, f'{code} 卖出原因、触发日或延期不一致')
                        price = getattr(q, sell_kind)
                        _equal(lot['exit'], price, f'{code} 卖出时点价格')
                        pnl = value / q.reference * price - principal - lot['fees']
                        _equal(lot['pnl'], pnl, f'{code} 复权后盈亏', .00001)
                        break
                    _require(not fillable, f'{code} {days[t]} 可以卖出，延迟或留仓缺乏依据')
                    blocked += 1
                if (q and q.reference and q.reference > 0 and q.close and q.close > 0
                        and math.isfinite(q.close) and q.volume and q.volume > 0 and math.isfinite(q.volume)):
                    value = (lot['qty'] if t == buy else value/q.reference) * q.close
                    if early_exit is not None:
                        ret = value/principal-1
                        peak = max(peak, ret)
                        if t > buy and t+1 < due:
                            signal = early_exit(frames[t], code, t-buy, ret, peak)
                            _require(isinstance(signal, str) and (not signal or signal.strip() not in ('', '到期')),
                                     '提前退出规则须返回空串或有效退出原因')
                            if signal:
                                due, reason, trigger_day = t+1, signal.strip(), days[t]
                values[t] += value
            if stop == len(days):
                _equal(lot['value'], value, f'{code} 期末市值', .001)
                if due <= len(days):
                    pending_sales[code] = (reason, trigger_day, value)
        for row, value in zip(curve, values):
            _equal(row['nav']*capital, row['cash']+value, row['day']+' 盯市权益', .001)
        for order in report['rebalance']:
            if order['action'] == 'buy':
                _require(order['code'] in frames[-1]['signals'][0] and frames[-1]['available'][0],
                         '期末买入委托缺少当日信号')
            else:
                code = order['code']
                _require(order['action'] == 'sell' and code in pending_sales, f'{code} 期末卖出委托无依据')
                reason, trigger_day, value = pending_sales.pop(code)
                _require(order['reason'] == reason and order['price_type'] == sell_kind
                         and order.get('trigger_day') == trigger_day, f'{code} 期末卖出委托与触发记录不一致')
                _equal(order['amount'], value, f'{code} 期末委托市值', .001)
        _require(not pending_sales, '遗漏期末卖出委托')
        _equal(report['summary']['counts'].get('exit_blocked', 0), blocked, '卖出受阻次数')
        annual = _slices(report, capital, total, 'year')
    except (KeyError, TypeError, IndexError, ZeroDivisionError, AttributeError) as exc:
        raise ValueError(f'时点核对记录缺失或格式错误 {exc}') from exc
    return dict(passed=True, total=total, annual=annual, blocked_exit_days=blocked,
                start=days[0], end=days[-1], days=len(days))
