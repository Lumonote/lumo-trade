import datetime as dt

import pytest

from analysis.portfolio_execution import Expiry, run
from analysis.screener_portfolio import Quote
from scripts.reversal_horizon import CAPITAL, LEG, RULES, evaluate
from scripts.reversal_horizon_report import compare


def sample():
    frames = []
    for i in range(22):
        day = (dt.date(2025, 1, 2) + dt.timedelta(days=i)).isoformat()
        q = Quote('样本', 10, 0, 10, 11, 9, 100, 5, True, open=10, volume=1000,
                  returns=[-6., 6.]*10)
        frames.append(dict(day=day, quotes={'a': q}, signals=[{'a': '入选'} if not i else {}],
                           available=[True], regime='neutral', index=100))
    return frames


def test_budget_period_is_independent_of_execution_period():
    frames = sample()
    policy = dict(RULES, max_positions=5, price_type='open')
    leg = dict(LEG, period=6)
    frozen = run(frames, [leg], policy, CAPITAL, .2, expiry=Expiry('close'), risk_period=5)
    prior = run(frames, [LEG], policy, CAPITAL, .2, expiry=Expiry('close', 1))
    normal = run(frames, [leg], policy, CAPITAL, .2, expiry=Expiry('close'))
    for field in ('trades', 'summary', 'curve'):
        assert frozen[field] == prior[field]
    assert normal['trades'][0]['qty'] < frozen['trades'][0]['qty']
    assert frozen['trades'][0]['sell'] == normal['trades'][0]['sell'] == frames[7]['day']
    assert frozen['branches'][0]['period'] == leg['period'] == 6
    assert LEG['period'] == 5
    for bad in [0, -1, True, 5., '5']:
        with pytest.raises(ValueError, match='风险预算天数'):
            run(frames, [leg], policy, CAPITAL, .2, risk_period=bad)


def test_grid_freezes_initial_budget_and_counts_overlapping_windows():
    frames = sample()
    details = []
    rows = evaluate(frames, '测试', details=details)['rows']
    assert len(rows) == len(details) == 36
    assert len({(r['buy'], r['sell'], r['period']) for r in rows}) == 36
    assert len({d['report']['trades'][0]['qty'] for d in details}) == 1
    for r in rows:
        if r['period'] == 6:
            r['nav'] = [1.]+[1.1]*21
        else:
            r['nav'] = [1.]*22
    result = compare(rows, rows[0]['name'], window=10)
    assert result['windows'] == 13
    assert result['rolling_both'] == 2
    assert result['pairs'][10][1] == 2
    with pytest.raises(ValueError, match='滚动窗口'):
        compare(rows, rows[0]['name'], window=23)
