"""固定连续账户的入场、股数和成本，逐笔比较提前退出与原到期卖出。

差值均为实际早退减原到期。忽略提前回款的再投资及继续持有对后续开仓的影响，
故这是已成交早退的配对归因，不是另一条可执行的组合净值曲线。
"""
from __future__ import annotations

from collections import defaultdict
import csv
import math

from analysis.portfolio_execution import transaction_fees
from scripts.backfill_reversal import load
from scripts.reversal_walkforward_data import OUTPUT, SOURCES, read
from scripts.validate_reversal import RULES


_COST = .2
_SELL = {6: 'open', 10: 'close'}


def _positive(x):
    return x is not None and math.isfinite(x) and x > 0


def _sale(frames, trade, buy, due, kind):
    """按收盘逐日复权；到期起在指定时点首次可成交即卖出，不跨数据来源续算。"""
    value = trade['qty'] * trade['entry']
    for i in range(buy+1, len(frames)):
        q = frames[i]['quotes'].get(trade['code'])
        if not q or not _positive(q.reference) or not _positive(q.volume):
            continue
        units = value/q.reference
        if i >= due:
            price = getattr(q, kind)
            if _positive(price) and (not q.lower or price > q.lower+1e-6):
                gross = units * price
                fee = transaction_fees(gross, 'sell', RULES, _COST)
                pnl = round(gross-fee-trade['basis'], 8)
                return dict(day=frames[i]['day'], price=price, delayed=i-due, fee=fee,
                            pnl=pnl, net=round(pnl/trade['basis'], 12))
        if _positive(q.close):
            value = units*q.close
    return None


def _check_trade(frames, index, trade, period):
    buy = index[trade['buy']]
    q = frames[buy]['quotes'].get(trade['code'])
    if (not q or not _positive(q.close) or not _positive(q.volume) or q.close != trade['entry']
            or (q.upper and q.close >= q.upper-1e-6) or trade['qty'] <= 0 or trade['qty'] % 100):
        raise ValueError('原买入股数或收盘价与行情不符')
    gross = trade['qty'] * trade['entry']
    fee = transaction_fees(gross, 'buy', RULES, _COST)
    if abs(gross+fee-trade['basis']) > 1e-6:
        raise ValueError('原买入成本与费率不一致')
    due = buy+period
    if trade['exit_reason'] != '到期':
        trigger = index.get(trade.get('trigger_day'), -1)
        if not buy < trigger < due-1:
            raise ValueError('提前退出的触发日不在可用持仓区间')
        due = trigger+1
    actual = _sale(frames, trade, buy, due, _SELL[period])
    if (actual is None or actual['day'] != trade['sell'] or actual['price'] != trade['exit']
            or actual['delayed'] != trade['delayed'] or actual['net'] != trade['net']
            or abs(actual['pnl']-trade['pnl']) > 1e-6 or abs(fee+actual['fee']-trade['fees']) > 1e-6):
        raise ValueError(f"{trade['code']} {trade['buy']} 实际成交、复权损益或费用无法重现")
    return buy


def _mean_delta(pairs):
    return math.fsum(a['net']-b['net'] for a, b in pairs)/len(pairs) if pairs else None


def _summary(reason, pairs):
    completed = [(a, b) for a, b in pairs if b is not None]
    losing = [(a, b) for a, b in completed if a['net'] < 0]
    winning = [(a, b) for a, b in completed if a['net'] > 0]
    n = len(completed)
    better = sum(a['net'] > b['net'] for a, b in completed)
    recovered = sum(b['net'] > 0 for _, b in losing)
    return dict(reason=reason, total=len(pairs), n=n, pending=len(pairs)-n,
                delayed=sum(b['delayed'] > 0 for _, b in completed),
                early_mean=math.fsum(a['net'] for a, _ in completed)/n if n else None,
                expiry_mean=math.fsum(b['net'] for _, b in completed)/n if n else None,
                delta=_mean_delta(completed),
                improved=better, improvement_rate=better/n if n else None,
                flat=sum(a['net'] == b['net'] for a, b in completed),
                early_win_rate=sum(a['net'] > 0 for a, _ in completed)/n if n else None,
                expiry_win_rate=sum(b['net'] > 0 for _, b in completed)/n if n else None,
                losses=len(losing), recovered=recovered,
                recovery_rate=recovered/len(losing) if losing else None,
                loss_delta=_mean_delta(losing), wins=len(winning), win_delta=_mean_delta(winning),
                saved=sum(b['net'] < 0 for _, b in winning),
                pnl_delta=math.fsum(a['pnl']-b['pnl'] for a, b in completed) if n else None)


def audit_exits(report, frames, period):
    """仅统计连续账户已成交早退。尾部未到期或仍无法卖出的配对不计入均值和比例。"""
    if type(period) is not int or period not in _SELL or report['branches'][0]['period'] != period:
        raise ValueError('方案和持有期不匹配')
    days = [r['day'] for r in report['curve']]
    if not days or days != sorted(set(days)):
        raise ValueError('账户日历须严格递增')
    data = [f for f in frames if days[0] <= f['day'] <= days[-1]]
    if days != [f['day'] for f in data]:
        raise ValueError('账户日历与行情不一致')
    index = {day: i for i, day in enumerate(days)}
    groups = defaultdict(list)
    for trade in report['trades']:
        buy = _check_trade(data, index, trade, period)
        reason = trade['exit_reason']
        if reason != '到期':
            expiry = _sale(data, trade, buy, buy+period, _SELL[period])
            groups[reason].append((trade, expiry))
    rows = [_summary(reason, pairs) for reason, pairs in sorted(groups.items())]
    rows.append(_summary('全部早退', [pair for group in groups.values() for pair in group]))
    return rows


_COLUMNS = (
    ('source', '来源'), ('name', '方案'), ('reason', '退出原因'), ('total', '已成交早退笔数'),
    ('n', '可配对笔数'), ('pending', '原到期未完结笔数'), ('delayed', '原到期受阻顺延笔数'),
    ('early_mean', '早退平均净收益率(%)'), ('expiry_mean', '原到期平均净收益率(%)'),
    ('delta', '早退减原到期均值差(百分点)'), ('improved', '早退改善笔数'),
    ('improvement_rate', '早退改善比例(%)'), ('flat', '早退持平笔数'),
    ('early_win_rate', '早退胜率(%)'), ('expiry_win_rate', '原到期胜率(%)'),
    ('losses', '早退亏损笔数'), ('recovered', '其中原到期转盈笔数'), ('recovery_rate', '其中原到期转盈比例(%)'),
    ('loss_delta', '早退亏损组早退减原到期均值差(百分点)'),
    ('wins', '早退盈利笔数'), ('saved', '早退盈利但原到期亏损笔数'),
    ('win_delta', '早退盈利组早退减原到期均值差(百分点)'),
    ('pnl_delta', '早退减原到期净损益合计(元)'),
)


def _cell(value, label):
    if value is None:
        return ''
    if label.endswith(('(%)', '(百分点)')):
        return round(value*100, 6)
    return round(value, 2) if label.endswith('(元)') else value


def export(studies=None):
    """只读取已冻结的研究数据和连续账户，不重新训练或接入数据库。"""
    if studies is None:
        studies = load(OUTPUT/'studies.json.gz')
    sources = {label: source for source, (label, _) in SOURCES.items()}
    rows = []
    for study in studies:
        frames, _ = read(sources[study['label']])
        for plan in study['plans']:
            for item in audit_exits(plan['after'], frames, plan['period']):
                rows.append(dict(source=study['label'], name=plan['name'], **item))
    with (OUTPUT/'提前退出对照.csv').open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerow([label for _, label in _COLUMNS])
        for row in rows:
            writer.writerow([_cell(row[key], label) for key, label in _COLUMNS])
    return rows


if __name__ == '__main__':
    export()
