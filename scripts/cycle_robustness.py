"""对照原口径和同日涨跌额复核，重跑观察账户，核验入选名次的独立表现。"""
from __future__ import annotations

from analysis.cycle_portfolio import NAMES, STYLES, ranked
from scripts.backfill_reversal import store
from scripts.cycle_inputs import OUTPUT, PRIOR, archive, merge, prepare, unpack
from scripts.portfolio_cycles import YEARS, fit, frozen, simulate, year_data
from scripts.reversal_candidate_audit import compare_candidates
from scripts.reversal_walkforward import backtest, monitor_curve


def candidate_check(frames):
    """保持市场观察条件和原股池，只替换截面顺序。包含双方共同入选日期。"""
    before = [dict(f,signals=f['signals'] if f['feedback_ok'] else [{}]) for f in frames]
    after = [dict(f,signals=[f['ranked']['reversal']] if f['feedback_ok'] else [{}]) for f in frames]
    return compare_candidates(before,after,10)


def observed(train, test):
    # 两个独立行情包在年界不继承持仓。2025 和 2026 的观察账户则保持连续。
    nav = monitor_curve(backtest(train,10)['curve'], backtest(test,10)['curve'])
    if len(train)<120 or [f['day'] for f in train+test]!=[p['day'] for p in nav]:
        raise ValueError('观察窗口未预热或日历不同')
    # 独立核对净值变化和原风险开关。本轮没有行业转弱提前卖出条件。
    for i,f in enumerate(test,len(train)):
        change = nav[i]['nav']/nav[i-120]['nav']-1
        allowed = change>0 and f['regime'] in ('neutral','recovery','risk_off','risk_on') and f['available'][0]
        f.update(feedback_ok=allowed,feedback_return=change)


def verify_feedback(frames, reference):
    for f in frames:
        previous = reference[f['day']]
        if f['feedback_ok']!=previous['ok'] or abs(f['feedback_return']-previous['change'])>1e-10:
            raise ValueError('观察账户变动不一致 '+f['day'])


def rerun_aligned(training):
    raw = archive('aligned')
    test = [f for year in YEARS['dc'] for f in merge(raw,'aligned',year)]
    for f in test:
        f['ranked'] = {s:ranked(f,s) for s in STYLES}
    observed(training,test)
    results = {}
    for year in YEARS['dc']:
        selected,_ = fit(training)
        frames = [f for f in test if f['day'][:4]==str(year)]
        reports = {p:simulate(frames,p)['summary'] for p in NAMES if p!='rolling'}
        reports['rolling'] = reports[selected]
        results[str(year)] = dict(chosen=selected,reports=reports,thin=sum(f['universe']<4000 for f in frames))
        training = frames
    return results


def extra():
    prepare('aligned')
    observations,_ = frozen()
    result = dict(candidates={})
    for source, years in YEARS.items():
        raw = archive(source)
        samples = []
        for year in years:
            data = year_data(raw,source,year,observations)
            result['candidates'][str(year)] = candidate_check(data)
            samples.extend(data)
        if source=='dc':
            train = year_data(raw,source,years[0]-1,observations)
            observed(train,samples)
            verify_feedback(samples,observations)
            del raw, samples, data
            result['aligned'] = rerun_aligned(train)
        else:
            # 只检查本轮日期。此前的净值来自已冻结的原策略连续曲线，不重跑更早年度。
            previous = unpack(PRIOR/'studies.json.gz')[0]
            curve = next(p for p in previous['plans'] if p['period']==10)['before']['curve']
            changes = {point['day']:point['nav']/curve[i-120]['nav']-1
                       for i,point in enumerate(curve) if i>=120}
            for f in samples:
                if abs(f['feedback_return']-changes[f['day']])>1e-10:
                    raise ValueError('资金分项观察账户不一致 '+f['day'])
            del raw,samples,data
    store(OUTPUT/'robustness.json.gz',result)
    return result


if __name__=='__main__':
    extra()
