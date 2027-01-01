"""按年滚动训练和验证。仅加载本地研究文件，绝不将回测名单提交交易。"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from itertools import product

from analysis.portfolio_execution import Expiry, run
from analysis.reversal_rules import Rules, annotate, apply_rules, early_exit, opportunities, weak_industry
from analysis.reversal_statistics import MIN_EXPOSURE, MIN_TRADES, paired, score, select_config
from scripts.backfill_reversal import load, store
from scripts.reversal_oos_source import ROOT
from scripts.reversal_validation import validate_walkforward
from scripts.reversal_walkforward_data import OUTPUT, SOURCES, prepare, read
from scripts.validate_reversal import CAPITAL, LEG, RULES


GRID = tuple(Rules(*spec) for spec in product((1, 2), (1, 2), (2, 3)))
PLANS = {6: ('open','6日收买开卖'), 10: ('close','10日收买收卖')}


def backtest(data, period, *, fee=.2, audit=True):
    sell = PLANS[period][0]
    signal = early_exit if any(f.get('exit_level') for f in data) else None
    report = run(data, [dict(LEG,period=period)], dict(RULES,max_positions=5,price_type='close'),
                 CAPITAL, fee, expiry=Expiry(sell), risk_period=5, early_exit=signal)
    if audit:
        verify = validate_walkforward(report, data, CAPITAL, 'close', sell, period, signal)
        report['annual'] = verify['annual']
    report['exits'] = dict(Counter(t['exit_reason'] for t in report['trades']))
    return report


def fit(training, period):
    """只接收单个训练窗。候选配置均启用三项规则，序号同时决定同分顺序。"""
    trials = [backtest([apply_rules(f, rule) for f in training], period, audit=False) for rule in GRID]
    selected = select_config(trials)
    table = []
    for i, (rule, report) in enumerate(zip(GRID, trials, strict=True)):
        s = report['summary']
        table.append(dict(params=rule.label, score=score(report), chosen=i==selected,
                          eligible=s['n']>=MIN_TRADES and s['capital_utilization']>=MIN_EXPOSURE,
                          summary=s))
    return GRID[selected], table


def fold(data, year):
    """前一年末已公开的价格可用于选参，末日未平仓按市值计，不用测试年的退出价。"""
    training = [f for f in data if int(f['day'][:4]) == year-1]
    testing = [f for f in data if int(f['day'][:4]) == year]
    for part in (training, testing):
        if len(part) < 220 or len({f['day'][5:7] for f in part}) != 12 or any(
                a['day'] >= b['day'] for a,b in zip(part, part[1:])):
            raise ValueError(f'{year} 训练或测试日历不完整')
    if training[-1]['day'] >= testing[0]['day']:
        raise ValueError('训练与验证重叠')
    return training, testing


def verify_reference(report, archive, period, year):
    previous = next(r['report'] for r in archive[year] if r['period']==period)
    for key in ('curve', 'summary', 'trades'):
        if previous[key] != report[key]:
            raise ValueError(f'{year} 年 {period} 日 {key} 与原始基准不一致')


def feedback_frames(data, curve, window=120):
    """独立原策略从训练首日持续运行，观察到 T 日的过去 120 日净值变化，只影响 T+1 新买。"""
    if window <= 0 or [f['day'] for f in data] != [p['day'] for p in curve]:
        raise ValueError('观察账户日历与行情不一致')
    previous = set()
    for i, f in enumerate(data):
        change = curve[i]['nav']/curve[i-window]['nav']-1 if i >= window else None
        allowed = (change is not None and change > 0 and f['available'][0]
                   and f['regime'] in ('risk_on','recovery','neutral','risk_off'))
        yield dict(f, signals=f['signals'] if allowed else [{}], previous_weak=previous,
                   feedback_ok=allowed, feedback_return=change)
        previous = {code for code, peer in f['peers'].items() if weak_industry(peer)}


def monitor_curve(training, testing):
    """两个缓存之间不继承持仓或订单。以训练末日净值接续空仓起步的测试收益。"""
    if not training or not testing or training[-1]['day'] >= testing[0]['day']:
        raise ValueError('观察账户的训练和测试日历冲突')
    last = training[-1]['nav']
    return training + [dict(day=p['day'], nav=last*p['nav']) for p in testing]


def exploratory(data, before, stressed, period, days):
    """看过主实验后提出的固定对照，单列结果，不参与历年选参、主报告或机会名单。"""
    testing = len(before['curve'])
    training = data[:-testing]
    monitor = monitor_curve(backtest(training, period)['curve'], before['curve'])

    def gate(curve, window=120):
        return list(feedback_frames(data, curve, window))[-testing:]

    filtered = gate(monitor)
    if [f['day'] for f in filtered] != [p['day'] for p in before['curve']]:
        raise ValueError('探索账户日期与主对照不一致')
    for f in filtered:
        picks = next(p for p in days[f['day']]['plans'] if p['period'] == period)
        picks.update(feedback_ok=f['feedback_ok'], feedback_return=f['feedback_return'])
        ranked = sorted(picks['candidates'], key=lambda c: c['original_rank'])
        if ([c['code'] for c in ranked] if f['feedback_ok'] else []) != list(f['signals'][0]):
            raise ValueError('观察账户名单与回测不一致')
    costly = gate(monitor_curve(backtest(training,period,fee=.5)['curve'], stressed['curve']))
    runs = {}
    for name, rule in [('仅观察账户', Rules()), ('再加确认退出', Rules(exit=2)),
                       ('再加质量≥2', Rules(exit=2, quality=2))]:
        frames = [apply_rules(f, rule) for f in filtered]
        account = backtest(frames, period)
        runs[name] = dict(account=account, paired=paired(before, account),
                          stress=backtest([apply_rules(f,rule) for f in costly],period,fee=.5)['summary'],
                          annual={str(y):backtest([f for f in frames if int(f['day'][:4])==y], period)['summary']
                                  for y in sorted({int(f['day'][:4]) for f in frames})})
    sensitivity = {str(n):backtest(gate(monitor,n),period)['summary'] for n in (100,140)}
    return dict(allowed=sum(f['feedback_ok'] for f in filtered), runs=runs, sensitivity=sensitivity)


def simulate(data, source, period, archive, days):
    from scripts.reversal_candidate_audit import compare_candidates
    years, old, enhanced = [], [], []
    for year in range(int(data[0]['day'][:4])+1, int(data[-1]['day'][:4])+1):
        training, test = fold(data, year)
        rules, trials = fit(training, period)
        adjusted = [apply_rules(f, rules) for f in test]
        old.extend(test)
        enhanced.extend(adjusted)
        before = backtest(test, period)
        verify_reference(before, archive, period, str(year))
        after = backtest(adjusted, period)
        variants = {name:backtest([apply_rules(f, rule) for f in test], period)
                    for name, rule in [('仅市场过滤',Rules(market=rules.market)),
                                       ('仅提前退出',Rules(exit=rules.exit)),
                                       ('仅质量过滤',Rules(quality=rules.quality))]}
        for f, actual in zip(test, adjusted, strict=True):
            day = f['day']
            item = days.setdefault(day,dict(day=day,source=SOURCES[source][0],regime=f['regime'],
                                            level=f['level'], index=f['index'], plans=[]))
            picks = opportunities(f, rules, period, training[-1]['day'])
            if [p['code'] for p in picks['candidates'] if p['status']=='入选'] != list(actual['signals'][0]):
                raise ValueError('机会名单和账户信号不一致 '+day)
            item['plans'].append(picks)
        years.append(dict(year=str(year),train_start=training[0]['day'],train_end=training[-1]['day'],
                          params=rules.label, config=asdict(rules), trials=trials, before=before,
                          after=after, variants=variants, candidates=compare_candidates(test,adjusted,period)))
        print(source,period,year,rules.label,*(f"{r['summary']['account_return']:+.2%}"
              for r in (before,after)),flush=True)
    # 年初更新收盘决策规则，既有挂单按上个交易日已确认的时点执行。
    before, after = backtest(old, period), backtest(enhanced, period)
    stress = dict(before=backtest(old,period,fee=.5),after=backtest(enhanced,period,fee=.5))
    return dict(period=period,name=PLANS[period][1],years=years,before=before,after=after,
                paired=paired(before, after), exploration=exploratory(data, before, stress['before'], period, days),
                stressed=stress)


def study():
    studies, days = [], {}
    for source, (label, note) in SOURCES.items():
        if not (OUTPUT/(source+'_inputs.json.gz')).exists():
            prepare(source)
        data, warmup = read(source)
        data = annotate(data, warmup)
        archive = load(ROOT/('proxy.json.gz' if source=='proxy' else 'baseline.json.gz'))['cases'][0]['years']
        studies.append(dict(label=label, note=note,
                            plans=[simulate(data,source,p,archive,days) for p in PLANS]))
    if sorted(days) != list(days) or any(len(d['plans'])!=2 for d in days.values()):
        raise ValueError('两条独立样本外日历重叠或缺失')
    store(OUTPUT/'studies.json.gz', studies)
    store(OUTPUT/'opportunities.json.gz', dict(days=list(days.values())))
    return studies


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--report-only',action='store_true')
    mode.add_argument('--compute-only',action='store_true')
    args = parser.parse_args()
    studies = load(OUTPUT/'studies.json.gz') if args.report_only else study()
    if not args.compute_only:
        from scripts.reversal_walkforward_report import export
        export(OUTPUT, studies)


if __name__ == '__main__':
    main()
