"""组合研究和模拟跟单共用的收盘决策。金额为元，仓位、涨跌和费率均为百分数。"""
from __future__ import annotations

import math
from collections import Counter
from operator import mul


DEFAULTS = dict(
    price_type='close', daily_limit=5, max_positions=10, stock_cap=10, industry_cap=25,
    theme_cap=30, cash_pct=10, correlation=.8, risk_pct=1, stop_loss=0, take_profit=0,
    trailing=0, atr_stop=0, slippage=.05, min_fee=5, stamp_tax=.05, impact=0,
    allocation='fixed', health_gate=False, risk_gate=True,
)
_RANGES = {
    'daily_limit': (1, 100), 'max_positions': (1, 500), 'stock_cap': (0, 100),
    'industry_cap': (0, 100), 'theme_cap': (0, 100), 'cash_pct': (0, 100),
    'correlation': (0, 1), 'risk_pct': (0, 100), 'stop_loss': (0, 100),
    'take_profit': (0, 1000), 'trailing': (0, 100), 'atr_stop': (0, 100),
    'slippage': (0, 10), 'min_fee': (0, 10000), 'stamp_tax': (0, 10), 'impact': (0, 10),
}
_STYLES = ('low_vol', 'rebound', 'reversal', 'trend', 'accum', 'leader')
# 对应六种风格的目标净值百分比，剩余部分保留现金。
_MATRIX = {
    'risk_on': (10, 0, 15, 30, 10, 25),
    'neutral': (25, 10, 15, 10, 10, 10),
    'risk_off': (20, 0, 5, 0, 5, 0),
    'recovery': (10, 20, 20, 5, 10, 5),
    'halt': (0, 0, 0, 0, 0, 0),
}


def normalize(raw=None):
    """严格校验保存方案和研究请求，避免 NaN、布尔值或未知配置绕过限制。"""
    if raw is None:
        return DEFAULTS.copy()
    if not isinstance(raw, dict) or raw.keys() - DEFAULTS.keys():
        raise ValueError('组合风控参数无效或存在未知字段')
    cfg = {**DEFAULTS, **raw}
    for key, (lo, hi) in _RANGES.items():
        types = (int,) if key in ('daily_limit', 'max_positions') else (int, float)
        if type(cfg[key]) not in types or not lo <= cfg[key] <= hi:
            raise ValueError(f'组合参数 {key} 应在 {lo} 至 {hi} 之间')
    if cfg['price_type'] not in ('open', 'close'):
        raise ValueError('组合成交时点应为开盘或收盘')
    if cfg['allocation'] not in ('fixed', 'equal', 'dynamic', 'risk'):
        raise ValueError('组合权重模式无效')
    if any(type(cfg[key]) is not bool for key in ('health_gate', 'risk_gate')):
        raise ValueError('组合开关应为布尔值')
    return cfg


def _field(row, key, default=None):
    return row.get(key, default) if isinstance(row, dict) else getattr(row, key, default)


def _finite(x):
    return type(x) in (int, float) and math.isfinite(x)


def correlation(a, b, minimum=10):
    """末日对齐的同频收益 Pearson 相关。缺少配对样本或无波动时不报告相关系数。"""
    n = min(len(a), len(b))
    if n < max(2, minimum):
        return None
    x, y = a[-n:], b[-n:]
    if not all(map(_finite, x)) or not all(map(_finite, y)):
        return None
    mx, my = math.fsum(x) / n, math.fsum(y) / n
    x, y = [v - mx for v in x], [v - my for v in y]
    dx, dy = sum(map(mul, x, x)), sum(map(mul, y, y))
    if dx <= 1e-24 or dy <= 1e-24:
        return None
    r = sum(map(mul, x, y)) / math.sqrt(dx * dy)
    return min(1., max(-1., r)) if math.isfinite(r) else None


def _volatility(q):
    changes = _field(q, 'returns') or ()
    n = len(changes)
    if n < 10 or not all(map(_finite, changes)):
        return None
    mean = sum(changes) / n
    var = sum((x - mean) ** 2 for x in changes) / (n - 1)
    return math.sqrt(var) if var > 1e-14 else None


def _risk_weights(signals, quotes, limit):
    """按各策略候选的平均历史波动倒数配置。缺历史的策略不获得额外权重。"""
    vols = []
    for picks in signals:
        sample = []
        for i, code in enumerate(picks):
            if i >= limit:
                break
            vol = _volatility(quotes.get(code))
            if vol:
                sample.append(vol)
        vols.append(sum(sample) / len(sample) if sample else None)
    fallback = max(filter(None, vols), default=1.)
    return [1 / (v or fallback) for v in vols]


def _dynamic_weights(legs, base, regime):
    """同风格按原权重拆分。自定义策略保留原占比，剩余额度按入选风格重分。"""
    targets = dict(zip(_STYLES, _MATRIX.get(regime, _MATRIX['halt'])))
    sizes = Counter()
    for leg, weight in zip(legs, base):
        if leg.get('style') in targets:
            sizes[leg['style']] += weight
    total, subset = sum(sizes.values()), sum(targets[s] for s in sizes)
    result = []
    for leg, weight in zip(legs, base):
        style = leg.get('style')
        if style in sizes:
            weight = total * targets[style] / subset * weight / sizes[style] if subset else 0.
        result.append(weight)
    return result


def weights(legs, policy, regime, health=None, signals=None, quotes=None):
    """返回各策略占账户净值的目标百分比。降权、暂停的额度留在现金中。"""
    mode = policy['allocation']
    base = [leg['weight'] for leg in legs]
    exposure = 100. - policy['cash_pct']
    if policy['risk_gate']:
        if regime not in _MATRIX or regime == 'halt':
            return [0.] * len(legs)
        if regime == 'risk_off':
            exposure = min(exposure, 30.)
    if mode == 'dynamic':
        exposure = min(exposure, sum(_MATRIX.get(regime, _MATRIX['halt'])))
        base = _dynamic_weights(legs, base, regime)
    elif mode == 'equal':
        base = [1.] * len(legs)
    elif mode == 'risk' and signals and quotes:
        base = _risk_weights(signals, quotes, policy['daily_limit'])
    # 动态风格可能在本阶段没有分配，不能把这部分挪给自定义策略。
    total = 100. if mode == 'dynamic' else sum(base)
    target = [value * exposure / total for value in base]
    if policy['health_gate'] and health is not None:
        factors = {'testing': 1., 'active': 1., 'watch': .5, 'paused': 0.}
        if len(health) != len(legs) or any(s not in factors for s in health):
            raise ValueError('策略健康状态与组合不匹配')
        target = [w * factors[s] for w, s in zip(target, health)]
    return target


def _risk_budget(policy, q, price, period, equity):
    # 以最先触发的价格退出条件估算计划风险，无法覆盖跳空和无法成交的损失。
    if not policy['risk_pct']:
        return equity
    # 仅浮盈后启用的移动止盈不构成初始止损。
    stops = [policy['stop_loss']] if policy['stop_loss'] else []
    atr = _field(q, 'atr')
    if _finite(atr) and atr > 0 and policy['atr_stop']:
        stops.append(100 * policy['atr_stop'] * atr / price)
    if stops:
        distance = min(stops)
    else:
        # 未设价格止损时，按持有期波动估算；历史不足则用 10% 作为压力假设。
        vol = _volatility(q)
        distance = vol * math.sqrt(period) if vol else 10.
    return equity * policy['risk_pct'] / max(distance, .01)


def allocate(legs, policy, signals, quotes, held, *, equity, cash, regime, health=None, skips=None):
    """只读信号时点快照。cash 已扣冻结款，held 含在途买单；amount 含买入费用。

    多策略同股只分配给最欠配的策略，持有期随该策略。每轮从尚有预算的策略中
    选相对欠配最大者，原目标较大者优先；同策略严格沿用信号顺序，未成交不回填。
    """
    def skip(key, n=1):
        if skips is not None and n:
            skips[key] = skips.get(key, 0) + n

    if not _finite(equity) or equity <= 0 or not _finite(cash):
        skip('cash', sum(map(len, signals)))
        return []
    targets = [equity * w / 100 for w in weights(legs, policy, regime, health, signals, quotes)]
    if len(targets) != len(legs) or len(signals) != len(legs):
        raise ValueError('组合信号与策略数量不匹配')
    used = Counter()
    industries, themes = Counter(), Counter()
    owned = {}
    exposure = 0.
    for pos in held:
        code, value = pos['code'], pos['value']
        if not _finite(value) or value < 0:
            raise ValueError('持仓或冻结金额无效')
        q = quotes.get(code)
        used[pos.get('leg', -1)] += value
        exposure += value
        industries[_field(q, 'industry') or pos.get('industry') or '未分类'] += value
        themes[_field(q, 'theme') or pos.get('theme') or '未分类'] += value
        owned[code] = _field(q, 'returns') or pos.get('returns') or ()
    # 同时使用可用现金和已持有市值校验，避免用估值浮盈或待卖资金提前开仓。
    budget = min(cash - equity * policy['cash_pct'] / 100, sum(targets) - exposure)
    queue = {}
    for i, signal in enumerate(signals):
        if not targets[i]:
            paused = policy['health_gate'] and health and health[i] == 'paused'
            skip('health_gate' if paused else 'risk_gate', len(signal))
        elif targets[i] - used[i] < .01:
            skip('leg_budget', len(signal))
        elif signal:
            queue[i] = iter(signal.items())
    orders, consumed = [], Counter()
    while queue:
        if (len(orders) >= policy['daily_limit'] or len(owned) >= policy['max_positions']
                or budget <= 0):
            key = ('daily_limit' if len(orders) >= policy['daily_limit'] else
                   'position_limit' if len(owned) >= policy['max_positions'] else 'cash')
            skip(key, sum(len(signals[j]) - consumed[j] for j in queue))
            break
        i = min(queue, key=lambda j: (used[j] / targets[j], -targets[j], j))
        remaining = targets[i] - used[i]
        item = next(queue[i], None)
        if item is None:
            del queue[i]
            continue
        consumed[i] += 1
        code, reason = item
        if code in owned:
            skip('overlap')
            continue
        q = quotes.get(code)
        price = _field(q, 'close', _field(q, 'price'))
        if not _finite(price) or price <= 0 or not _field(q, 'valid', True):
            skip('invalid_quote')
            continue
        industry, theme = _field(q, 'industry') or '未分类', _field(q, 'theme') or '未分类'
        limits = {
            'cash': budget, 'leg_budget': remaining,
            'stock_cap': equity * policy['stock_cap'] / 100,
            'industry': equity * policy['industry_cap'] / 100 - industries[industry],
            'theme': equity * policy['theme_cap'] / 100 - themes[theme],
            'risk_budget': _risk_budget(policy, q, price, legs[i]['period'], equity),
        }
        limit = min(limits, key=limits.get)
        amount = math.floor(limits[limit] * 100 + 1e-7) / 100
        if amount < price * 100 + policy['min_fee']:
            skip(limit if amount <= 0 else 'below_lot')
            continue
        changes = _field(q, 'returns') or ()
        if policy['correlation'] < 1 and any(
            (corr := correlation(changes, history)) is not None and corr >= policy['correlation']
            for history in owned.values()
        ):
            skip('correlation')
            continue
        orders.append(dict(code=code, leg=i, amount=amount, reason=reason))
        budget -= amount
        used[i] += amount
        if targets[i] - used[i] < .01:
            skip('leg_budget', len(signals[i]) - consumed[i])
            del queue[i]
        industries[industry] += amount
        themes[theme] += amount
        owned[code] = changes
    return orders
