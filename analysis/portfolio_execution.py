"""投资组合共用现金账。收盘分配预算，下一交易日按规则成交，不预读区间终点。

股数按模拟盘的 100 股单位向下取整。持有期间按除权参考价接续市值，
不推断送股、现金分红或税务明细。所有收益率都是小数，费用及预算单位为元。
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass

from analysis import portfolio_policy
from analysis.screener_portfolio import Stats, drawdowns


def transaction_fees(gross, side, policy, cost):
    """cost 是含印花税的双边费率（百分点），最低佣金和执行损耗逐笔计。"""
    if gross <= 0:
        return 0.
    stamp = policy['stamp_tax']
    commission = max(policy['min_fee'], gross * max(0., cost-stamp) / 200)
    tax = stamp if side == 'sell' else 0.
    friction = policy['slippage'] + policy['impact']
    return round(commission + gross * (tax + friction) / 100, 2)


def buy_lot(amount, price, policy, cost):
    """在含费预算内求最大整手股数，价格跳空不追加预算。"""
    if not price or not math.isfinite(price) or price <= 0 or not math.isfinite(amount) or amount <= 0:
        return 0, 0.
    low, high = 0, int((amount + 1e-8) / (100 * price))
    while low < high:
        mid = (low + high + 1) // 2
        gross = mid * 100 * price
        if gross + transaction_fees(gross, 'buy', policy, cost) <= amount + 1e-8:
            low = mid
        else:
            high = mid - 1
    return low * 100, transaction_fees(low * 100 * price, 'buy', policy, cost)


def stop_reason(ret, peak, atr_pct, policy):
    """相对入场价的收盘毛收益、收盘最高涨幅、信号日 ATR / 入场价。"""
    if policy['stop_loss'] and ret <= -policy['stop_loss']/100 + 1e-12:
        return '止损'
    if policy['atr_stop'] and atr_pct and atr_pct > 0 and ret <= -policy['atr_stop']*atr_pct + 1e-12:
        return 'ATR止损'
    if policy['take_profit'] and ret >= policy['take_profit']/100 - 1e-12:
        return '止盈'
    if (policy['trailing'] and peak > 0 and
            1 + ret <= (1 + peak) * (1 - policy['trailing']/100) + 1e-12):
        return '移动止盈'
    return ''


def health_state(outcomes):
    """按已完成的入场日等权，暂停时也保留独立影子账户以便判断恢复。"""
    if len(outcomes) < 10:
        return 'testing'
    recent = outcomes[-20:]
    mean = sum(recent) / len(recent)
    return 'paused' if mean < -.01 else 'watch' if mean <= 0 else 'active'


@dataclass(slots=True)
class _Lot:
    code: str
    name: str
    leg: int
    signal: str
    buy: str
    start: int
    due: int
    evidence: str
    qty: int
    entry: float
    fee: float
    industry: str
    theme: str
    atr_pct: float
    value: float
    price: float
    mfe: float = 0.
    mae: float = 0.
    trigger: str = ''

    @property
    def basis(self):
        return self.qty * self.entry + self.fee

    def holding(self, equity, t):
        return dict(code=self.code, name=self.name, leg=self.leg, qty=self.qty, buy=self.buy,
                    entry=self.entry, value=self.value, weight=self.value/equity if equity > 0 else 0.,
                    industry=self.industry, theme=self.theme, price=self.price,
                    days=t-self.start, pnl=self.value-self.basis)

    def excursion(self):
        ret = self.value / (self.qty * self.entry) - 1
        self.mfe, self.mae = max(self.mfe, ret), min(self.mae, ret)
        return ret


def _price(q, kind):
    price = getattr(q, kind, None)
    volume = getattr(q, 'volume', None)
    if (price and price > 0 and math.isfinite(price)
            and volume and volume > 0 and math.isfinite(volume)):
        return price
    return None


@dataclass(frozen=True, slots=True)
class Expiry:
    """研究回放的到期卖价与顺延天数。零表示买入日后的第 N 个交易日。"""
    price_type: str
    extra_days: int = 0

    def __post_init__(self):
        if self.price_type not in ('open', 'close'):
            raise ValueError('卖出时点须为开盘或收盘')
        if type(self.extra_days) is not int or self.extra_days not in (0, 1):
            raise ValueError('到期日只能额外顺延零或一个交易日')


class _Book:
    """按股票持有唯一头寸。子策略只做损益归属，订单共享资金、额度和风险限制。"""
    def __init__(self, legs, policy, capital, cost, expiry=None, risk_period=None, early_exit=None):
        self.legs, self.policy, self.cost = legs, policy, cost
        # 持有期研究可固定波动风险的估算天数。到期日和业绩归属始终使用真实周期。
        self.budget_legs = legs if risk_period is None else [dict(leg, period=risk_period) for leg in legs]
        self.cash = capital
        self.kind = policy['price_type']
        # 原有开盘模式在持满 N 日后的下一开盘离场。显式指定时点时独立计算到期日。
        self.expiry = Expiry(self.kind, int(self.kind == 'open')) if expiry is None else expiry
        self.early_exit = early_exit
        # 研究回调只在本次回放中生效，不向模拟盘的持仓快照写入新字段。
        self.rule_days = {}
        self.pending = []
        self.held = {}
        self.trades = []
        self.counts = Counter()
        self.realized = [0.] * len(legs)
        self.fees = 0.
        self.closed = [defaultdict(list) for _ in legs]

    @property
    def equity(self):
        return self.cash + sum(lot.value for lot in self.held.values())

    def health(self, i):
        outstanding = {lot.buy for lot in self.held.values() if lot.leg == i}
        completed = self.closed[i]
        batches = sorted(completed.keys() - outstanding)[-20:]
        return health_state([sum(completed[b])/len(completed[b]) for b in batches])

    def _enter(self, t, frame):
        for order in self.pending:
            code, leg = order['code'], order['leg']
            q = frame['quotes'].get(code)
            price = _price(q, self.kind)
            if price is None or (q.upper and price >= q.upper - 1e-6):
                self.counts['blocked'] += 1
                self.counts['suspended' if price is None else 'limit_up'] += 1
                continue
            qty, fee = buy_lot(min(self.cash, order['amount']), price, self.policy, self.cost)
            if not qty:
                self.counts['blocked'] += 1
                self.counts['below_lot'] += 1
                continue
            self.cash -= qty * price + fee
            self.fees += fee
            self.held[code] = _Lot(
                code, order['name'], leg, order['signal'], frame['day'], t,
                t+self.legs[leg]['period']+self.expiry.extra_days, order['reason'],
                qty, price, fee, order['industry'], order['theme'], order['atr']/price,
                qty*price, price)
        self.pending = []

    def _sell(self, lot, price, value, t, day):
        fee = transaction_fees(value, 'sell', self.policy, self.cost)
        self.fees += fee
        proceeds = value - fee
        self.cash += proceeds
        pnl = round(proceeds-lot.basis, 8)
        self.realized[lot.leg] += pnl
        net = round(pnl/lot.basis, 12)
        self.closed[lot.leg][lot.buy].append(net)
        lot.value = value
        lot.excursion()
        self.counts['delayed'] += int(t > lot.due)
        self.trades.append(dict(code=lot.code, name=lot.name, signal=lot.signal, buy=lot.buy,
                                sell=day, entry=lot.entry, exit=price, net=net, delayed=t-lot.due,
                                evidence=lot.evidence, leg=lot.leg, qty=lot.qty, fees=lot.fee+fee,
                                pnl=pnl, basis=lot.basis, exit_reason=lot.trigger or '到期',
                                mfe=lot.mfe, mae=lot.mae, industry=lot.industry, theme=lot.theme))
        if lot.code in self.rule_days:
            self.trades[-1]['trigger_day'] = self.rule_days.pop(lot.code)
        del self.held[lot.code]

    def _exit_kind(self, lot):
        # 原有止损止盈仍按次日开盘处理，研究规则提前离场时沿用原定卖出时点。
        return 'open' if lot.trigger and lot.code not in self.rule_days else self.expiry.price_type

    def advance(self, t, frame):
        # 订单预算已在昨日收盘冻结，当日计划卖出资金不能提前复用。
        self._enter(t, frame)
        for lot in list(self.held.values()):
            q = frame['quotes'].get(lot.code)
            if not q or not q.reference or q.reference <= 0:
                if lot.due <= t:
                    self.counts['exit_blocked'] += 1
                continue
            units = lot.qty if lot.start == t else lot.value / q.reference
            if lot.due <= t:
                price = _price(q, self._exit_kind(lot))
                if price is not None and (not q.lower or price > q.lower + 1e-6):
                    self._sell(lot, price, units*price, t, frame['day'])
                    continue
                self.counts['exit_blocked'] += 1
            if not _price(q, 'close'):
                continue
            lot.price, lot.value = q.close, units*q.close
            lot.industry = getattr(q, 'industry', '') or lot.industry
            lot.theme = getattr(q, 'theme', '') or lot.theme
            ret = lot.excursion()
            if t < lot.due and not lot.trigger:
                lot.trigger = stop_reason(ret, lot.mfe, lot.atr_pct, self.policy)
                if (not lot.trigger and self.early_exit is not None
                        and t > lot.start and t+1 < lot.due):
                    reason = self.early_exit(frame, lot.code, t-lot.start, ret, lot.mfe)
                    if not isinstance(reason, str) or (reason and reason.strip() in ('', '到期')):
                        raise ValueError('提前退出规则须返回空串或有效原因，不能使用“到期”')
                    if reason:
                        lot.trigger = reason.strip()
                        self.rule_days[lot.code] = frame['day']
                if lot.trigger:
                    lot.due = t+1

    def plan(self, t, frame, states):
        equity = self.equity
        if equity <= 0:
            return
        available = frame.get('available', [True] * len(self.legs))
        signals = [s if ok else {} for s, ok in zip(frame['signals'], available)]
        if not any(signals):
            return
        orders = portfolio_policy.allocate(
            self.budget_legs, self.policy, signals, frame['quotes'],
            [p.holding(equity, t) for p in self.held.values()],
            equity=equity, cash=self.cash, regime=frame['regime'], health=states, skips=self.counts)
        for order in orders:
            q = frame['quotes'][order['code']]
            self.pending.append(dict(order, name=q.name, signal=frame['day'], action='buy',
                                     price_type=self.kind, atr=getattr(q, 'atr', 0.) or 0.,
                                     industry=getattr(q, 'industry', '') or '',
                                     theme=getattr(q, 'theme', '') or ''))

    def rebalance(self, t):
        sells = [dict(code=p.code, name=p.name, leg=p.leg, amount=p.value, action='sell',
                      reason=p.trigger or '到期', price_type=self._exit_kind(p))
                 for p in self.held.values() if p.due <= t+1]
        for order in sells:
            if order['code'] in self.rule_days:
                order['trigger_day'] = self.rule_days[order['code']]
        return sells + self.pending


def _performance(curve):
    values = [row['nav'] for row in curve]
    returns = [n/p-1 if p > 0 else 0. for p, n in zip([1.] + values, values)]
    days = len(returns)
    mean = sum(returns)/days
    sigma = math.sqrt(sum((x-mean)**2 for x in returns)/max(1, days-1))
    dd = min(row['dd'] for row in curve)
    annual = values[-1]**(242/days)-1 if values[-1] > 0 else None
    return dict(account_return=values[-1]-1, max_dd=dd, annualized_return=annual,
                sharpe=mean*math.sqrt(242)/sigma if sigma > 1e-12 else None,
                calmar=annual/abs(dd) if annual is not None and dd < 0 else None,
                capital_utilization=sum(r['exposure'] for r in curve)/days,
                avg_positions=sum(r['positions'] for r in curve)/days,
                max_positions=max(r['positions'] for r in curve))


def _stats(trades):
    stats = Stats()
    gain = loss = total = winning = 0.
    for x in trades:
        stats.record(x['signal'], x['code'], x['net'])
        total += x['basis']
        if x['pnl'] > 0:
            winning += x['basis']
            gain += x['pnl']
        else:
            loss -= x['pnl']
    return dict(**stats.summary(), profit_factor=gain/loss if loss else None,
                weighted_win_rate=winning/total if total else None)


def _breakdowns(curve, trades):
    middle = curve[len(curve)//2]['day']
    months = defaultdict(list)
    halves = [[], []]
    for x in trades:
        months[x['sell'][:7]].append(x)
        halves[int(x['sell'] >= middle)].append(x)
    monthly = []
    start = bench = 1.
    for t, point in enumerate(curve):
        month = point['day'][:7]
        if t+1 < len(curve) and month == curve[t+1]['day'][:7]:
            continue
        monthly.append(dict(month=month, **_stats(months[month]),
                            account_return=point['nav']/start-1 if start else None,
                            benchmark_return=point['benchmark']/bench-1 if point['benchmark'] and bench else None))
        start, bench = point['nav'], point['benchmark']
    return monthly, [_stats(part) for part in halves], middle


def _pool_move(signal, entry, current):
    # T 日收盘信号，T+1 收盘等权进入，T+2 收盘估值。缺价份额保持原值。
    # 保留首次出现的顺序，避免不同进程按随机哈希顺序累加导致净值尾数不一致。
    codes = dict.fromkeys(code for s, ok in zip(signal['signals'], signal['available']) if ok for code in s)
    move = missing = 0
    for code in codes:
        q = current['quotes'].get(code)
        if not _price(entry['quotes'].get(code), 'close') or not _price(q, 'close') or not q.reference:
            missing += 1
        else:
            move += q.close/q.reference-1
    return move/max(1, len(codes)), missing


def _shadows(legs, policy, capital, cost, expiry=None, risk_period=None, early_exit=None):
    return [_Book([dict(leg, weight=100)], dict(policy, health_gate=False, allocation='fixed'),
                  capital, cost, expiry, risk_period, early_exit) for leg in legs]


def _step(shadows, t, frame):
    # 独立观察每条策略。用主账户仓位做健康判定，暂停后就无法取得恢复样本。
    for i, shadow in enumerate(shadows):
        shadow.advance(t, frame)
        shadow.plan(t, dict(frame, signals=[frame['signals'][i]], available=[frame['available'][i]]), None)
    return [shadow.health(0) for shadow in shadows]


def shadow_step(frame, legs, policy, capital, cost, snapshot=None):
    """供模拟盘按收盘日推进，已处理的日期幂等，快照只保留健康判定需要的记录。"""
    if snapshot and frame['day'] <= snapshot['day']:
        return snapshot['states'], snapshot
    shadows = _shadows(legs, portfolio_policy.normalize(policy), capital, cost)
    t = 0
    if snapshot:
        t = snapshot['t'] + 1
        for shadow, data in zip(shadows, snapshot['books'], strict=True):
            shadow.cash = data['cash']
            shadow.pending = data['pending']
            shadow.held = {p['code']: _Lot(**p) for p in data['held']}
            shadow.closed[0].update({k: list(v) for k, v in data['closed'].items()})
    states = _step(shadows, t, frame)
    books, codes = [], set()
    for shadow in shadows:
        codes.update(shadow.held)
        codes.update(o['code'] for o in shadow.pending)
        open_days = {p.buy for p in shadow.held.values()}
        closed = shadow.closed[0]
        keep = set(sorted(closed.keys() - open_days)[-20:]) | open_days
        books.append(dict(cash=shadow.cash, pending=shadow.pending,
                          held=[asdict(p) for p in shadow.held.values()],
                          closed={k: v for k, v in closed.items() if k in keep}))
    return states, dict(day=frame['day'], t=t, states=states, books=books, held_codes=sorted(codes))


def run(frames, legs, policy, capital, cost, *, check=lambda: None, details=True, expiry=None,
        risk_period=None, early_exit=None):
    """重放有序收盘信号，最后一天仍正常估值和排单。简版省略分期表和候选等权曲线。

    early_exit(frame, code, age, ret, peak) 为无副作用的收盘研究规则，影子账户同样执行。
    age 从买入次日起计，收益及峰值为复权毛收益小数，返回空串表示持有。
    """
    if not frames or not legs or not math.isfinite(capital) or capital <= 0:
        raise ValueError('需要交易日、策略和有效本金')
    if not math.isfinite(cost) or cost < 0:
        raise ValueError('往返成本无效')
    policy = portfolio_policy.normalize(policy)
    if expiry is not None and not isinstance(expiry, Expiry):
        raise ValueError('到期卖出规则无效')
    if risk_period is not None and (type(risk_period) is not int or risk_period < 1):
        raise ValueError('风险预算天数须为正整数')
    if early_exit is not None and not callable(early_exit):
        raise ValueError('提前退出规则须为可调用对象')
    book = _Book(legs, policy, capital, cost, expiry, risk_period, early_exit)
    shadows = _shadows(legs, policy, capital, cost, expiry, risk_period, early_exit) if policy['health_gate'] else []
    curve = []
    peak = pool = matched = 1.
    missing_days = pool_missing = 0
    baseline = frames[0]['index']
    last_index = baseline
    for t, frame in enumerate(frames):
        check()
        if t and frame['day'] <= frames[t-1]['day']:
            raise ValueError('组合交易日应严格递增')
        flags = frame['available']
        if len(flags) != len(legs) or len(frame['signals']) != len(legs):
            raise ValueError('组合信号与策略数量不匹配')
        missing_days += int(not all(flags))
        book.advance(t, frame)
        states = (_step(shadows, t, frame) if shadows else
                  [book.health(i) for i in range(len(legs))])
        book.plan(t, frame, states)
        equities = book.equity
        exposure = equities-book.cash
        floats = [0.] * len(legs)
        for lot in book.held.values():
            floats[lot.leg] += lot.value-lot.basis
        contributions = [(pnl + u)/capital for pnl, u in zip(book.realized, floats)]
        leg_nav = [1+value*100/leg['weight'] if leg['weight'] else 1.
                   for value, leg in zip(contributions, legs)]
        nav = equities/capital
        peak = max(peak, nav)
        idx = frame['index']
        benchmark = idx/baseline if idx and baseline else None
        if not idx or not last_index:
            matched = None
        elif t and matched is not None:
            matched *= 1 + curve[-1]['exposure']*(idx/last_index-1)
        last_index = idx
        if t >= 2 and details:
            move, missing = _pool_move(frames[t-2], frames[t-1], frame)
            pool *= 1+move
            pool_missing += missing
        curve.append(dict(day=frame['day'], nav=nav, dd=nav/peak-1, benchmark=benchmark, matched=matched,
                          pool=pool if details else None, exposure=exposure/equities if equities > 0 else 0., cash=book.cash,
                          positions=len(book.held), leg_nav=leg_nav, contributions=contributions,
                          regime=frame['regime'], health=states, available=flags))
    # 目标差额仅用于归因。实际可下单金额还受整手、行业及当期信号等限制。
    targets = portfolio_policy.weights(legs, policy, frame['regime'], states,
                                       frame['signals'], frame['quotes'])
    branches = []
    for i, leg in enumerate(legs):
        invested = sum(lot.value for lot in book.held.values() if lot.leg == i)
        branches.append(dict(name=leg['name'], weight=leg['weight'], period=leg['period'],
                             **_stats(x for x in book.trades if x['leg'] == i),
                             account_return=leg_nav[i]-1, contribution=contributions[i],
                             max_dd=min(drawdowns(row['leg_nav'][i] for row in curve)),
                             pnl=book.realized[i]+floats[i], realized_pnl=book.realized[i],
                             unrealized_pnl=floats[i], health=states[i],
                             current_weight=invested/equities if equities > 0 else 0.,
                             target_weight=targets[i]/100, delta_amount=equities*targets[i]/100-invested,
                             available_days=sum(row['available'][i] for row in curve)))
    benchmark_return = benchmark-1 if benchmark is not None else None
    summary = dict(**_stats(book.trades), **_performance(curve), period=None,
                   benchmark_return=benchmark_return,
                   excess_return=nav-benchmark if benchmark is not None else None,
                   cost_drag=book.fees/capital, fees=book.fees, realized_pnl=sum(book.realized),
                   unrealized_pnl=sum(floats), cash=book.cash, end_value=round(equities, 2),
                   frozen=sum(order['amount'] for order in book.pending),
                   matched_return=matched-1 if matched is not None else None,
                   pool_return=pool-1 if details else None, pool_missing=pool_missing, missing_days=missing_days,
                   pending=len(book.held), counts=dict(book.counts))
    monthly, halves, middle = _breakdowns(curve, book.trades) if details else ([], [], None)
    book.trades.reverse()
    return dict(summary=summary, curve=curve, monthly=monthly, halves=halves, middle=middle,
                periods=[], branches=branches, trades=book.trades, rebalance=book.rebalance(t),
                holdings=[lot.holding(equities, t) for lot in book.held.values()])
