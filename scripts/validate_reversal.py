"""冻结强势反转 5 日配置，仅在每对账户间修改最大持仓数。全程离线。"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import gzip
import json
from pathlib import Path

from analysis import portfolio_execution, portfolio_policy
from analysis.screener_portfolio import Quote
from scripts.backfill_reversal import DEFAULT, load, store
from scripts.reversal_chart import render
from scripts.reversal_validation import validate_pair


CAPITAL = 100000
LEG = dict(name='强势反转', style='reversal', period=5, weight=100,
           conditions={'market': {'exclude_st': True}, 'sector': 'peers',
                       'preset': {'labels': ['yang_through', 'vol_shrink'], 'mode': 'all', 'shrink_ratio': .5}})
RULES = dict(price_type='close', daily_limit=5, stock_cap=10, industry_cap=25, theme_cap=30,
             cash_pct=10, correlation=.8, risk_pct=1, stop_loss=0, take_profit=0, trailing=0,
             atr_stop=0, slippage=.05, min_fee=5, stamp_tax=.05, impact=0,
             allocation='fixed', health_gate=False, risk_gate=True)


def snapshots(path, dates):
    result = {}
    with gzip.open(path, 'rt', encoding='utf8') as f:
        for line in f:
            row = json.loads(line)
            day = row['day']
            if day in result:
                raise ValueError('重复的热点日期 ' + day)
            boards = sorted(row['boards'], key=lambda b: b['rank'])
            if row['complete'] and ([b['rank'] for b in boards] != list(range(1, 11))
                                    or len({b['code'] for b in boards}) != 10
                                    or not all(b['stocks'] for b in boards)):
                raise ValueError('热点名单不完整 ' + day)
            themes = {}
            for board in boards:
                if (board['pct'] or 0) > 0:
                    for code in board['stocks']:
                        themes.setdefault(code, board['name'])
            result[day] = dict(source=row['source'], complete=row['complete'], themes=themes)
    if sorted(result) != dates:
        raise ValueError('日线和热点日期不匹配')
    return result


def read_tape(root, dates, *, paused=()):
    manifest = load(root/'manifest.json.gz')
    if manifest['quote_fields'] != list(Quote.__slots__) or manifest['leg'] != LEG:
        raise ValueError('行情字段或信号条件发生变化，请重新确认策略定义')
    tape = []
    for item in manifest['days']:
        key = item['day'].replace('-', '')
        row = load(root/'frames'/(key+'.json.gz'))
        expected_pause = item['day'] in paused
        if (item != row['coverage'] or item['day'] != row['day'] or bool(item['used']) == expected_pause
                or (expected_pause and (any(row['signals']) or any(row['available'])))):
            raise ValueError('信号文件与行业统计不一致 ' + key)
        tape.append(row)
    if [row['day'] for row in tape] != dates:
        raise ValueError('两种价格核对方案未使用同一交易日历')
    return tape


def frames(tape, hot, *, industry='mixed', archive_only=False):
    result = []
    for row in tape:
        day = row['day']
        use_sw = industry == 'sw' or row['coverage']['industry'] == 'SW2'
        available = bool(row['coverage'].get('used', True)) and not (archive_only and use_sw)
        snapshot = hot[day]
        themes = {} if archive_only and snapshot['source'] != 'archive' else snapshot['themes']
        quotes = {}
        for code, raw in row['quotes'].items():
            q = Quote(*raw)
            if use_sw:
                q.industry = row['sw'].get(code, '')
            q.theme = themes.get(code, '')
            quotes[code] = q
        signals = row['signals'][int(use_sw)] if available else {}
        if any(code not in quotes for code in signals):
            raise ValueError('命中信号缺少报价 ' + day)
        result.append(dict(day=day, quotes=quotes, index=row['index'], regime=row['regime'],
                           signals=[signals], available=[available]))
    return result


def experiment(label, data, fee=.2, **override):
    accounts = {}
    policy = portfolio_policy.normalize({**RULES, **override})
    for limit, key in [(10, 'ten'), (5, 'five')]:
        accounts[key] = portfolio_execution.run(data, [LEG], dict(policy, max_positions=limit), CAPITAL, fee)
    checked = validate_pair(accounts['ten'], accounts['five'], CAPITAL)
    print(label, checked['days'], [(s['n'], s['win_rate'], s['account_return'], s['max_dd'])
                                  for s in (checked['ten'], checked['five'])], flush=True)
    return dict(label=label, fee=fee, rules=policy, validated=checked, accounts=accounts)


def study(root):
    manifest = load(root/'manifest.json.gz')
    dates = [x['day'] for x in manifest['days']]
    if len(dates) != 485 or dates[0] != '2025-01-02' or dates[-1] != '2026-12-31':
        raise ValueError('需要 2025 至 2026 两个完整交易年度')
    hot = snapshots(root/'hot.jsonl.gz', dates)
    original = snapshots(root/'hot_cache/original.jsonl.gz', dates)
    tape = read_tape(root, dates)
    basic = frames(tape, hot)
    def span(dataset, start, end):
        return [f for f in dataset if start <= f['day'] <= end]
    archive = frames(tape, hot, archive_only=True)
    # 只暂停新信号。缺数据日也必须正常估值，并处理前一天订单和既有仓位的到期退出。
    liquid = [f if r['coverage']['valid'] >= 4000 else dict(f, signals=[{}], available=[False])
              for f, r in zip(basic, tape, strict=True)]
    prior = ('2025-12-31', '2026-12-30')
    results = [
        experiment('两年主对照', basic),
        experiment('原选参前的历史段', span(basic, dates[0], '2026-07-10')),
        experiment('仅原归档·上次区间', span(archive, *prior)),
        experiment('补数后·上次区间', span(basic, *prior)),
        experiment('仅原归档·上次留出段', span(archive, '2026-11-19', '2026-12-30')),
        experiment('统一申万二级', frames(tape, hot, industry='sw')),
        experiment('不替补缺成员板块', frames(tape, original)),
        experiment('往返费率 0.50%', basic, fee=.5),
        experiment('次日开盘模式', basic, price_type='open'),
        experiment('两组均保留 50% 现金', basic, cash_pct=50),
        experiment('低覆盖日暂停新信号', liquid),
    ]
    del basic, archive, tape, liquid
    aligned = read_tape(root/'aligned', dates)
    results.append(experiment('涨跌额复核', frames(aligned, hot)))
    results.append(experiment('涨跌额复核＋统一申万', frames(aligned, hot, industry='sw')))
    audit = []
    for row, extra in zip(manifest['days'], aligned, strict=True):
        d = row['day']
        audit.append(dict(row, hot=hot[d]['source'], complete=hot[d]['complete'],
                          original_complete=original[d]['complete'], hot_stocks=len(hot[d]['themes']),
                          aligned_valid=extra['coverage']['valid'], reconciled=extra['coverage']['reconciled']))
    return results, audit


def _pct(v, sign=False):
    if v is None:
        return '—'
    return f'{v:+.2%}' if sign else f'{v:.2%}'


def _stats(item):
    return ' / '.join([_pct(item['win_rate']), _pct(item['account_return'], True), _pct(item['max_dd'])])


def _csv(path, cols, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(cols.split())
        writer.writerows(rows)


def export(root, results, audit):
    main = results[0]['validated']
    metrics, daily, trades = [], [], []
    for case in results:
        p = case['validated']
        for limit, k in ((10, 'ten'), (5, 'five')):
            account, summary = case['accounts'][k], p[k]
            metrics.append([case['label'], p['start'], p['end'], p['days'], limit, summary['n'],
                            summary['wins'], summary['win_rate'], summary['account_return'], summary['max_dd'],
                            summary['capital_utilization'], summary['fees'], summary['end_value']])
            if case is results[0]:
                daily.extend([limit, r['day'], r['nav'], r['dd'], r['cash'], r['positions'],
                              r['exposure'], r['benchmark'], r['matched']] for r in account['curve'])
                trades.extend([limit, r['code'], r['name'], r['signal'], r['buy'], r['sell'], r['qty'],
                               r['entry'], r['exit'], r['net'], r['pnl'], r['fees'], r['industry'], r['theme'],
                               r['delayed']] for r in reversed(account['trades']))
    _csv(root/'情景对照.csv','情景 起始 截止 天数 持仓上限 平仓 盈利 胜率 收益率 最大回撤 平均仓位 费用 期末权益', metrics)
    _csv(root/'每日净值.csv', '持仓上限 日期 净值 回撤 现金 持仓数 仓位 沪深300 同仓位沪深300', daily)
    _csv(root/'逐笔平仓.csv', '持仓上限 代码 名称 信号日 买入日 卖出日 股数 买入价 卖出价 净收益率 盈亏 费用 行业 题材 卖出延期日数', trades)
    _csv(root/'每日数据覆盖.csv', '日期 日线数 资金数 连续及同价有效数 原同行数 申万同行数 采用同行数 行业来源 命中数 全申万命中数 热点来源 最终完整 原始配额完整 上涨板块去重股票数 涨跌额口径有效数 额外核对数',
         ([a[k] for k in 'day market funds valid original sw used industry signals uniform hot complete original_complete hot_stocks aligned_valid reconciled'.split()] for a in audit))
    store(root/'results.json.gz', dict(capital=CAPITAL, leg=LEG, results=results, coverage=audit))
    report(root, main, results, audit)
    render(root, results, audit)


def report(root, main, results, audit):
    a, b, diff = main['ten'], main['five'], main['delta']
    def pp(value):
        return f'{value*100:+.2f}' if value is not None else '—'
    lines = [
        '# 强势反转 5 日持仓上限复核', '',
        f"{main['start']} 至 {main['end']}，{main['days']} 个交易日。两组均由 10 万元空仓起步，使用同一份逐日信号。持仓上限从 10 只改为 5 只，其余参数不变。没有根据本次结果重新选参。", '',
        '## 两年连续账户', '',
        '| 持仓上限 | 平仓 / 盈利笔数 | 盈利胜率 | 累计收益率 | 最大回撤 | 平均仓位 | 总费用（元） | 期末权益（元） |',
        '|---|---:|---:|---:|---:|---:|---:|---:|']
    for n, s in [(10, a), (5, b)]:
        lines.append(f"| {n} 只 | {s['n']} / {s['wins']} | {_pct(s['win_rate'])} | {_pct(s['account_return'], True)} "
                     f"| {_pct(s['max_dd'])} | {_pct(s['capital_utilization'])} | {s['fees']:,.2f} | {s['end_value']:,.2f} |")
    lines += ['', f"5 只减 10 只，胜率差 {pp(diff['win_rate'])} 个百分点，收益率差 {pp(diff['account_return'])} 个百分点，最大回撤差 {pp(diff['max_dd'])} 个百分点。回撤差为正表示跌幅缩小。", '',
              '## 分年度和交叉检验', '',
              '每格按平仓笔数、胜率、收益率、最大回撤排列。年度数据沿用上一年期末现金和持仓，以年初权益重算期内高点和回撤，按卖出日归属平仓。其他行均单独从空仓起步。', '',
              '| 期间或规则 | 交易日 | 10 只 | 5 只 | 收益差（百分点） |',
              '|---|---:|---|---|---:|']
    for name, row in ([(y['year']+' 年', y) for y in main['annual']]
                      + [(r['label'], r['validated']) for r in results[1:]]):
        values = [f"{row[k]['n']} 笔 · {_stats(row[k])}" for k in ('ten', 'five')]
        lines.append(f"| {name} | {row['days']} | {' | '.join(values)} | {pp(row['delta']['account_return'])} |")
    bs = main['bootstrap']
    ci = [f'{x*10000:+.2f}' for x in bs['ci95']]
    lines += ['', '上次训练从 2026-07-13 开始，原选参前历史段截至 2026-07-10。上次全区间为 2025-12-31 至 2026-12-30，留出段为 2026-11-19 至 2026-12-30。此前已看过留出结果。更早的数据可用于历史复核，无法替代未来独立检验。', '',
              f"按日配对比较，5 只相对 10 只的日均收益差为 {bs['mean_daily_delta']*10000:+.2f} 基点。保留空仓日和零差值日，按 {bs['block_days']} 日连续区块循环重采样 {bs['draws']:,} 次，日均差的探索性 95% 区间为 [{ci[0]}, {ci[1]}] 基点。该区间仅用于日均差。", '',
              '## 数据来源和限制', '']
    native = sum(r['industry']=='archive' for r in audit)
    strict = sum(r['original_complete'] for r in audit)
    complete = sum(r['complete'] for r in audit)
    low = sum(r['valid'] < 4000 for r in audit)
    lines += [
        f"- 热点有 {sum(r['hot']=='archive' for r in audit)} 日采用原收盘归档。其余使用当日板块涨幅和历史成分重建。原配额下 {strict} 日十个板块都有成员，用当日后续概念补位后 {complete} 日完整。热点只参与题材限额，未用作本策略的入选条件。",
        f"- 行业排名有 {native} 日使用当时本机可见的标签，另 {len(audit)-native} 日按申万二级纳入日及剔除日重建。每只股票按当日同行剔除本股计算涨幅均值和资金净额，至少有十名同行。行业涨幅排名前 20%、上涨且同行资金净流入才继续检验阳线穿均线和缩量。",
        f"- 主结果要求当日资金表与日线收盘价相符且至少有 21 根连续日线。{low} 日有效股票少于 4,000 只。低覆盖日暂停组在这些日期停发新信号，继续为持仓估值和处理已发订单。涨跌额复核作为单独对照，仅在同股同日、正式涨跌额非零且可重算资金表涨跌幅到 0.005 个百分点内时纳入附加记录，成交仍使用正式日线。",
        '- 分日历史数据无法恢复当时发布的准确时刻、后续修订及全部历史简称。没有拿当前行业或题材名单回填过去。原始归档与补算名单分开存放，未改动桌面数据库。',
        '- 资金净流入降序、股票代码升序。每日至多新开 5 只，单股 10%、行业 25%、题材 30%，保留现金 10%，相关性上限 0.8，单笔计划风险 1%。开启市场风控，关闭健康度调整及提前退出。',
        '- 次日收盘买入，买入后第 5 个交易日收盘卖出。开盘对照沿用项目开盘规则，买入后经过 5 个交易日再于下一开盘卖出。涨停不买、跌停或停牌顺延卖出，100 股一手。往返费率 0.20% 含卖出税 0.05%，单边最低佣金 5 元，另加单边滑点 0.05%。未模拟逐笔排队。',
        '- 胜率只计扣费后已平仓交易，期末浮盈亏计入账户收益。最大回撤按含现金的日终净值计算。所有账户均核对了资金、逐笔交易、持仓上限和年度复利。历史模拟不能保证未来盈利。', '',
        '## 文件', '',
        '[交互图表](强势反转5日对比.html) · [情景对照](情景对照.csv) · [每日净值](每日净值.csv) · [逐笔平仓](逐笔平仓.csv) · [每日数据覆盖](每日数据覆盖.csv) · [完整结果](results.json.gz)',
        '', 'CSV 中收益率、回撤和仓位使用小数。金额单位为元。']
    lines += ['', '### 热点明细', '', 'archive 表示原始归档，dc_index 表示额外使用概念涨幅榜，concept_fill 表示用同日下一名可用概念替补缺少成员的板块。', '']
    for source, num in sorted(Counter(x['hot'] for x in audit).items()):
        lines.append(f"- 热点来源 `{source}` 共 {num} 日。")
    (root/'强势反转5日复核.md').write_text('\n'.join(lines)+'\n', encoding='utf8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=DEFAULT)
    args = parser.parse_args()
    export(args.root, *study(args.root))


if __name__ == '__main__':
    main()
