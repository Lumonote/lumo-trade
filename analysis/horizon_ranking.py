"""分持有期的观察榜。原榜不变，调参只使用已经走完持有期的历史记录。"""
from __future__ import annotations

import math
import random
from statistics import mean


HORIZONS = (1, 3, 5, 10)
COST = 0.20  # 单次往返假设成本，百分点
SIZE = 10
BASE = ('原榜', 0)
FACTORS = ('低波动', '趋势启动', '强势回调', '低位放量', '超跌修复', '基本面质量')
PROFILES = [BASE] + [(name, weight) for name in FACTORS for weight in (20, 40)]


def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def features(row, history):
    """仅接收已归档分项与信号日及以前的五个收盘涨跌幅。缺项不填中性分。"""
    scores, signals = row['scores'], row['signals']
    tech, sector, vol, fund = (number(scores.get(k)) for k in
                               ('technical', 'sector', 'volume_health', 'fundamental'))
    chg, chase, rsi = (number(signals.get(k)) for k in ('change_5d', 'chase', 'rsi'))
    values = {}
    if len(history) == 5 and None not in history:
        rms = math.sqrt(mean(v*v for v in history))
        values['低波动'] = 100 / (1 + rms / 3)
    if None not in (tech, sector, vol):
        values['趋势启动'] = .4*tech + .3*sector + .3*vol
    if None not in (tech, sector, chg, chase) and -8 <= chg <= 2:
        values['强势回调'] = .4*tech + .3*sector + .3*(100-chase)
    if None not in (vol, chase, chg) and -3 <= chg <= 8:
        values['低位放量'] = .6*vol + .4*(100-chase)
    if None not in (rsi, chg, vol) and chg < 0:
        values['超跌修复'] = .5*(100-rsi) + .5*vol
    if fund is not None:
        values['基本面质量'] = fund
    return {k: max(0., min(100., v)) for k,v in values.items()}


def rank(pool, profile):
    """只重排原榜前 30，避免因子缺失的股票获得额外分数。"""
    factor, weight = profile
    if not weight:
        return [(row, row['score']) for row in pool[:SIZE]]
    scored = [(row, round(row['score'] + (row['factors'][factor]-row['score'])*weight/100, 4))
              for row in pool[:30] if factor in row['factors']]
    return sorted(scored, key=lambda pair: (-pair[1], pair[0]['code']))[:SIZE]


def metrics(batches):
    values = [v for batch in batches for v in batch]
    if not values:
        return None
    return {'days': len(batches), 'samples': len(values),
            'win': round(100*sum(v > 0 for v in values)/len(values), 3),
            'net': round(mean(values), 4),
            'tail': round(mean(sorted(values)[:math.ceil(len(values)*.1)]), 4)}


def _lower_bound(actual, original, horizon):
    """按日期成组、连续持有期分块，避免把同一日十只股票当成独立样本。"""
    delta = [mean(a)-mean(b) for a,b in zip(actual, original)]
    rng = random.Random(42)
    draws = []
    for _ in range(1000):
        sample = []
        while len(sample) < len(delta):
            start = rng.randrange(len(delta))
            sample.extend(delta[(start+i) % len(delta)] for i in range(horizon))
        draws.append(sum(sample[:len(delta)]) / len(delta))
    return round(sorted(draws)[24], 4)


def _batches(days, profile):
    result = []
    for d in days:
        picks = d['ranks'][profile]
        if len(picks) != SIZE or any(code not in d['returns'] for code in picks):
            return []  # 绝不从第 11 名补位，也不为某个参数单独删掉不利日期
        result.append([d['returns'][code] for code in picks])
    return result


def tune(history, horizon):
    """先在较早区间选唯一参数，再评估后段。训练出场日严格早于验证报告日。"""
    n_test = max(10, 2*horizon)
    test = history[-n_test:]
    train = [d for d in history[:-n_test] if d['exit'] < test[0]['report']]
    result = {'horizon': horizon, 'training_days': len(train), 'validation_days': len(test),
              'required_validation_days': n_test, 'active': False, 'profile': BASE,
              'baseline': metrics(_batches(test, BASE)), 'candidate': None,
              'reason': '训练或验证样本不足'}
    if test:
        result.update(validation_start=test[0]['report'], validation_end=test[-1]['exit'])
    if train:
        result['training_end'] = train[-1]['exit']
    if len(train) < 12 or len(test) < n_test:
        return result
    origin = metrics(_batches(train, BASE))
    if not origin or not result['baseline']:
        result['reason'] = '原榜估值路径不全'
        return result
    candidates = []
    for profile in PROFILES[1:]:
        stats = metrics(_batches(train, profile))
        if not stats:
            continue
        # 每提高 1 个百分点胜率计 0.1 分，同时约束最差一成，避免靠放大亏损提高胜率。
        score = stats['net'] + .1*stats['win'] + .15*stats['tail']
        improves = stats['win'] > origin['win'] and stats['net'] > origin['net']
        candidates.append((improves, score, profile, stats))
    if not candidates:
        result['reason'] = '候选因子或历史价格覆盖不足'
        return result
    _, _, profile, fitted = max(candidates, key=lambda x: x[:2])
    result.update(profile=profile, training=fitted, training_base=origin)
    actual = _batches(test, profile)
    if not actual:
        result['reason'] = '候选验证路径不全'
        return result
    candidate, base = metrics(actual), result['baseline']
    lower = _lower_bound(actual, _batches(test, BASE), horizon)
    result.update(candidate=candidate, lower=lower)
    reasons = []
    if fitted['win'] <= origin['win'] or fitted['net'] <= origin['net']:
        reasons.append('训练期未双升')
    if candidate['win'] <= base['win']:
        reasons.append('胜率未提升')
    if candidate['net'] <= max(0, base['net']) or lower <= 0:
        reasons.append('净收益优势不足')
    if candidate['tail'] < base['tail']:
        reasons.append('尾部亏损扩大')
    result.update(active=not reasons, reason='、'.join(reasons) or '通过分期验证')
    return result


def _net_returns(codes, path):
    return {code: round(100*(path[-1][code][0]/path[0][code][0]-1)-COST, 8)
            for code in codes if all(code in bar for bar in path)}


def _forward_results(frozen, dates, prices, horizon):
    """独立跟踪当时发布的名单，禁止用本次参数回填旧榜。任一日缺价时不报汇总胜率。"""
    actual, original = [], []
    missing = dynamic = 0
    for entry, periods, baseline in frozen:
        if entry + horizon >= len(dates):
            continue
        period = next((p for p in periods if p.get('horizon') == horizon), None)
        if not period:
            continue
        codes = [r['code'] for r in period['picks']]
        path = [prices.get(day, {}) for day in dates[entry:entry+horizon+1]]
        returns = _net_returns(set(codes + baseline), path)
        if (len(set(codes)) != SIZE or len(set(baseline)) != SIZE
                or any(c not in returns for c in codes + baseline)):
            missing += 1
            continue
        actual.append([returns[c] for c in codes])
        original.append([returns[c] for c in baseline])
        dynamic += int(period['active'])
    return dict(days=len(actual), dynamic_days=dynamic, missing=missing,
                selected=metrics(actual) if not missing else None,
                baseline=metrics(original) if not missing else None)


def build_board(history, current, dates, prices, market, frozen=()):
    """dates 仅含已收盘交易日，prices[日期][代码] 为复权收盘价与当日涨跌幅。"""
    def prepare(pool, end):
        prepared = []
        for row in pool[:30]:
            changes = [prices.get(day, {}).get(row['code'], (None, None))[1]
                       for day in dates[max(0,end-5):end]]
            prepared.append(dict(row, factors=features(row, changes)))
        return prepared

    past = []
    # 所有因子共用相同起点，预留五个完整收盘日计算波动。不能用首日缺失禁用整个低波动策略。
    last_gap = max((i for i, day in enumerate(dates) if not prices.get(day)), default=-1)
    start = last_gap + 1 + 5
    for report, entry, pool in history:
        if entry < start:
            continue
        rows = prepare(pool, entry)
        ranks = {p: [r['code'] for r,_ in rank(rows, p)] for p in PROFILES}
        past.append((report, entry, ranks))
    today = prepare(current, len(dates))
    boards = []
    for h in HORIZONS:
        days = []
        for report, e, ranks in past:
            if e+h >= len(dates):
                continue
            path = [prices.get(d, {}) for d in dates[e:e+h+1]]
            returns = _net_returns(set().union(*ranks.values()), path)
            days.append(dict(report=report, exit=dates[e+h], ranks=ranks, returns=returns))
        report = tune(days, h)
        report['mature_days'] = len(days)
        report['uncovered_days'] = len(history)-len(past)
        report['forward'] = _forward_results(frozen, dates, prices, h)
        candidate = rank(today, report['profile'])
        latest = prices.get(dates[-1], {}) if dates else {}
        if report['active'] and market.get('restriction'):
            report.update(active=False, reason=market['restriction'])
        if report['active'] and (len(candidate) != SIZE or not market['fresh']
                                 or any(row['code'] not in latest for row, _ in candidate)):
            report.update(active=False, reason='当期行情或因子覆盖不足')
        selected = candidate if report['active'] else rank(today, BASE)
        def display(rows):
            return [dict(code=r['code'], name=r.get('name') or r['code'], score=round(score,2),
                         base=r['score'], rank=r['rank'], source=r.get('source'),
                         risk=r['signals'].get('exclusions') or []) for r,score in rows]
        report.update(picks=display(selected), preview=display(candidate) if report['profile'] != BASE else [])
        boards.append(report)
    return dict(periods=boards, cost=COST, market=market, as_of=dates[-1] if dates else None)
