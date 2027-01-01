"""强势反转增强规则。信号日收盘做筛选和排序，已持仓的退出条件独立判断。"""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite, prod

from analysis.reversal_market import market_level


@dataclass(frozen=True)
class Rules:
    """零关闭对应规则。市场、退出各两档，质量取 2 或 3 分。"""
    market: int = 0
    exit: int = 0
    quality: int = 0

    def __post_init__(self):
        for v, levels in [(self.market, (0,1,2)), (self.exit, (0,1,2)), (self.quality, (0,2,3))]:
            if type(v) is not int or v not in levels:
                raise ValueError('强势反转规则档位无效')

    @property
    def label(self):
        return ' · '.join([('市场关','温和市场','严格市场')[self.market],
                           ('退出关','紧退出','宽退出')[self.exit],
                           f'质量≥{self.quality}' if self.quality else '质量关'])


def _finite(value):
    return type(value) in (int, float) and isfinite(value)


def evidence(q, peer):
    """价格使用截至当日的复权日收益，成交量单位为手，同行统计已剔除本股。"""
    changes = q.returns or ()
    trend = (len(changes) >= 20 and all(_finite(x) for x in changes[-20:])
             and prod(1+x/100 for x in changes[-20:]) > 1+1e-12)
    tests = [(trend, '20日上涨'), (_finite(q.volume) and q.volume >= 50000, '成交量≥5万手'),
             (_finite(q.streak) and q.streak >= 2, '连续净流入≥2日'),
             (peer and _finite(peer[3]) and peer[3] >= .9, '同行前10%')]
    return [reason for passed, reason in tests if passed]


def annotate(data, warmup):
    """只依赖历史前缀。保留原信号排序，增强信息不写回行情缓存。"""
    closes = list(warmup[-20:])
    result = []
    for f in data:
        closes = (closes+[f['index']])[-21:]
        reasons = {code:evidence(f['quotes'][code], f['peers'].get(code)) for code in f['signals'][0]}
        result.append(dict(f, level=market_level(f['regime'], closes), evidence=reasons))
    return result


def candidate_status(frame, code, rules):
    if not frame['available'][0] or frame['level'] < rules.market:
        return '市场过滤'
    net = frame['quotes'][code].net
    if rules.quality and (len(frame['evidence'][code]) < rules.quality or not _finite(net) or net <= 0):
        return '质量过滤'
    return '入选'


def rank_candidates(frame, rules):
    """按通过数降序，条件相同时沿用原资金排名。"""
    codes = list(frame['signals'][0])
    if rules.quality:
        codes.sort(key=lambda code: -len(frame['evidence'][code]))
    return codes


def apply_rules(frame, rules):
    """只过滤新买入意向，不移除跟踪报价、在途委托或改变市场风险预算。"""
    original = frame['signals'][0]
    kept = {c:original[c] for c in rank_candidates(frame, rules)
            if candidate_status(frame, c, rules) == '入选'}
    return dict(frame, signals=[kept], exit_level=rules.exit)


def weak_industry(peer):
    return bool(peer and all(_finite(x) for x in peer[1:4])
                and peer[1] < 0 and peer[2] < 0 and peer[3] < .5)


def early_exit(frame, code, age, ret, peak):
    """以收盘复权毛收益确认，挂下一交易日原时点的卖单。"""
    level = frame['exit_level']
    if not level or age < 1:
        return ''
    loss, activate, drawdown = (.05, .05, .03) if level == 1 else (.07, .08, .04)
    if ret <= -loss + 1e-12:
        return '反转止损'
    if peak >= activate - 1e-12 and 1+ret <= (1+peak)*(1-drawdown) + 1e-12:
        return '移动止盈'
    if weak_industry(frame['peers'].get(code)):
        if 'previous_weak' in frame and (age < 2 or ret >= 0 or code not in frame['previous_weak']):
            return ''
        return '行业转弱'
    return ''


def opportunities(frame, rules, period, train_end):
    """名单与回测共用筛选和次序。仅暴露信号日已知字段，不含事后收益。"""
    positions = {code:i for i,code in enumerate(frame['signals'][0],1)}
    candidates = []
    for code in rank_candidates(frame, rules):
        q = frame['quotes'][code]
        peer = frame['peers'][code]
        reasons = frame['evidence'][code]
        status = candidate_status(frame, code, rules)
        notes = list(reasons)
        if status == '市场过滤':
            notes.append('市场未达开仓要求')
        if rules.quality and (not _finite(q.net) or q.net <= 0):
            notes.append('当日无正净流入')
        if len(reasons) < rules.quality:
            notes.append('分数未达门槛')
        candidates.append(dict(code=code, name=q.name, industry=peer[0], quality=len(reasons),
                               flow=q.net, streak=q.streak or 0, peer_rank=peer[3], reasons=notes,
                               status=status, original_rank=positions[code]))
    return dict(period=period, market_ok=frame['level'] >= rules.market and frame['available'][0],
                params=rules.label, train_end=train_end, n=len(candidates),
                qualified=sum(c['status']=='入选' for c in candidates), candidates=candidates)
