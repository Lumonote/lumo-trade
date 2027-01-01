"""用冻结的两年信号重放强势反转 2–10 日与四种成交时点。仅访问本地研究缓存。"""
from __future__ import annotations

import argparse
from pathlib import Path

from analysis.portfolio_execution import Expiry, run
from scripts.backfill_reversal import DEFAULT, load, store
from scripts.reversal_timing import NAMES
from scripts.reversal_validation import validate_horizon
from scripts.validate_reversal import CAPITAL, LEG, RULES, frames, read_tape, snapshots


def evaluate(data, label, *, fee=.2, risk_period=5, details=None):
    """各账户独立建仓。冻结相同的风险预算天数，实际到期日为买入后第 N 个交易日。"""
    dates = [frame['day'] for frame in data]
    rows = []
    for n in range(2, 11):
        for buy in NAMES:
            policy = dict(RULES, max_positions=5, price_type=buy)
            for sell in NAMES:
                report = run(data, [dict(LEG, period=n)], policy, CAPITAL, fee,
                             expiry=Expiry(sell), risk_period=risk_period)
                checked = validate_horizon(report, data, CAPITAL, buy, sell, n)
                key = dict(period=n, buy=buy, sell=sell, name=f'{NAMES[buy]}买·{NAMES[sell]}卖')
                summary = report['summary']
                rows.append({**key, **{k: summary[k] for k in (
                    'n', 'wins', 'win_rate', 'account_return', 'max_dd', 'fees', 'pending',
                    'capital_utilization', 'end_value', 'max_positions')},
                    'dates': dates, 'nav': [p['nav'] for p in report['curve']],
                    'annual': checked['annual'], 'quarterly': checked['quarterly']})
                if details is not None:
                    details.append(dict(**key, report=report, checked=checked))
    top = max(rows, key=lambda r: r['account_return'])
    print(label, top['period'], top['name'], f"{top['account_return']:+.2%}", flush=True)
    return dict(label=label, fee=fee, risk_period=risk_period, rows=rows)


def verify_prior(source, details):
    previous = load(source/'timing/results.json.gz')['cases'][:2]
    by_key = {(r['period'], r['buy'], r['sell']): r['report'] for r in details}
    count = 0
    for case in previous:
        for r in case['rows']:
            key = case['offset'], r['buy'], r['sell']
            for field in ('curve', 'trades', 'summary'):
                if by_key[key][field] != r['report'][field]:
                    raise ValueError(f'未复现前次回测 {key} {field}')
            count += 1
    if count != 8:
        raise ValueError('前次对照记录不全')


def rolling_years(basic, cases, root):
    """每月首个交易日空仓起步，满 12 个月估值。两端直接复用独立年度账户。"""
    months = sorted({f['day'][:7] for f in basic})
    if len(months) != 24:
        raise ValueError('滚动年度需要完整两年数据')
    windows = [cases[1]]
    for i in range(1, 12):
        data = [f for f in basic if months[i] <= f['day'][:7] < months[i+12]]
        windows.append(evaluate(data, months[i]+' 至 '+months[i+11]))
    windows.append(cases[2])
    store(root/'windows.json.gz', windows)


def study(source, root):
    days = load(source/'manifest.json.gz')['days']
    dates = [x['day'] for x in days]
    if (len(dates), dates[0], dates[-1]) != (485, '2025-01-02', '2026-12-31'):
        raise ValueError('需使用 2025–2026 冻结交易日历')
    hot = snapshots(source/'hot.jsonl.gz', dates)
    tape = read_tape(source, dates)
    basic = frames(tape, hot)
    details = []
    cases = [evaluate(basic, '两年主对照', details=details)]
    verify_prior(source, details)
    store(root/'main.json.gz', dict(capital=CAPITAL, leg=LEG, rules=dict(RULES, max_positions=5),
                                    risk_period=5, fee=.2, details=details))
    del details
    for year in ('2025', '2026'):
        cases.append(evaluate([f for f in basic if f['day'].startswith(year)], year+' 年空仓起步'))
    cases.append(evaluate(basic, '往返费率 0.50%', fee=.5))
    cases.append(evaluate(basic, '风险预算随持有期变化', risk_period=None))
    rolling_years(basic, cases, root)
    liquid = [f if d['valid'] >= 4000 else dict(f, signals=[{}], available=[False])
              for f, d in zip(basic, days, strict=True)]
    cases.append(evaluate(liquid, '低覆盖日暂停新信号'))
    del basic, liquid
    cases.append(evaluate(frames(tape, hot, industry='sw'), '统一申万二级'))
    original = snapshots(source/'hot_cache/original.jsonl.gz', dates)
    cases.append(evaluate(frames(tape, original), '不替补缺成员板块'))
    del tape, original
    aligned = read_tape(source/'aligned', dates)
    cases.append(evaluate(frames(aligned, hot), '涨跌额复核'))
    cases.append(evaluate(frames(aligned, hot, industry='sw'), '涨跌额复核及统一申万'))
    store(root/'cases.json.gz', cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=DEFAULT)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--compute-only', action='store_true')
    mode.add_argument('--report-only', action='store_true')
    args = parser.parse_args()
    root = args.source/'horizon'
    if not args.report_only:
        study(args.source, root)
    if not args.compute_only:
        from scripts.reversal_horizon_report import export
        export(root)


if __name__ == '__main__':
    main()
