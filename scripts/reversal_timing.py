"""用冻结的两年强势反转信号对照开盘、收盘买卖。仅读取研究缓存。"""
from __future__ import annotations

import argparse
import math
from pathlib import Path

from analysis.portfolio_execution import Expiry, run
from scripts.backfill_reversal import DEFAULT, load, store
from scripts.reversal_validation import validate_timing
from scripts.validate_reversal import CAPITAL, LEG, RULES, _csv, _pct, frames, read_tape, snapshots

NAMES = {'open': '开盘', 'close': '收盘'}


def evaluate(data, label, offset=5, fee=.2):
    """四份空仓账户使用同一行情、信号、到期交易日和冻结规则。"""
    if type(offset) is not int or offset not in (5, 6):
        raise ValueError('本次对照仅支持买入后第 5 或第 6 个交易日')
    rows = []
    for buy in NAMES:
        policy = dict(RULES, max_positions=5, price_type=buy)
        for sell in NAMES:
            report = run(data, [LEG], policy, CAPITAL, fee, expiry=Expiry(sell, offset-LEG['period']))
            checked = validate_timing(report, data, CAPITAL, buy, sell, offset)
            name = f'{NAMES[buy]}买·{NAMES[sell]}卖'
            rows.append(dict(name=name, buy=buy, sell=sell, report=report, checked=checked))
    print(label, [(r['name'], _pct(r['report']['summary']['account_return'])) for r in rows], flush=True)
    return dict(label=label, offset=offset, fee=fee, rows=rows)


def matched(rows):
    """仅作归因。四组都完成且开平日期相同的交易是事后交集，不能作为可交易策略。"""
    index = [{(t['signal'], t['code'], t['buy'], t['sell']): t for t in r['report']['trades']} for r in rows]
    keys = set.intersection(*(set(by_id) for by_id in index))
    records = []
    for r, by_id in zip(rows, index, strict=True):
        returns = [by_id[key]['net'] for key in keys]
        records.append(dict(name=r['name'], n=len(keys),
                            win_rate=sum(x > 0 for x in returns)/len(keys) if keys else None,
                            mean=math.fsum(returns)/len(keys) if keys else None))
    return records


def verify_prior(source, cases):
    """复核旧回放中两种买卖同价模式的平仓记录、日终净值和汇总。"""
    previous = {c['label']: c['accounts']['five'] for c in load(source/'results.json.gz')['results']}
    for kind, label, days in [('close', '两年主对照', 5), ('open', '次日开盘模式', 6)]:
        replay = next(r['report'] for c in cases[:2] if c['offset'] == days
                      for r in c['rows'] if r['buy'] == r['sell'] == kind)
        for field in ('trades', 'curve', 'summary'):
            if previous[label][field] != replay[field]:
                raise ValueError(f'{label} 的 {field} 未复现上次结果')


def study(source):
    coverage = load(source/'manifest.json.gz')['days']
    dates = [day['day'] for day in coverage]
    if len(dates) != 485 or dates[0] != '2025-01-02' or dates[-1] != '2026-12-31':
        raise ValueError('交易日不符合已冻结的两年回测区间')
    hot = snapshots(source/'hot.jsonl.gz', dates)
    unfilled = snapshots(source/'hot_cache/original.jsonl.gz', dates)
    tape = read_tape(source, dates)
    basic = frames(tape, hot)
    cases = [evaluate(basic, '主对照 · 买入后第 5 个交易日'),
             evaluate(basic, '延长一天 · 买入后第 6 个交易日', 6)]
    verify_prior(source, cases)
    for n in (5, 6):
        cases.append(evaluate(basic, f'往返费率 0.50% · D+{n}', n, .5))
    del basic
    for data, label in [(frames(tape, hot, industry='sw'), '全程申万二级'),
                        (frames(tape, unfilled), '不替补缺成员板块')]:
        cases.extend(evaluate(data, f'{label} · D+{n}', n) for n in (5, 6))
    del tape, data
    aligned = read_tape(source/'aligned', dates)
    for mode, label in [('mixed', '涨跌额复核'), ('sw', '涨跌额复核及统一申万')]:
        data = frames(aligned, hot, industry=mode)
        cases.extend(evaluate(data, f'{label} · D+{n}', n) for n in (5, 6))
    return cases


def _summary(cases):
    lines = ['# 强势反转 5 日 · 最多持仓 5 只', '',
             '2025-01-02 至 2026-12-31 共 485 个交易日，每组以 10 万元空仓起步。信号收盘确认，下一交易日为买入日 D。到期日按交易日计数，买入日为第 0 日。', '',
             '四组独立建仓，候选顺序相同。买卖价格、能否成交及回款日期都会影响后续可用资金和名额，实际持仓可能不同。', '']
    for case in cases[:2]:
        lines += ['## '+case['label'], '',
                  '| 交易时点 | 盈利笔数 / 平仓数 | 盈利胜率 | 累计收益率 | 最大回撤 | 平均仓位 | 总费用（元） | 期末权益（元） |',
                  '|---|---:|---:|---:|---:|---:|---:|---:|']
        for row in case['rows']:
            s = row['report']['summary']
            lines.append(f"| {row['name']} | {s['wins']} / {s['n']} | {_pct(s['win_rate'])} | "
                         f"{_pct(s['account_return'], True)} | {_pct(s['max_dd'])} | {_pct(s['capital_utilization'])} | "
                         f"{s['fees']:,.2f} | {s['end_value']:,.2f} |")
        lines += ['']
    lines += ['上次开盘模式在 D+6 开盘卖出，收盘模式在 D+5 收盘卖出。本次分别与这两组上次结果核对，逐笔交易、净值曲线和汇总均一致。两个到期日的差异还涉及持仓时长和换仓机会。', '',
              '## 逐年复核', '',
              '每格为胜率、当年收益率和年内最大回撤。跨年保留持仓，以上年期末权益为下一年起点，平仓按卖出日归属。', '',
              '| 到期日 | 时点 | 2025 年 | 2026 年 |', '|---|---|---|---|']
    for case in cases[:2]:
        for row in case['rows']:
            parts = [' / '.join([_pct(s['win_rate']), _pct(s['account_return'], True), _pct(s['max_dd'])])
                     for s in row['checked']['annual']]
            lines.append(f"| D+{case['offset']} | {row['name']} | {' | '.join(parts)} |")
    lines += ['', '## 同笔交易对照', '',
              '只取四组都成交且股票、信号日、买入日和卖出日相同的平仓记录，按笔等权。该事后交集用于分析成交价格差异，无法作为事前筛选条件。', '',
              '| 到期日 | 时点 | 共同平仓笔数 | 盈利胜率 | 平均每笔净收益率 |', '|---|---|---:|---:|---:|']
    for case in cases[:2]:
        for r in matched(case['rows']):
            lines.append(f"| D+{case['offset']} | {r['name']} | {r['n']} | {_pct(r['win_rate'])} | {_pct(r['mean'], True)} |")
    lines += ['', '## 交易成本与数据口径', '',
              '下表为各组累计收益率。完整胜率、回撤和期末金额见情景明细。所有参数在回放前固定。', '',
              '| 情景 | 开买开卖 | 开买收卖 | 收买开卖 | 收买收卖 |', '|---|---:|---:|---:|---:|']
    for case in cases[2:]:
        values = [_pct(r['report']['summary']['account_return'], True) for r in case['rows']]
        lines.append(f"| {case['label']} | {' | '.join(values)} |")
    lines += ['', '## 计算说明', '',
              '- 默认按主力资金净流入降序排单，每日最多新开 5 只，最多持有 5 只。单股 10%、行业 25%、题材 30%，保留现金 10%。沿用市场风控和风险预算，关闭提前退出。',
              '- 往返费率 0.20% 含卖出印花税 0.05%，单边最低佣金 5 元，另收单边滑点 0.05%。按 100 股整手模拟，涨停跳过买入，跌停、缺价或停牌顺延至下个可成交日的同一时点。未模拟排队或部分成交。买入预算在信号日收盘冻结，当日卖出资金不用于当日新单。',
              '- 胜率按扣费后盈利平仓数除以平仓数。账户收益含现金、已实现盈亏及期末持仓市值。回撤按每日收盘净值相对历史高点计算，无法反映盘中最大跌幅。',
              '- 367 日行业标签由历史申万二级成分重建，207 日热点缺少原板块成分，以当日后续概念补位。99 日严格匹配后有效股票数低于 4,000。另列不补位、统一申万、涨跌额核对等对照。',
              '- 本次复用此前已检验的同一批历史数据，属于历史比较，无法据此保证未来表现。', '',
              '[交互图表](四组时点对比.html) · [情景明细](情景明细.csv) · [每日净值](每日净值.csv) · [逐笔平仓](逐笔平仓.csv) · [完整记录](results.json.gz)']
    return '\n'.join(lines)+'\n'


def export(root, cases):
    from scripts.reversal_timing_chart import render
    root.mkdir(parents=True, exist_ok=True)
    metrics, daily, sales = [], [], []
    for i, case in enumerate(cases):
        for row in case['rows']:
            report = row['report']
            key = [case['label'], row['name']]
            for span, s in [('两年', row['checked']['total']),
                            *((a['year'], a) for a in row['checked']['annual'])]:
                metrics.append([*key, span, s['n'], s['wins'], s['win_rate'], s['account_return'],
                                s['max_dd'], s['capital_utilization'], s['end_value']])
            if i >= 2:
                continue
            days = [p['day'] for p in report['curve']]
            daily.extend([*key, p['day'], p['nav'], p['dd'], p['cash'], p['positions'], p['exposure']]
                         for p in report['curve'])
            for t in reversed(report['trades']):
                due = days[days.index(t['buy'])+case['offset']]
                sales.append([*key, t['code'], t['name'], t['signal'], t['buy'], due, t['sell'], t['delayed'],
                              t['entry'], t['exit'], t['qty'], t['fees'], t['pnl'], t['net']])
    _csv(root/'情景明细.csv', '情景 组合 区间 平仓数 盈利数 盈利胜率 账户收益率 最大回撤 平均仓位 期末权益', metrics)
    _csv(root/'每日净值.csv', '情景 组合 日期 净值 回撤 现金 持仓数 仓位', daily)
    _csv(root/'逐笔平仓.csv', '情景 组合 代码 名称 信号日 买入日 到期日 卖出日 延期交易日 买价 卖价 数量 费用 盈亏 净收益率', sales)
    store(root/'results.json.gz', dict(capital=CAPITAL, leg=LEG, rules=dict(RULES, max_positions=5), cases=cases))
    (root/'时点复核.md').write_text(_summary(cases), encoding='utf8')
    render(root, cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=DEFAULT)
    parser.add_argument('--out', type=Path, default=DEFAULT/'timing')
    args = parser.parse_args()
    if args.out.resolve() == args.source.resolve():
        parser.error('请单独指定时点对照的输出目录，保留上次主结果')
    export(args.out, study(args.source))


if __name__ == '__main__':
    main()
