"""只读复核桌面版投资组合。运行 python -m scripts.compare_portfolio --help。"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import sqlite3

from analysis import portfolio_execution, portfolio_optimizer, portfolio_policy
from analysis.portfolio_signals import extra_plans
from analysis.screener_portfolio import Portfolio
from webui.services import screener_replay


def panels(db, start, end, capital, cost, adaptive):
    plans = {p['id']: p for p in screener_replay.builtins() + extra_plans()}
    if adaptive:
        legs = plans['adaptive']['legs']
    else:
        legs = [dict(plans[key]['legs'][0], weight=w)
                for key, w in zip(('inflow', 'reversal', 'flow'), (33, 34, 33))]
    spec = dict(start=start, end=end, mode='backtest', capital=capital, cost=cost, legs=legs,
                sort='main_net_wan')
    screener_replay.validate(legs)
    frames = []

    def progress(pct, msg):
        if pct != getattr(progress, 'previous', None) and pct % 5 == 0:
            print(pct, msg, flush=True)
            progress.previous = pct

    result = screener_replay.replay(db, spec, progress, lambda: None, frames_out=frames)
    return spec, frames, {k: result[k] for k in ('start', 'end', 'coverage', 'notes', 'branches', 'summary')}


def _audit(report, capital):
    s, curve, trades = (report[k] for k in ('summary', 'curve', 'trades'))
    assert s['n'] == len(trades) and s['wins'] == sum(x['net'] > 0 for x in trades)
    assert s['n'] == 0 or math.isclose(s['win_rate'], s['wins']/s['n'])
    peak = 1.
    for p in curve:
        peak = max(peak, p['nav'])
        assert abs(p['dd'] - (p['nav']/peak-1)) < 1e-9
    assert math.isclose(s['max_dd'], min(p['dd'] for p in curve), abs_tol=1e-9)
    assert abs(s['account_return'] - (curve[-1]['nav']-1)) < 1e-9
    if 'realized_pnl' in s:
        assert all(t['qty'] > 0 and t['qty'] % 100 == 0 and t['signal'] < t['buy'] < t['sell']
                   for t in trades)
        assert min(p['cash'] for p in curve) >= -.01
        assert abs(sum(t['pnl'] for t in trades) - s['realized_pnl']) < .01
        assert abs(s['realized_pnl'] + s['unrealized_pnl'] - capital*s['account_return']) < .01
        assert abs(s['cash'] + sum(h['value'] for h in report['holdings']) - s['end_value']) < .01


def _legacy(frames, legs, capital, cost):
    book = Portfolio(legs, [f['day'] for f in frames], cost/100, capital)
    for f in frames:
        book.advance(f['quotes'], f['signals'], f['index'])
    return book.report()


def compare(spec, frames, source, adaptive=False):
    """既有方案只替换账户模型。新增方案在同一资金引擎上对照等权与动态权重。"""
    capital, cost = spec['capital'], spec['cost']
    original = spec['legs']
    experiments = (
        [('六策略', list(range(6)), None)] if adaptive else
        [('主力进攻 3日', [0], 3), ('主力进攻 5日', [0], 5), ('强势反转 5日', [1], 5),
         ('强势反转 2日', [1], 2), ('综合策略', [2, 1], None), ('主力进攻＋强势反转', [0, 1], None)]
    )
    results = []
    for name, ids, period in experiments:
        legs = [dict(original[i], weight=100//len(ids), period=period or original[i]['period']) for i in ids]
        if adaptive:
            legs = original
        sample = [dict(f, signals=[f['signals'][i] for i in ids],
                       available=[f['available'][i] for i in ids]) for f in frames]
        policy = portfolio_policy.normalize({'allocation': 'dynamic' if adaptive else 'fixed'})
        before = (portfolio_execution.run(sample, legs, dict(policy, allocation='equal'), capital, cost)
                  if adaptive else _legacy(sample, legs, capital, cost))
        after = portfolio_execution.run(sample, legs, policy, capital, cost)
        # 维持整手、费用、每日数量、现金和单股上限不变，隔离额外风控的影响。
        relaxed = dict(policy, industry_cap=100, theme_cap=100, correlation=1, risk_pct=0,
                       risk_gate=False)
        control = portfolio_execution.run(sample, legs, relaxed, capital, cost, details=False)
        _audit(before, capital)
        _audit(after, capital)
        _audit(control, capital)
        if not adaptive and len(ids) == 1 and period == original[ids[0]]['period']:
            base = source['branches'][ids[0]]
            for key in ('n', 'win_rate', 'account_return', 'max_dd'):
                x, y = base[key], before['summary'][key]
                # 单策略净值乘 100 再除以 100，和分账户原值可能相差一个浮点尾数。
                assert x == y or (x is not None and y is not None and
                                  math.isclose(x, y, rel_tol=0., abs_tol=1e-12)), (key, x, y)
        print(name, [(s['n'], s['win_rate'], s['account_return'], s['max_dd'])
                     for s in (before['summary'], after['summary'])], flush=True)
        stress = portfolio_execution.run(sample, legs, policy, capital, max(.5, cost), details=False)
        timing = portfolio_execution.run(sample, legs, dict(policy, price_type='open'), capital, cost, details=False)
        health = portfolio_execution.run(sample, legs, dict(policy, health_gate=True), capital, cost, details=False)
        for alternative in (stress, timing, health):
            _audit(alternative, capital)
        validation = portfolio_optimizer.optimize(sample, legs, policy, capital, cost, 'balanced')
        results.append(dict(name=name, first=frames[0]['day'], last=frames[-1]['day'], days=len(frames),
                            legs=legs, policy=policy, capital=capital, cost=cost, before=before,
                            after=after, control=control['summary'], stress=stress['summary'],
                            timing=timing['summary'], health=health['summary'], validation=validation, adaptive=adaptive))
    return results


def _pct(n):
    return f'{n*100:+.2f}%' if n is not None else '无成交'


def export(destination, results, data):
    root = Path(destination)
    root.mkdir(parents=True, exist_ok=True)
    first = results[0]
    lines = [
        '# 投资组合历史复核', '',
        f"{first['first']} 至 {first['last']}，共 {first['days']} 个交易日。初始本金 {first['capital']:,.0f} 元，"
        f"设定往返费率 {first['cost']:g}%。信号日收盘后按主力净流入降序、代码升序排列。所有方案分别空仓起步。", '',
        '## 同期对照', '',
        '| 组合 | 规则 | 平仓笔数 | 盈利胜率 | 账户收益率 | 最大回撤 | 平均仓位 | 期末持股数 |',
        '|---|---|---:|---:|---:|---:|---:|---:|',
    ]
    metrics, daily, trades = [], [], []
    for item in results:
        for key, label in zip(('before', 'after'), ('等权', '动态') if item['adaptive'] else ('旧版比例', '新版整手')):
            s = item[key]['summary']
            values = [_pct(s[k]) for k in ('win_rate','account_return','max_dd','capital_utilization')]
            lines.append(f"| {item['name']} | {label} | {s['n']} | {values[0].lstrip('+')} | {values[1]} "
                         f"| {values[2]} | {values[3].lstrip('+')} | {s['pending']} |")
            metrics.append(dict(组合=item['name'], 规则=label, 平仓笔数=s['n'], 盈利笔数=s['wins'],
                                胜率=s['win_rate'], 账户收益率=s['account_return'], 最大回撤=s['max_dd'],
                                平均仓位=s['capital_utilization'], 期末持股数=s['pending']))
            for p in item[key]['curve']:
                daily.append([item['name'], label, p['day'], p['nav'], p['dd'], p.get('exposure'),
                              p.get('cash'), p.get('positions'), p.get('benchmark'), p.get('matched'), p.get('pool')])
            for t in item[key]['trades']:
                trades.append([item['name'], label, item['legs'][t['leg']]['name'], t['code'], t['name'],
                               t['signal'], t['buy'], t['sell'], t['entry'], t['exit'], t.get('qty'),
                               t['net'], t.get('pnl'), t.get('fees'), t.get('exit_reason', '到期')])
    lines += ['', '## 差值与成本检验', '',
              '差值为新减旧，六策略为动态减等权。回撤差为正表示跌幅缩小。费用压力只调整新账户的设定往返费率。', '',
              '| 组合 | 胜率差（百分点） | 收益差（百分点） | 回撤差（百分点） | 同仓位指数收益 | 0.50% 往返费率收益 |',
              '|---|---:|---:|---:|---:|---:|']
    for item in results:
        a, b = item['before']['summary'], item['after']['summary']
        diff = [f"{(b[k]-a[k])*100:+.2f}" if None not in (a[k],b[k]) else '—'
                for k in ('win_rate','account_return','max_dd')]
        lines.append(f"| {item['name']} | {' | '.join(diff)} | {_pct(b['matched_return'])} "
                     f"| {_pct(item['stress']['account_return'])} |")
    lines += ['', '## 固定成交规则后的风控对照', '',
              '两组都保留新版的整手、排序、现金、持仓数量、单股上限和费用。简化组关闭行情门控、行业和题材限额、单笔风险预算及相关性限制。六策略两组都按动态权重分配。', '',
              '| 组合 | 简化组笔数 | 简化组胜率 / 收益 / 回撤 | 完整组笔数 | 完整组胜率 / 收益 / 回撤 |',
              '|---|---:|---|---:|---|']
    def triple(s):
        return ' / '.join([_pct(s['win_rate']).lstrip('+'), _pct(s['account_return']), _pct(s['max_dd'])])
    for item in results:
        a, b = item['control'], item['after']['summary']
        lines.append(f"| {item['name']} | {a['n']} | {triple(a)} | {b['n']} | {triple(b)} |")
    lines += ['', '## 买入时点与健康度检验', '',
              '每列依次为平仓笔数、胜率、账户收益率和最大回撤。两组变体分别只改一项设置，均从空仓起步，未复用模拟盘资金或委托。开盘模式在买入日后经过 N 个交易日，再于下一开盘退出。健康度模式按最近已结束的入场批次评估各策略，降权或暂停的资金留在现金中。', '',
              '| 组合 | 新版默认收盘 | 改为开盘 | 保持收盘并开启健康度调整 |',
              '|---|---|---|---|']
    for item in results:
        variants = [item['after']['summary'], item['timing'], item['health']]
        columns = [f"{s['n']} 笔 · {triple(s)}" for s in variants]
        lines.append(f"| {item['name']} | {' | '.join(columns)} |")
    lines += ['', '## 多策略组合的盈亏贡献', '',
              '收益贡献按子策略已实现和未实现盈亏之和除以组合初始本金计算。子策略独立运行时的资金占用和可成交股票可能不同。', '',
              '| 组合 | 规则 | 子策略 | 数据可用天数 | 平仓笔数 | 已实现（元） | 浮盈亏（元） | 收益贡献 |',
              '|---|---|---|---:|---:|---:|---:|---:|']
    for item in results:
        if len(item['legs']) < 2:
            continue
        groups = [('before', '等权'), ('after', '动态')] if item['adaptive'] else [('after', '新版整手')]
        for key, rule in groups:
            for leg in item[key]['branches']:
                lines.append(f"| {item['name']} | {rule} | {leg['name']} | {leg['available_days']} "
                             f"| {leg['n']} | {leg['realized_pnl']:+,.2f} | {leg['unrealized_pnl']:+,.2f} "
                             f"| {_pct(leg['contribution'])} |")
    lines += ['', '## 冻结参数的分段检验', '',
              '稳健目标仅根据训练段选一个候选。验证段与最后留出段各自从空仓起步，候选不再更换。以下结果不回填上表。每段每个子策略至少有 70% 的数据覆盖。验证和留出各需至少 8 笔平仓和 5 个信号日，通过门槛仍可能有较大抽样误差。', '',
              '| 组合 | 训练选中 | 留出区间 | 新版默认参数胜率 / 收益 / 回撤 | 候选胜率 / 收益 / 回撤 | 判定 |',
              '|---|---|---|---|---|---|']
    for item in results:
        v = item['validation']
        test = v.get('test') or {}
        chosen = (v.get('selected') or {}).get('label')
        label = next((candidate['changes'] for candidate in v['candidates'] if candidate['label'] == chosen), '无')
        period = (test['start'] + ' 至 ' + test['end']) if test else '样本不足'
        stats = [f"{test[k]['n']} 笔 · {triple(test[k])}"
                 if test.get(k) else '—' for k in ('baseline','candidate')]
        lines.append(f"| {item['name']} | {label} | {period} | {' | '.join(stats)} | {v['reason']} |")
    policy = first['policy']
    lines += ['', '## 口径与边界', '',
              '- 原比例账户按次日收盘等额分批，子策略独立记账，区间末尾不建未到期仓位。旧版和新版使用同一批原始信号。',
              f"- 新账户使用次日收盘、100 股单位、单边最低佣金 {policy['min_fee']} 元、卖出税率 {policy['stamp_tax']}%（计入设定往返费率）及单边滑点 {policy['slippage']}%。",
              f"- 每日最多新开 {policy['daily_limit']} 只，总持仓上限 {policy['max_positions']} 只，单股 / 行业 / 题材上限分别为 {policy['stock_cap']}% / {policy['industry_cap']}% / {policy['theme_cap']}%，预留现金 {policy['cash_pct']}%。未知行业和题材各自合并限额。",
              '- 胜率按净盈利平仓笔数除以平仓笔数。收益与回撤按每日含现金账户净值，期末未平仓按市值计入。不同期间与成交笔数的结果不代表相同风险暴露。',
              '- 六策略使用同一组合、同一资金约束对比等权与动态权重。其余按每个组合原持有期配对，另列预设周期的对照。综合策略为原资金持续流入和强势反转各半。',
              '- 主力进攻＋强势反转按 3 日和 5 日各半分配。六策略按低波动稳健、超跌反弹、强势反转、趋势突破、主力吸筹、龙头回调的顺序，分别持有 10、3、2、5、5、5 日。',
              '- 缺数据时跳过相关信号，无法证明历史数据在当时的发布时间和修订状态。涨停跳过买入、跌停顺延卖出与费用均为日线模拟，未模拟盘口排队。历史差值不代表未来收益。',
              '- 同仓位指数按前一交易日仓位乘沪深 300 日收益，现金按零息。持仓上限仅约束新增订单。区间末尾的浮盈亏已计入收益，尚未发生的卖出费用未扣除。', '']
    lines += ['- '+note for note in dict.fromkeys(note for block in data for note in block['notes'])
              if '可用' in note or '跳过' in note]
    lines += ['', '## 核对数据', '',
              '[对照指标](对照指标.csv) · [每日净值](每日净值.csv) · [逐笔平仓](逐笔平仓.csv) · [完整回测及分段验证](results.json)',
              '', 'CSV 中收益率、胜率、仓位和回撤均为小数，0.01 表示 1%。金额单位为元。旧版比例账户没有实际股数和逐笔金额，相应字段留空。']
    (root/'组合回测对照.md').write_text('\n'.join(lines)+'\n', encoding='utf-8')
    with (root/'对照指标.csv').open('w', encoding='utf-8-sig', newline='') as fp:
        writer = csv.DictWriter(fp, fieldnames=list(metrics[0]))
        writer.writeheader()
        writer.writerows(metrics)
    for file, head, rows in (
            ('每日净值.csv', '组合 规则 日期 账户净值 回撤 仓位 现金 持股数 沪深300 同仓位沪深300 候选等权', daily),
            ('逐笔平仓.csv', '组合 规则 子策略 代码 名称 信号日 买入日 卖出日 买入价 卖出价 股数 净收益率 盈亏 费用 退出原因', trades)):
        with (root/file).open('w', encoding='utf-8-sig', newline='') as fp:
            writer = csv.writer(fp)
            writer.writerow(head.split())
            writer.writerows(rows)
    with (root/'results.json').open('w', encoding='utf-8') as fp:
        sources = [{k: block[k] for k in ('start', 'end', 'notes', 'coverage')} for block in data]
        json.dump(dict(data=sources, experiments=results), fp, ensure_ascii=False, allow_nan=False)


def main():
    parser = argparse.ArgumentParser(description='对比比例账户与按资金约束的模拟账户，数据库只读')
    parser.add_argument('--db', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--start', default='2025-12-31')
    parser.add_argument('--end', default='2026-12-30')
    parser.add_argument('--capital', type=float, default=100000)
    parser.add_argument('--skip-adaptive', action='store_true')
    args = parser.parse_args()
    if not math.isfinite(args.capital) or args.capital <= 0:
        parser.error('本金应大于零')
    data, results = [], []
    db = sqlite3.connect(args.db.expanduser().resolve().as_uri()+'?mode=ro', uri=True)
    try:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        for adaptive in ([False] if args.skip_adaptive else [False, True]):
            spec, frames, source = panels(db, args.start, args.end, args.capital, .2, adaptive)
            data.append(source)
            results.extend(compare(spec, frames, source, adaptive))
            del frames
    finally:
        db.close()
    export(args.out, results, data)


if __name__ == '__main__':
    main()
