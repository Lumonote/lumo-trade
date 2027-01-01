"""10 日多策略回放和机会名单使用相同的信号顺序与市场权重。"""
from __future__ import annotations

import math
from statistics import median, pstdev

from analysis.portfolio_policy import allocate, normalize, weights
from analysis.portfolio_signals import style_leg


NAMES = {'base':'强势反转＋120日观察', 'rank':'反转重排＋120日观察',
         'low_vol':'低波动稳健', 'leader':'龙头回调', 'mix':'三策略等权',
         'adapt':'三策略市场适配', 'rolling':'上一年选策略'}
CHOICES = ('low_vol', 'leader', 'mix', 'adapt')
STYLES = ('reversal', 'low_vol', 'leader')
REGIMES = {'risk_on':'强势','neutral':'中性','risk_off':'偏弱','recovery':'修复','halt':'暂停'}


def layout(plan, rules):
    if plan not in NAMES or plan=='rolling':
        raise ValueError('请先确定本年度的实际方案')
    styles = STYLES if plan in ('mix','adapt') else ('reversal',) if plan in ('base','rank') else (plan,)
    legs = [dict(style_leg(style,10), weight=100/len(styles)) for style in styles]
    policy = normalize(dict(rules, max_positions=5, price_type='close',
                            allocation='dynamic' if plan=='adapt' else 'fixed'))
    return legs,policy


def ranked(frame, style):
    scores = frame['picks'][style]
    # 同分时反转沿用原榜，其他分支沿用冻结的股票代码次序。
    order = sorted(scores,key=lambda c:-(scores[c] if scores[c] is not None else -1))
    selected = {}
    for code in order:
        quote = frame['quotes'][code]
        changes = quote.returns
        if not changes:
            raise ValueError('候选缺少当日可用价格窗口')
        change = math.prod(1+v/100 for v in changes)-1
        vol = pstdev(changes)
        flow = f'{quote.net:+,.0f} 万' if quote.net is not None else '缺失'
        basis = f"20日 {change:+.1%} · 波动 {vol:.2f}% · 净流入 {flow}"
        if style == 'reversal':
            basis = frame['signals'][0][code]+' · '+basis
        selected[code] = basis
    return selected


def signals(frame, plan, legs):
    """观察开关只影响次日新单。原榜和重排对照使用完全相同的观察序列。"""
    if plan in ('base','rank') and not frame['feedback_ok']:
        picks = [{}]
    elif plan=='base':
        picks = frame['signals']
    else:
        picks = [frame['ranked'][leg['style']] for leg in legs]
    return dict(frame, signals=picks, available=frame['available']*len(legs))


def watchlist(f, plan, legs, policy, capital):
    """空仓时按真实下单优先级给出观察名单。日终持仓、现金和在途订单仍会影响实际成交。"""
    active = [s if enabled else {} for s,enabled in zip(f['signals'], f['available'],strict=True)]
    targets = weights(legs,policy,f['regime'])
    orders = allocate(legs,policy,active,f['quotes'],[],equity=capital,cash=capital,regime=f['regime'])
    result = []
    for order in orders:
        i,code = order['leg'],order['code']
        leg,q = legs[i],f['quotes'][code]
        score = None if plan=='base' else f['picks'][leg['style']][code]
        result.append(dict(code=code,name=q.name,industry=q.industry,style=leg['name'],score=score,
                           reason=order['reason']))
    return result,' / '.join(f"{leg['name']} {w:.1f}%" for leg,w in zip(legs,targets,strict=True))


def stability(rows, through):
    """以截止年度以前实际完成的独立测试为依据。先约束样本量，再比较盈利覆盖和下行风险。"""
    grouped = {}
    for row in rows:
        if int(row['year'])<=through:
            grouped.setdefault(row['plan'],{})[row['year']] = row['report']['summary']
    expected = {str(t) for t in range(2023,through+1)}
    stats = []
    for plan,observations in grouped.items():
        if set(observations)!=expected:
            raise ValueError('年度对照缺失')
        series = list(observations.values())
        gains = [s['account_return'] for s in series]
        trades = sum(s['n'] for s in series)
        stats.append(dict(plan=plan, positive=sum(g>0 for g in gains), years=len(gains),
                          active=sum(s['n']>=20 and s['capital_utilization']>=.05 for s in series),
                          worst=min(gains),median=median(gains),sigma=pstdev(gains),
                          drawdown=min(s['max_dd'] for s in series), trades=trades,
                          win_rate=sum(s['wins'] for s in series)/trades if trades else None))
    return sorted(stats,key=lambda s:(s['active']==s['years'],s['positive'],s['worst'],
                                      s['drawdown'],s['median'],-s['sigma']), reverse=True)
