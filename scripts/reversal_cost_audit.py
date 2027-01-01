"""离线重建原双方案的逐日账单。费用归因固定原成交，不做免费重跑。

每年延续上年持仓，胜负按平仓日归属，费用按发生日归属。每日以昨持仓
市值除以当日参考价计算等效份额，另列相对原股数直接计价的差额。
"""
from collections import defaultdict
import csv
import gzip
from itertools import groupby
import json
from math import isclose, isfinite
from pathlib import Path
from statistics import mean


OOS = Path('results/reversal_oos_20270101')
HISTORY = Path('results/reversal_history_20270101')
OUTPUT = Path('results/reversal_walkforward_20270101/交易归因.csv')


def read(path):
    with gzip.open(path, 'rt', encoding='utf8') as stream:
        return json.load(stream)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check(actual, expected, name, tol=1e-6):
    require(isclose(actual, expected, rel_tol=0, abs_tol=tol), f'{name} 不符 {actual} / {expected}')


def prices(home):
    """按冻结行情清单取值，与成交报告独立。保留停牌日和无入选日。"""
    manifest = read(home/'manifest.json.gz')
    fields = manifest['quote_fields']
    previous = ''
    for item in manifest['days']:
        day = item['day']
        frame = read(home/'frames'/(day.replace('-', '')+'.json.gz'))
        require(previous < day == frame['day'] and item == frame['coverage'], '行情清单错位 '+day)
        previous = day
        index = int(item['industry'] == 'SW2')
        yield dict(day=day, signals=set(frame['signals'][index]) if item['used'] else set(),
                   quotes={c:dict(zip(fields, raw, strict=True)) for c, raw in frame['quotes'].items()})


def fee(value, rules, cost, selling):
    """按原账单的费率单位独立计算，佣金最低额逐边生效。"""
    tax = rules['stamp_tax']
    broker = max(rules['min_fee'], value * max(cost-tax, 0) / 200)
    friction = rules['slippage'] + rules['impact']
    return round(broker + value * (friction + (tax if selling else 0)) / 100, 2)


def tradable(q, side):
    return all(v and isfinite(v) and v > 0 for v in (q.get('volume'), q.get('reference'), q.get(side)))


def verify_source(frames, books, root, *, complete):
    """在原始文件可用处复核冻结行情。选参段部分日线只留有行情快照。"""
    for frame, *accounts in zip(frames, *books, strict=True):
        day = frame['day'].replace('-', '')
        codes = set.union(*(d['held'] for d in accounts))
        for method, fields in [
            ('daily', {'open':'open', 'close':'close', 'reference':'pre_close', 'volume':'vol'}),
            ('stk_limit', {'upper':'up_limit', 'lower':'down_limit'}),
        ]:
            path = root/method/(day+'.json.gz')
            if not path.exists() and not complete:
                continue
            raw = {}
            if codes:
                for row in read(path):
                    code = row['ts_code'][:6]
                    if code in codes:
                        require(row['trade_date'] == day and code not in raw, day+' '+code+' 原始行情错位')
                        raw[code] = row
            for code in codes:
                q = frame['quotes'].get(code)
                label = day+' '+code
                if method == 'daily':
                    require(bool(q) == (code in raw), label+' 持仓日行情缺失')
                if not q or code not in raw:
                    continue
                for key, field in fields.items():
                    if raw[code][field] is not None:
                        check(q[key], raw[code][field], label+' '+field)
            for account in accounts:
                account[method] = len(account['held'] & raw.keys() & frame['quotes'].keys())


def ledger(plan, frames, capital, rules, cost):
    """只从原账单读取买入日期、股数与标的。卖出、延迟、浮盈、费用和净值均重新计算。"""
    report = plan['report']
    summary = report['summary']
    period, sell = plan['period'], plan['sell']
    require(plan['buy'] == rules['price_type'] == 'close' and sell in ('open', 'close'), '成交时点错误')
    buys = defaultdict(list)
    for lot in report['trades'] + report['holdings']:
        buys[lot['buy']].append(lot)
    cash = equity = peak = capital
    book, daily = {}, []
    for i, (frame, point) in enumerate(zip(frames, report['curve'], strict=True)):
        day = frame['day']
        require(day == point['day'], '净值日期错位 '+day)
        buy_fees = sell_fees = gross = raw_gain = 0.
        adjusted = deferred = 0
        closed = []
        orders = buys.pop(day, [])
        for lot in orders:
            code, qty = lot['code'], lot['qty']
            label = day+' '+code
            require(i > 0 and code in frames[i-1]['signals'] and code not in book, label+' 信号或持仓异常')
            require(lot.get('signal', frames[i-1]['day']) == frames[i-1]['day'], label+' 信号非前一日')
            require(type(qty) is int and qty > 0 and qty % 100 == 0, label+' 非整手')
            q = frame['quotes'].get(code, {})
            require(tradable(q, 'close') and (not q['upper'] or q['close'] < q['upper']-1e-6),
                    label+' 无法买入')
            check(lot['entry'], q['close'], label+' 买价')
            value = q['close'] * qty
            paid = fee(value, rules, cost, False)
            buy_fees += paid
            cash -= value + paid
            book[code] = dict(record=lot, value=value, basis=value+paid, paid=paid, start=i, price=q['close'])
        require(cash >= -1e-6, day+' 透支')
        held_today = set(book)
        for code, position in list(book.items()):
            age = i-position['start']
            if not age:
                continue
            lot = position['record']
            label = day+' '+code
            q = frame['quotes'].get(code, {})
            exiting = (age >= period and tradable(q, sell) and
                       (not q['lower'] or q[sell] > q['lower']+1e-6))
            require(exiting == (lot.get('sell') == day), label+' 到期或顺延错误')
            if age >= period and not exiting:
                deferred += 1
            if not exiting and not tradable(q, 'close'):
                continue
            price = q[sell if exiting else 'close']
            adjusted += int(abs(position['price']-q['reference']) > 1e-6)
            value = position['value']/q['reference']*price
            gross += value-position['value']
            raw_gain += (price-position['price'])*lot['qty']
            if not exiting:
                position.update(value=value, price=price)
                continue
            paid = fee(value, rules, cost, True)
            sell_fees += paid
            cash += value-paid
            pnl = round(value-paid-position['basis'], 8)
            check(lot['exit'], price, label+' 卖价')
            check(lot['basis'], position['basis'], label+' 成本')
            check(lot['fees'], position['paid']+paid, label+' 费用')
            check(lot['pnl'], pnl, label+' 净盈亏')
            check(lot['net'], pnl/position['basis'], label+' 净收益率', 1e-10)
            require(lot['delayed'] == age-period, label+' 延迟天数错误')
            closed.append(lot)
            del book[code]
        before = equity
        equity = cash + sum(p['value'] for p in book.values())
        peak = max(peak, equity)
        check(equity-before, gross-buy_fees-sell_fees, day+' 当日损益')
        check(point['cash'], cash, day+' 现金')
        check(point['nav']*capital, equity, day+' 权益')
        check(point['dd'], equity/peak-1, day+' 回撤', 1e-10)
        require(point['positions'] == len(book), day+' 持仓数不符')
        daily.append(dict(day=day, before=before, equity=equity, gross=gross, raw=raw_gain,
                          adjusted=adjusted, buys=len(orders), buy_fees=buy_fees, sell_fees=sell_fees,
                          pending=len(book), deferred=deferred, closed=closed, held=held_today))
    require(not buys and len(book) == len(report['holdings']) == summary['pending'], '持仓记录缺失')
    for p in book.values():
        lot = p['record']
        require('sell' not in lot, '已平仓股票仍在持仓')
        check(lot['value'], p['value'], lot['code']+' 期末市值')
        check(lot['pnl'], p['value']-p['basis'], lot['code']+' 未平仓净盈亏')
    check(summary['cash'], cash, '期末现金')
    check(summary['end_value'], round(equity, 2), '期末权益')
    check(summary['fees'], sum(d['buy_fees']+d['sell_fees'] for d in daily), '总费用')
    check(summary['realized_pnl'], sum(x['pnl'] for x in report['trades']), '已实现盈亏')
    check(summary['unrealized_pnl'], sum(x['pnl'] for x in report['holdings']), '未实现盈亏')
    check(equity-capital, summary['realized_pnl']+summary['unrealized_pnl'], '净盈亏')
    check(sum(d['deferred'] for d in daily), summary['counts'].get('exit_blocked', 0), '到期顺延')
    return daily


def summarize(days):
    """胜率以平仓笔数为分母。盈亏平衡胜率按平均净金额计算，持平占比不变。"""
    closed = [lot for day in days for lot in day['closed']]
    wins = [x for x in closed if x['pnl'] > 0]
    losses = [x for x in closed if x['pnl'] < 0]
    win = mean(x['pnl'] for x in wins) if wins else None
    loss = mean(x['pnl'] for x in losses) if losses else None
    threshold = -loss/(win-loss)*(len(wins)+len(losses))/len(closed) if wins and losses else None
    before, end = days[0]['before'], days[-1]['equity']
    peak, drawdown = before, 0.
    for day in days:
        peak = max(peak, day['equity'])
        drawdown = min(drawdown, day['equity']/peak-1)
    totals = {k:sum(d[k] for d in days) for k in ('buys', 'gross', 'raw', 'adjusted', 'buy_fees',
                                                  'sell_fees', 'deferred')}
    costs = totals['buy_fees']+totals['sell_fees']
    realized = sum(x['pnl'] for x in closed)
    check(end-before, totals['gross']-costs, '期间损益')
    return {
        '起始日':days[0]['day'], '截止日':days[-1]['day'], '交易日数':len(days),
        '买入笔数':totals['buys'], '平仓笔数':len(closed), '盈利笔数':len(wins), '亏损笔数':len(losses),
        '盈利胜率':len(wins)/len(closed) if closed else None, '平均净盈利元':win, '平均净亏损元':loss,
        '金额盈亏平衡胜率':threshold, '每笔净期望元':realized/len(closed) if closed else None,
        '平均盈利率':mean(x['net'] for x in wins) if wins else None,
        '平均亏损率':mean(x['net'] for x in losses) if losses else None,
        '期初权益元':before, '期末权益元':end, '账户收益率':end/before-1, '最大回撤':drawdown,
        '原股数价差元':totals['raw'], '参考价调整股日数':totals['adjusted'],
        '参考价调整贡献元':totals['gross']-totals['raw'], '原成交扣费前损益元':totals['gross'],
        '买入费用元':totals['buy_fees'], '卖出费用元':totals['sell_fees'], '账单费用元':costs,
        '净损益元':end-before, '已平仓净损益元':realized, '浮动净损益变动元':end-before-realized,
        '期末持仓数':days[-1]['pending'], '到期受阻股日数':totals['deferred'],
        '含买卖日持仓股日数':sum(len(d['held']) for d in days),
        '原始日线复核股日数':sum(d.get('daily', 0) for d in days),
        '原始限价复核股日数':sum(d.get('stk_limit', 0) for d in days),
    }


def audit():
    for key, home in [('proxy', OOS/'moneyflow'), ('eastmoney', OOS/'moneyflow_dc'), ('baseline', HISTORY)]:
        source = read(OOS/(key+'.json.gz'))
        case = source['cases'][0]
        frames = list(prices(home))
        plans = case['rows'][:2]
        require([(p['period'], p['sell']) for p in plans] == [(6, 'open'), (10, 'close')], '双方案定义变化')
        books = [ledger(p, frames, source['capital'], source['rules'], source['fee']) for p in plans]
        verify_source(frames, books, (HISTORY if key == 'baseline' else OOS)/'source', complete=key != 'baseline')
        for plan, days in zip(plans, books, strict=True):
            summary = plan['report']['summary']
            total = summarize(days)
            for name, field in [('n', '平仓笔数'), ('wins', '盈利笔数'), ('win_rate', '盈利胜率'),
                                ('max_dd', '最大回撤'), ('account_return', '账户收益率')]:
                check(total[field], summary[name], name, 1e-10)
            label = {'情景':case['label'], '方案':plan['name']}
            yield {**label, '区间':'全期', **total}
            for year, group in groupby(days, lambda d:d['day'][:4]):
                yield {**label, '区间':year, **summarize(list(group))}


def main():
    rows = list(audit())
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow({k:round(v, 2 if k.endswith('元') else 10) if isinstance(v, float) else v
                             for k, v in row.items()})
    print(f'{len(rows)} 组账单核验通过，已写入 {OUTPUT}')


if __name__ == '__main__':
    main()
