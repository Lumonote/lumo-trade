"""买入日 D 后统一按第 N 个交易日到期，季度衔接同一个账户。"""
import datetime as dt
import json
import math

import pytest

from analysis.portfolio_execution import Expiry, run
from analysis.screener_portfolio import Quote
from scripts.reversal_validation import validate_horizon, validate_timing


def _fixture(period, buy='open', sell='close', *, extra=0, blocked=False):
    days = [dt.date(2025, 3, 27)+dt.timedelta(days=i) for i in range(25)]
    frames = []
    for i, day in enumerate(d for d in days if d.weekday() < 5):
        px = 10 + .1*i
        q = Quote('样本', px, 1, px-.1, px+1, px-1, 100, 5, True, open=px-.03,
                  volume=0 if blocked and i == period+1 else 1000)
        frames.append(dict(day=day.isoformat(), index=100, regime='neutral', quotes={'a': q},
                           signals=[{'a': '反转'} if i in (0, 15) else {}], available=[True]))
    report = run(frames, [dict(name='强势反转', period=period, weight=100)],
                 dict(price_type=buy, max_positions=5), 100000, .2, expiry=Expiry(sell, extra))
    return report, frames


@pytest.mark.parametrize('period', range(2, 11))
@pytest.mark.parametrize('buy', ['open', 'close'])
@pytest.mark.parametrize('sell', ['open', 'close'])
def test_all_horizons_and_continuous_quarters(period, buy, sell):
    report, frames = _fixture(period, buy, sell)
    audit = validate_horizon(report, frames, 100000, buy, sell, period)
    assert audit['passed'] and audit['total']['n'] == 1
    assert report['trades'][0]['sell'] == frames[1+period]['day']
    q1, q2 = audit['quarterly']
    assert (q1['quarter'], q2['quarter']) == ('2025Q1', '2025Q2')
    assert q1['win_rate'] is None and q1['n'] == 0 and q2['n'] == 1
    assert q2['win_rate'] == audit['total']['win_rate']
    assert q1['end_value'] == q2['start_value'] == 100000*report['curve'][2]['nav']
    assert q2['days'] + q1['days'] == audit['days']
    assert math.prod(1+x['account_return'] for x in [q1, q2])-1 == pytest.approx(audit['total']['account_return'])
    assert q2['realized_pnl'] == report['trades'][0]['pnl']
    assert q1['unrealized_change'] + q2['unrealized_change'] == pytest.approx(audit['total']['unrealized_pnl'])
    assert audit['annual'][0]['account_return'] == audit['total']['account_return']
    json.dumps(audit, allow_nan=False)


@pytest.mark.parametrize('period', [True, 1, 11, 5., None, '3'])
def test_period_must_be_an_integer_in_range(period):
    with pytest.raises(ValueError, match='整数'):
        validate_horizon({}, [], 100000, 'open', 'close', period)


def test_distinguish_branch_mismatch_extra_day_and_genuine_delay():
    report, frames = _fixture(5, extra=1)
    assert validate_timing(report, frames, 100000, 'open', 'close', 6)['passed']
    with pytest.raises(ValueError, match='实际到期日'):
        validate_horizon(report, frames, 100000, 'open', 'close', 5)
    with pytest.raises(ValueError, match='固定持有'):
        validate_horizon(report, frames, 100000, 'open', 'close', 6)
    report, frames = _fixture(9, blocked=True)
    assert validate_horizon(report, frames, 100000, 'open', 'close', 9)['blocked_exit_days'] == 1
    frames[10]['quotes']['a'].volume = 1000
    with pytest.raises(ValueError, match='延迟或留仓'):
        validate_horizon(report, frames, 100000, 'open', 'close', 9)
