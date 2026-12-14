"""按交易日推进的条件选股模拟账户。每个子策略独立记账，合并净值按初始权重计算。"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass

PERIODS = (2, 3, 5, 10)


@dataclass(slots=True)
class Quote:
    name: str
    close: float
    pct: float
    reference: float
    upper: float
    lower: float
    net: float | None
    rate: float | None
    valid: bool
    streak: int = 0
    turnover: float | None = None


class Stats:
    def __init__(self):
        self.win = self.loss = self.flat = 0
        self.gain = self.lost = 0.
        self.days = Counter()
        self.stocks = set()

    def record(self, day, code, ret):
        self.days[day] += 1
        self.stocks.add(code)
        self.win += ret > 0
        self.loss += ret < 0
        self.flat += ret == 0
        self.gain += max(ret, 0.)
        self.lost += max(-ret, 0.)

    def summary(self):
        n = self.win + self.loss + self.flat
        return dict(n=n, wins=self.win, losses=self.loss, flat=self.flat,
                    win_rate=self.win/n if n else None,
                    mean=(self.gain-self.lost)/n if n else None,
                    payoff=self.gain/self.win/(self.lost/self.loss) if self.win and self.loss else None,
                    stocks=len(self.stocks), signal_days=len(self.days),
                    sufficient=(n >= 100 and len(self.stocks) >= 50 and len(self.days) >= 20
                                and max(self.days.values()) <= n*.2))


@dataclass(slots=True)
class Position:
    signal: str
    entry: str
    due: int
    name: str
    cost: float
    price: float
    value: float
    evidence: str


class Account:
    def __init__(self, period, cost, detail=False):
        self.period, self.cost = period, cost
        self.cash = 1.
        self.held = {}
        self.nav = []
        self.stats = Stats()
        self.skips = Counter()
        self.details = [] if detail else None

    def advance(self, t, dates, quotes, previous):
        # 今日收盘售出的现金次日才可再用。开仓预算不借用今日收盘后的净值。
        day = dates[t]
        available = self.cash
        if t + self.period >= len(dates):
            self.skips['tail'] += len(previous)
        elif previous:
            candidates = previous.keys() - self.held.keys()
            self.skips['overlap'] += len(previous) - len(candidates)
            budget = min(available, self.nav[-1] / (self.period + 1)) / max(1, len(candidates))
            for code in sorted(candidates):
                q = quotes.get(code)
                if not q or not q.valid or q.close >= q.upper - 1e-6 or budget <= 1e-12:
                    self.skips['blocked'] += 1
                    continue
                self.held[code] = Position(dates[t-1], day, t+self.period, q.name,
                                           budget, q.close, budget, previous[code])
                self.cash -= budget
        for code, pos in list(self.held.items()):
            q = quotes.get(code)
            if not q or pos.entry == day:
                continue
            # 逐日按除权参考价串联，停牌日沿用上次估值。
            pos.value *= q.close / q.reference
            if t < pos.due or q.close <= q.lower + 1e-6:
                continue
            net = round(pos.value / pos.cost - 1 - self.cost, 12)
            self.cash += pos.cost * (1 + net)
            self.stats.record(pos.signal, code, net)
            self.skips['delayed'] += int(t > pos.due)
            if self.details is not None:
                self.details.append(dict(code=code, name=pos.name, signal=pos.signal, buy=pos.entry,
                                         sell=day, entry=pos.price, exit=q.close, net=net,
                                         delayed=t-pos.due, evidence=pos.evidence))
            del self.held[code]
        self.nav.append(self.cash + sum(pos.value for pos in self.held.values()))


def drawdowns(values):
    peak = 1.
    for value in values:
        peak = max(peak, value)
        yield value / peak - 1


class Portfolio:
    def __init__(self, legs, dates, cost, capital):
        self.legs, self.dates, self.capital = legs, dates, capital
        self.accounts = [{h: Account(h, cost, h == leg['period']) for h in PERIODS} for leg in legs]
        self.previous = [{} for _ in legs]
        self.index = []

    def advance(self, quotes, signals, index_close):
        t = len(self.index)
        self.index.append(index_close)
        for accounts, previous in zip(self.accounts, self.previous):
            for account in accounts.values():
                account.advance(t, self.dates, quotes, previous)
        self.previous = signals

    def _combined(self, period=None):
        accounts = [a[period or leg['period']] for a, leg in zip(self.accounts, self.legs)]
        curve = [sum(leg['weight'] * v / 100 for v, leg in zip(values, self.legs))
                 for values in zip(*(a.nav for a in accounts))]
        total = Stats()
        skips = Counter()
        for a in accounts:
            total.win += a.stats.win
            total.loss += a.stats.loss
            total.flat += a.stats.flat
            total.gain += a.stats.gain
            total.lost += a.stats.lost
            total.stocks.update(a.stats.stocks)
            total.days.update(a.stats.days)
            skips.update(a.skips)
        skips['tail'] += sum(map(len, self.previous))
        return dict(**total.summary(), period=period, account_return=curve[-1]-1,
                    end_value=round(curve[-1]*self.capital, 2), max_dd=min(drawdowns(curve)),
                    pending=sum(len(a.held) for a in accounts), counts=dict(skips)), curve

    def report(self):
        main, curve = self._combined()
        details, branches = [], []
        for i, (leg, accounts) in enumerate(zip(self.legs, self.accounts)):
            a = accounts[leg['period']]
            branches.append(dict(name=leg['name'], weight=leg['weight'], period=leg['period'],
                                 **a.stats.summary(), account_return=a.nav[-1]-1, max_dd=min(drawdowns(a.nav))))
            for trade in a.details:
                details.append(dict(trade, leg=i))
        details.sort(key=lambda x: (x['sell'], x['buy'], x['code']), reverse=True)
        months, halves = defaultdict(Stats), [Stats(), Stats()]
        middle = self.dates[len(self.dates)//2]
        for r in details:
            for stats in (months[r['sell'][:7]], halves[int(r['sell'] >= middle)]):
                stats.record(r['signal'], r['code'], r['net'])
        monthly, start = [], 1.
        for t, day in enumerate(self.dates):
            if t+1 == len(curve) or day[:7] != self.dates[t+1][:7]:
                monthly.append(dict(month=day[:7], **months[day[:7]].summary(), account_return=curve[t]/start-1))
                start = curve[t]
        baseline = self.index[0]
        points = [dict(day=d, nav=v, dd=dd, benchmark=b/baseline if b and baseline else None)
                  for d, v, dd, b in zip(self.dates, curve, drawdowns(curve), self.index)]
        return dict(summary=main, curve=points, monthly=monthly, halves=[s.summary() for s in halves],
                    middle=middle, periods=[self._combined(h)[0] for h in PERIODS],
                    branches=branches, trades=details)
