"""将同一批历史信号分别交给比例账户和有资金约束的组合账户。"""
from __future__ import annotations

from collections import Counter

from analysis import portfolio_execution, portfolio_optimizer, portfolio_policy
from analysis.screener_portfolio import PERIODS


def evaluate(frames, spec, legacy, notes, progress, check):
    legs, capital, cost = spec['legs'], spec['capital'], spec['cost']
    policy = portfolio_policy.normalize(spec.get('policy'))
    report = portfolio_execution.run(frames, legs, policy, capital, cost, check=check)
    report['legacy'] = {k: legacy[k] for k in ('summary', 'curve', 'branches')}
    report['regime'] = frames[-1]['regime']
    report['regimes'] = dict(Counter(f['regime'] for f in frames))
    for period in PERIODS:
        check()
        if all(l['period'] == period for l in legs):
            summary = report['summary']
        else:
            rules = [dict(leg, period=period) for leg in legs]
            summary = portfolio_execution.run(
                frames, rules, policy, capital, cost, check=check, details=False)['summary']
        report['periods'].append(dict(summary, period=period))
    progress(99, '核算资金与成本敏感性、滚动风险及策略贡献')
    report['analytics'] = portfolio_optimizer.analyze(
        frames, legs, policy, capital, cost, report, check=check)
    if spec.get('objective'):
        progress(99, '冻结训练参数，依次复核验证期与留出期')
        report['optimization'] = portfolio_optimizer.optimize(
            frames, legs, policy, capital, cost, spec['objective'], check=check)
    notes.extend([
        '新旧版本使用相同日期和筛选条件。原比例账户按次日收盘建仓，按原权重独立记账，期末不再新开未到期仓位。',
        '资金账户按 100 股单位、单边最低佣金及卖出印花税模拟，滑点与冲击折算为费用。涨停不买、跌停顺延，未模拟队列。',
        '持仓收益按除权参考价衔接。到期前触发的退出按次日开盘处理，期末持仓按市值计入收益，不计入平仓胜率。',
        '同仓位基准使用前日组合仓位和沪深 300 日收益，现金按零息。候选基准按信号去重、次收盘等权持有一日至再下一收盘，未扣费。',
        '行业按当时可见记录，题材取当时热点快照中排名最高的命中板块。缺失的行业或题材各自合并到未分类组，仍受上限约束。',
    ])
    if cost < policy['stamp_tax']:
        notes.append('设定往返费率低于卖出印花税，佣金仍按单边最低额、卖出税按设定税率收取。')
    if report['summary']['missing_days']:
        notes.append(f"区间内 {report['summary']['missing_days']} 日有子策略缺数据，空仓部分不能视作主动择时。")
    if report['summary']['pool_missing']:
        notes.append(f"候选等权基准有 {report['summary']['pool_missing']} 个缺价估值，缺价份额按零变动计。")
    return report
