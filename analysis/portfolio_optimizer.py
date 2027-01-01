"""投资组合研究。只重放已生成的逐日信号，不写配置、不下单。"""
from __future__ import annotations

import math
from copy import deepcopy
from statistics import fmean

from analysis import portfolio_policy

OBJECTIVES = ('win', 'return', 'drawdown', 'balanced', 'risk', 'dynamic')


def _run(frames, legs, policy, capital, cost, check):
    from analysis.portfolio_execution import run
    check()
    return run(frames, legs, policy, capital, cost, check=check, details=False)


def _rolling(curve):
    """按交易日滚动。每个窗口从前一个收盘净值起算，不能沿用窗外高点。"""
    nav = [1.] + [row['nav'] for row in curve]
    returns = [b / a - 1 if a > 0 else 0. for a, b in zip(nav, nav[1:])]
    rows = []
    for n in (20, 60, 120):
        for end in range(n, len(nav)):
            base = nav[end - n]
            if base <= 0:
                continue
            peak, dd = base, 0.
            for value in nav[end - n + 1:end + 1]:
                peak = max(peak, value)
                dd = min(dd, value / peak - 1)
            series = returns[end - n:end]
            avg = fmean(series)
            sigma = math.sqrt(sum((v - avg)**2 for v in series) / (n - 1))
            rows.append(dict(window=n, day=curve[end-1]['day'], account_return=nav[end]/base-1,
                             max_dd=dd, volatility=sigma*math.sqrt(242),
                             sharpe=avg*math.sqrt(242)/sigma if sigma > 1e-12 else None))
    return rows


def _contributions(curve, n):
    """各策略累计盈亏占初始本金比例转为日增量，保留空仓日。"""
    prev = [0.] * n
    series = [[] for _ in range(n)]
    for row in curve:
        current = row.get('contributions')
        if not current or len(current) != n:
            return [[] for _ in range(n)]
        for values, new, old in zip(series, current, prev):
            values.append(new - old)
        prev = current
    return series


def _weights(legs, sizes):
    """按最大余数分配整数权重，每条策略至少保留 1%。"""
    total = sum(sizes)
    target = [(100-len(legs))*size/total for size in sizes]
    weights = [1 + math.floor(x) for x in target]
    order = sorted(range(len(legs)), key=lambda i: target[i] - math.floor(target[i]), reverse=True)
    for i in order[:100-sum(weights)]:
        weights[i] += 1
    return [dict(leg, weight=w) for leg, w in zip(legs, weights)]


def _shock(curve, loss):
    """最重仓日收盘后立即承受给定损失。冻结仓位，不预设止损一定成交。"""
    t = max(range(len(curve)), key=lambda i: curve[i]['exposure'])
    prefix = curve[:t+1]
    shocked = curve[t]['nav'] * (1 - curve[t]['exposure'] * loss)
    peak = max(1., max(row['nav'] for row in prefix))
    dd = min(min(row['dd'] for row in prefix), shocked/peak - 1)
    return dict(day=curve[t]['day'], n=0, win_rate=None, max_dd=dd, account_return=shocked-1,
                capital_utilization=curve[t]['exposure'])


def analyze(frames, legs, policy, capital, cost, report, *, check=lambda: None):
    """对照每次只改一类设置。持仓冲击截止于冲击发生时，其他场景重放整个区间。"""
    policy = portfolio_policy.normalize(policy)
    curve = report['curve']
    contributions = _contributions(curve, len(legs))
    matrix = [[portfolio_policy.correlation(a, b) for b in contributions] for a in contributions]
    scenarios = []

    def scenario(kind, label, *, params=policy, amount=capital, fees=cost):
        check()
        if (params, amount, fees) == (policy, capital, cost):
            summary = report['summary']
        else:
            summary = _run(frames, legs, params, amount, fees, check)['summary']
        scenarios.append(dict(kind=kind, label=label, summary=summary))

    for amount in (100000, 300000, 500000, 1000000):
        scenario('capital', f'本金 {amount//10000} 万元', amount=amount)
    if len(legs) > 1:
        for code, label in [('fixed', '设定权重'), ('equal', '子策略等权'), ('risk', '风险分配'),
                            ('dynamic', '随市场调整')]:
            scenario('weight', label, params=dict(policy, allocation=code))
    fees = min(10., max(.5, cost + .3))
    if fees > cost:
        scenario('stress', f'往返费率 {fees:g}%', fees=fees)
    impact = min(10., policy['impact'] + .15)
    if impact > policy['impact']:
        scenario('stress', f'单边冲击 {impact:g}%', params=dict(policy, impact=impact))
    if curve and any(p['exposure'] > 0 for p in curve):
        for label, loss in [('持仓下跌 8%', .08), ('连续三日各跌 5%', 1-.95**3)]:
            summary = _shock(curve, loss)
            scenarios.append(dict(kind='stress', label=f"{summary['day']} {label}", summary=summary))
    return dict(rolling=_rolling(curve), correlation=matrix, scenarios=scenarios, notes=[
        '相关系数按各策略逐日净损益贡献计算，保留空仓日。少于 10 日或无波动时留空。',
        '下跌情景在仓位最高日冻结持股，按冲击后的净值和截至当时的回撤估算，不统计胜率。',
        '其他场景按原区间重新撮合。单边冲击上调模拟流动性下降，未模拟逐笔委托队列。',
    ])


def _variants(legs, policy, objective):
    """预先限定实验组，避免在同一小样本上穷举所有参数的笛卡尔积。"""
    mode = 'dynamic' if objective == 'dynamic' else policy['allocation']
    base = dict(policy, allocation=mode)
    if objective == 'dynamic':
        yield '动态仓位', legs, base
    else:
        yield '等权', legs, dict(base, allocation='equal')
        yield '风险分配', legs, dict(base, allocation='risk')
        yield '随市场调整', legs, dict(base, allocation='dynamic')
        if len(legs) > 1:
            sizes = list(range(1, len(legs)+1))
            yield '偏重前序策略', _weights(legs, sizes[::-1]), dict(base, allocation='fixed')
            yield '偏重后序策略', _weights(legs, sizes), dict(base, allocation='fixed')
    for h in (2, 3, 5, 10):
        yield f'持有 {h} 日', [dict(leg, period=h) for leg in legs], base
    for k in (1, 3, 5):
        yield f'每日最多 {k} 只', legs, dict(base, daily_limit=k)
    yield '收紧单股仓位', legs, dict(base, stock_cap=round(policy['stock_cap']*.7, 2))
    yield '收紧持仓数量', legs, dict(base, max_positions=max(1, policy['max_positions']//2))
    yield '固定止盈止损', legs, dict(base, stop_loss=5, take_profit=10)
    yield '移动止盈', legs, dict(base, trailing=5)
    yield '短持精选', [dict(leg, period=2) for leg in legs], dict(base, daily_limit=3)


def _changes(legs, policy, new_legs, params):
    desc = []
    names = dict(daily_limit='日开仓上限', max_positions='持仓上限', stock_cap='单股上限', stop_loss='止损',
                 take_profit='止盈', trailing='移动止盈')
    modes = dict(fixed='固定权重', risk='风险分配', equal='等权分配', dynamic='动态权重')
    if params['allocation'] != policy['allocation']:
        desc.append(modes[params['allocation']])
    for key, label in names.items():
        if policy[key] != params[key]:
            desc.append(f'{label} {params[key]:g}' + (' 只' if key in ('daily_limit', 'max_positions') else '%'))
    for key, label, unit in [('weight', '权重', '%'), ('period', '期限', ' 日')]:
        if any(a[key] != b[key] for a, b in zip(legs, new_legs)):
            desc.append(label + ' ' + '/'.join(str(leg[key]) for leg in new_legs) + unit)
    return '，'.join(desc) or '沿用当前配置'


def _score(report, objective, nlegs):
    summary = report['summary']
    if not summary['n']:
        return None
    ret, dd, win = summary['account_return'], summary['max_dd'], summary['win_rate']
    if objective == 'win':
        # 胜率高但成交很少不能得满分。以有成交的信号日数收缩胜率。
        days = summary['signal_days']
        return (win*days + 5) / (days + 10) + min(0., ret) + dd*.25
    if objective == 'return':
        return ret
    if objective == 'drawdown':
        return dd + min(0., ret) + ret*.1
    if objective == 'risk':
        # 用每日损益贡献的平方和份额度量集中度。此处仅为风险集中代理，非协方差风险平价。
        energies = [sum(x*x for x in s) for s in _contributions(report['curve'], nlegs)]
        total = sum(energies)
        concentration = sum((v/total)**2 for v in energies) if total else 1.
        return ret + dd - .15*(concentration - 1/nlegs)
    # 动态目标限定为市场自适应分配，在同一量纲下与稳健目标对照。
    return ret + .75*dd + .2*(win-.5)


def _window(frames):
    return dict(start=frames[0]['day'], end=frames[-1]['day'], days=len(frames),
                baseline=None, candidate=None)


def _support(summary, train=False):
    return summary['n'] >= (20 if train else 8) and summary['signal_days'] >= (10 if train else 5)


def _coverage(frames, nlegs):
    return min(sum(bool(f['available'][i]) for f in frames) / len(frames) for i in range(nlegs))


def optimize(frames, legs, policy, capital, cost, objective, *, check=lambda: None):
    """只在前半段挑选一组参数。验证段与留出段各自空仓起步，绝不带入未来退出价。"""
    if objective not in OBJECTIVES:
        raise ValueError('请选择有效的优化目标')
    if not legs:
        raise ValueError('优化至少需要一条子策略')
    if any(a['day'] >= b['day'] for a, b in zip(frames, frames[1:])):
        raise ValueError('优化需要日期严格递增且不重复的交易日')
    policy = portfolio_policy.normalize(policy)
    objective_note = {
        'win': '胜率按信号日数向 50% 收缩，并扣除亏损与回撤惩罚。',
        'return': '目标分为扣费后账户收益率。',
        'drawdown': '目标分以最大回撤为主，扣除亏损惩罚并计入十分之一收益率。',
        'balanced': '目标分为账户收益加 0.75 倍负回撤和 0.2 倍胜率偏离 50% 的差值。',
        'risk': '目标分兼顾收益、回撤及各策略每日净损益平方和的集中程度。',
        'dynamic': '限定市场动态分配，再以收益、回撤和胜率的稳健目标评分。',
    }
    result = dict(objective=objective, passed=False, reason='', train=None, validation=None,
                  test=None, selected=None, candidates=[], notes=[
                      objective_note[objective],
                      '前半段训练，后两段各四分之一用于验证和留出。各段独立建仓，期末持仓按市值计入收益，胜率只计平仓。',
                      '需至少 80 日，各段每个子策略覆盖不低于 70%。训练至少 20 笔平仓、10 个信号日，验证和留出各至少 8 笔、5 个信号日。',
                      '候选只在训练段选择一次。多次试验同一留出区间会削弱证据，结果不会自动应用。',
                  ])
    # 开始日期取所有子策略均首次有数据之后，保留此后每个缺失交易日。
    first = max(next((i for i, row in enumerate(frames) if row['available'][j]), len(frames))
                for j in range(len(legs)))
    if first >= len(frames):
        result['reason'] = '缺少至少一条子策略的历史数据'
        return result
    if first:
        result['notes'].append(f'起始 {first} 个交易日尚未覆盖全部子策略，已从训练前剔除。')
    frames = frames[first:]
    n = len(frames)
    left, right = (n//2, 3*n//4) if n >= 24 else (n, n)
    train, validation, test = frames[:left], frames[left:right], frames[right:]
    result['train'] = _window(train)
    if test:
        result.update(validation=_window(validation), test=_window(test))
    else:
        result['notes'].append('不足 24 日，只列训练期对照，未划分验证和留出区间。')
    failures = []
    if n < 80:
        failures.append(f'有效区间 {n} 日，少于 80 日，仅供探索')

    fitted = []
    seen = {}
    baseline = ('当前方案', legs, policy)
    for label, rules, settings in [baseline, *_variants(legs, policy, objective)]:
        params = portfolio_policy.normalize(settings)
        key = tuple((leg['period'], leg['weight']) for leg in rules), tuple(sorted(params.items()))
        if key in seen:
            continue
        replay = _run(train, rules, params, capital, cost, check)
        stats = replay['summary']
        seen[key] = stats
        score = _score(replay, objective, len(legs))
        trial = dict(label=label, score=score, summary=stats, eligible=_support(stats, train=True),
                     changes=_changes(legs, policy, rules, params))
        result['candidates'].append(trial)
        if label == baseline[0]:
            result['train']['baseline'] = stats
        elif score is not None:
            fitted.append((trial, rules, params))
    # 仅展示训练段的局部敏感性，网格不能参与选优或接触留出段。
    result['sensitivity'] = []
    for period in (2, 3, 5, 10):
        rules = [dict(leg, period=period) for leg in legs]
        for limit in (1, 3, 5):
            params = dict(policy, daily_limit=limit)
            key = tuple((period, leg['weight']) for leg in rules), tuple(sorted(params.items()))
            summary = seen.get(key)
            if summary is None:
                summary = _run(train, rules, params, capital, cost, check)['summary']
            result['sensitivity'].append(dict(period=period, daily_limit=limit, summary=summary))
    if not fitted:
        result['reason'] = '训练段候选没有平仓样本，无法选优'
        return result
    chosen, rules, params = max(fitted, key=lambda row: (row[0]['eligible'], row[0]['score']))
    result['selected'] = dict(label=chosen['label'], legs=deepcopy(rules), policy=params)
    result['train']['candidate'] = chosen['summary']
    original = result['candidates'][0]
    if not original['eligible'] or not chosen['eligible'] or _coverage(train, len(legs)) < .7:
        failures.append('训练样本或数据覆盖不足')
    elif chosen['score'] <= original['score']:
        failures.append('训练目标未优于当前方案')

    # 同一候选逐段复核，不因任何一期结果改换下一名。
    for key, title, window in [('validation', '验证', validation), ('test', '留出', test)]:
        if not window:
            continue
        a = _run(window, legs, policy, capital, cost, check)
        b = _run(window, rules, params, capital, cost, check)
        base, candidate = a['summary'], b['summary']
        result[key].update(baseline=base, candidate=candidate)
        if not (_support(base) and _support(candidate)) or _coverage(window, len(legs)) < .7:
            failures.append(title + '样本或数据覆盖不足')
        elif (_score(b, objective, len(legs)) <= _score(a, objective, len(legs))
              or candidate['account_return'] <= max(0., base['account_return'])
              or candidate['win_rate'] <= base['win_rate'] or candidate['max_dd'] < base['max_dd']):
            failures.append(title + '段未同时改善胜率、正收益和目标分，或回撤扩大')
    result.update(passed=not failures, reason='，'.join(failures) or '冻结参数通过验证和留出检验，仅供复核')
    return result
