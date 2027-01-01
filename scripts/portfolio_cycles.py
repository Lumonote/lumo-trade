"""本地跨市场策略复核。2022 仅用于选参，年度报告从 2023 到 2026。"""
from __future__ import annotations

import argparse
from collections import Counter

from analysis.cycle_portfolio import CHOICES, NAMES, STYLES, layout, ranked, signals, stability, watchlist
from analysis.portfolio_execution import Expiry, run
from analysis.reversal_statistics import paired, score, select_config
from scripts.backfill_reversal import store
from scripts.cycle_audit import audit
from scripts.cycle_inputs import OUTPUT, PRIOR, SOURCES, archive, merge, prepare, unpack
from scripts.validate_reversal import CAPITAL, RULES


YEARS = {'proxy':(2023,2024),'dc':(2025,2026)}


def year_data(raw, source, year, observations):
    frames = merge(raw,source,year)
    days = [f['day'] for f in frames]
    if len(days)<220 or days!=sorted(set(days)) or len({d[5:7] for d in days})!=12:
        raise ValueError('年度交易日历异常')
    for f in frames:
        f['ranked'] = {style:ranked(f,style) for style in STYLES}
        if year in YEARS[source]:
            # 使用上一轮已经冻结的逐日观察结果，不以独立年初空仓账户代替连续观察账户。
            obs = observations[f['day']]
            if (obs['source'] != source or obs['original']!=list(f['signals'][0])
                    or obs['ok'] != (obs['change']>0 and f['regime']!='halt' and f['available'][0])):
                raise ValueError('基准观察账户不一致 '+f['day'])
            f.update(feedback_ok=obs['ok'], feedback_return=obs['change'])
    return frames


def frozen():
    observations = {}
    for r in unpack(PRIOR/'opportunities.json.gz')['days']:
        p = next(v for v in r['plans'] if v['period']==10)
        observations[r['day']] = dict(source='proxy' if '分项' in r['source'] else 'dc',
            original=[c['code'] for c in sorted(p['candidates'],key=lambda c:c['original_rank'])],
            ok=p['feedback_ok'], change=p['feedback_return'])
    studies = unpack(PRIOR/'studies.json.gz')
    baseline = {}
    for s in studies:
        p = next(v for v in s['plans'] if v['period']==10)
        baseline.update(p['exploration']['runs']['仅观察账户']['annual'])
    return observations, baseline


def simulate(frames, plan, cost=.2, *, coverage=0, preview=None):
    legs,policy = layout(plan,RULES)
    data = [signals(f,plan,legs) for f in frames]
    if coverage:
        data = [dict(f,signals=[{} for _ in legs]) if f['universe']<coverage else f for f in data]
    report = run(data, legs, policy, CAPITAL, cost, expiry=Expiry('close'),risk_period=5)
    audit(report,data,cost)
    if preview is not None:
        for f,row in zip(data,preview,strict=True):
            if f['day']!=row['day']:
                raise ValueError('名单日期不一致')
            picks,params = watchlist(f,plan,legs,policy,CAPITAL)
            if plan in ('base','rank'):
                params = f"观察账户近120日 {f['feedback_return']:+.2%} · "+(
                    params if f['feedback_ok'] else '暂停新买')
            row['plans'][plan] = dict(params=params,candidates=picks)
    return report


def fit(frames):
    """依据前一完整年的净收益、回撤与四段方向一致性选择策略，输入不含测试年。"""
    candidates = [simulate(frames,key) for key in CHOICES]
    index = select_config(candidates)
    return CHOICES[index],[dict(plan=name,chosen=i==index,score=score(report),summary=report['summary'])
                           for i,(name,report) in enumerate(zip(CHOICES,candidates,strict=True))]


def params(plan, chosen):
    return {'base':'净流入原榜，原策略近120日净值上涨才开仓',
            'rank':'观察条件不变，按五因子截面分重排原榜',
            'low_vol':'20日波动不超过1.5%，当日涨跌不超过2%',
            'leader':'20日涨幅至少10%，高点回撤2%至10%',
            'mix':'强势反转、低波动稳健、龙头回调等权',
            'adapt':'按信号日市场状态调整三个策略的目标仓位',
            'rolling':'上年选出 '+NAMES[chosen]+'，全年冻结'}[plan]


def evaluate(source,training,testing,baseline):
    first,last = training[-1]['day'],testing[0]['day']
    if first>=last or int(first[:4])+1!=int(last[:4]):
        raise ValueError('训练年与测试年不相邻')
    year = last[:4]
    chosen,trials = fit(training)
    days = [dict(day=f['day'],source=SOURCES[source],regime=f['regime'],universe=f['universe'],plans={})
            for f in testing]
    records = []
    for key in NAMES:
        if key=='rolling':
            # 选择已冻结的那条策略，复用同一窗口的下单记录和压力场景。
            match = next(r for r in records if r['plan']==chosen)
            for item in days:
                actual = item['plans'][chosen]
                item['plans'][key] = dict(actual,params='上年选出 '+NAMES[chosen]+' · '+actual['params'])
            records.append(dict(match,plan=key,params=params(key,chosen)))
            continue
        report = simulate(testing,key,preview=days)
        if key=='base':
            if report['summary']!=baseline[year]:
                raise ValueError(year+' 年的观察基准与上次账单不一致')
            base = report
        stress = simulate(testing,key,.5)['summary']
        thin = sum(f['universe']<4000 for f in testing)
        liquid = simulate(testing,key,coverage=4000)['summary'] if thin else report['summary']
        records.append(dict(year=year,source=SOURCES[source],plan=key,actual=key,
                            train_start=training[0]['day'],train_end=first,params=params(key,chosen),
                            report=report,stress=stress,coverage=liquid,
                            paired=paired(base,report)))
    info = dict(year=year,source=SOURCES[source],train_end=first,chosen=chosen,trials=trials,
                regimes=dict(Counter(f['regime'] for f in testing)),thin=thin,
                minimum=min(f['universe'] for f in testing),days=len(testing))
    return records,days,info


def study():
    observations, baseline = frozen()
    rows, days, folds = [],[],[]
    for source,years in YEARS.items():
        prepare(source,range(years[0]-1,years[-1]+1))
        raw = archive(source)
        training = year_data(raw,source,years[0]-1,observations)
        for year in years:
            if year==2026:
                # 不传入 2026 年行情或报告。锁定截至 2025 年的稳定性首选，再验证下一年。
                locked = stability(rows,2025)
                print('截至2025年底冻结',locked[0]['plan'],flush=True)
            testing = year_data(raw,source,year,observations)
            reports,dates,fold = evaluate(source,training,testing,baseline)
            rows.extend(reports)
            days.extend(dates)
            folds.append(fold)
            training = testing
            print(year,fold['chosen'],[(r['plan'],round(r['report']['summary']['account_return']*100,2))
                                      for r in reports],flush=True)
        del raw,training,testing
    if any(a['day']>=b['day'] for a,b in zip(days,days[1:])):
        raise ValueError('交易日重叠')
    for item in days:
        if set(item['plans'])!=set(NAMES):
            raise ValueError('缺少方案')
    result = dict(rows=rows,names=NAMES,folds=folds,locked=locked,ranking=stability(rows,2026))
    summary = [dict(year=r['year'],source=r['source'],plan=r['plan'],train_end=r['train_end'],
                    params=r['params'],summary=r['report']['summary']) for r in rows]
    store(OUTPUT/'study.json.gz',result)
    store(OUTPUT/'review.json.gz',dict(names=NAMES,years=summary,days=days))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--report-only',action='store_true')
    group.add_argument('--compute-only',action='store_true')
    args = parser.parse_args()
    result = unpack(OUTPUT/'study.json.gz') if args.report_only else study()
    if not args.report_only:
        from scripts.cycle_robustness import extra
        extra()
    if not args.compute_only:
        from scripts.cycle_report import export
        export(OUTPUT,result,unpack(OUTPUT/'robustness.json.gz'))


if __name__=='__main__':
    main()
