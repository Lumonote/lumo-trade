"""合成日线验证动态仓位上限、降仓卖单、延期及成交复核。"""
from copy import deepcopy
from datetime import date, timedelta

import pytest

from analysis.screener_portfolio import Quote
from scripts.compound_forward import forward as original
from scripts.regime_forward import forward, verify
from scripts.rotation_review import SIZING


def _sample(days=18, signals=None):
    signals = {0: 'edcba'} if signals is None else signals
    frames = []
    for t in range(days):
        quotes = {c: Quote(c, 10, 0, 10, 11, 9, 0, 0, True, volume=100, open=10.1,
                           industry=c, theme=c) for c in 'abcdefg'}
        frames.append(dict(day=(date(2024, 12, 30)+timedelta(days=t)).isoformat(),
                           index=100, regime='neutral', available=[True], quotes=quotes,
                           signals=[dict.fromkeys(signals.get(t, ''), '命中')]))
    return frames


@pytest.mark.parametrize('cost', [.2, .5])
@pytest.mark.parametrize('period', [5, 10, 15])
def test_full_target_is_original_book_and_fast_run_is_identical(cost, period):
    frames = _sample(signals={0: 'abcde', 5: 'fg', 9: 'f', 14: 'abcd'})
    frames[0]['regime'] = 'risk_off'
    frames[1]['quotes']['a'].close = 11
    frames[5]['regime'] = 'halt'
    periods, targets = [period]*len(frames), [90]*len(frames)
    prior = deepcopy(frames)
    result = forward(frames, periods, targets, cost=cost)
    assert forward(frames, periods, targets, cost=cost, verify_ledger=False) == result
    assert frames == prior
    orders = result.pop('daily_orders')
    assert len(orders) == len(frames) and not orders[5]
    assert sum(o['amount'] for o in orders[0]) == 30000
    assert result == original(frames, periods, sizing=SIZING, cost=cost)


def test_largest_first_ties_by_code_and_no_reuse_of_expected_proceeds():
    frames = _sample(6, {0:'edcba', 2:'fg', 3:'fg'})
    frames[2]['quotes']['e'].close = 10.8
    frames[3]['quotes']['e'].reference = 10.8
    result = forward(frames, [15]*6, [90, 90, 30, 90, 90, 90])
    assert {tr['code'] for tr in result['trades']} == {'e', 'a', 'b'}
    for tr in result['trades']:
        assert tr['trigger_day'] == frames[2]['day'] and tr['sell'] == frames[3]['day']
        assert tr['exit_reason'] == '风险降仓' and tr['delayed'] == 0
    assert not result['daily_orders'][2]
    assert [o['code'] for o in result['daily_orders'][3]] == ['f', 'g']
    assert [p['positions'] for p in result['curve']] == [0, 5, 5, 2, 4, 4]


def test_zero_after_entry_cannot_revoke_limit_down_or_suspended_sale():
    frames = _sample(6, {0:'a'})
    frames[2]['quotes']['a'].close = 9
    frames[3]['quotes']['a'].volume = 0
    frames[4]['quotes']['a'].reference = 4.5
    frames[4]['quotes']['a'].close = 4.9
    frames[4]['quotes']['a'].lower = 4.05
    targets = [90, 0, 90, 90, 90, 90]
    report = forward(frames, [15]*6, targets)
    tr, = report['trades']
    assert tr['trigger_day'] == tr['buy'] == frames[1]['day']
    assert tr['sell'] == frames[4]['day'] and tr['exit'] == 4.9
    assert tr['delayed'] == report['summary']['counts']['exit_blocked'] == 2
    assert tr['pnl'] == pytest.approx(tr['qty']*(2*4.9-10)-tr['fees'])
    prior = forward(frames[:4], [15]*4, targets[:4])
    assert prior['curve'] == report['curve'][:4]
    order, = prior['rebalance']
    assert order['trigger_day'] == tr['trigger_day'] and order['price_type'] == 'close'


def test_existing_expiry_and_delayed_sales_already_count_toward_cut():
    frames = _sample(9, {0:'a', 1:'bc'})
    frames[6]['quotes']['a'].volume = 0
    # a 已于年末以 5 日入账。降到 30% 时扣除其次日到期卖单，余下两只无需强卖。
    periods = [5]+[15]*8
    targets = [90]*5+[30]*4
    result = forward(frames, periods, targets)
    trade, = result['trades']
    assert trade['code'] == 'a' and trade['exit_reason'] == '到期'
    assert trade['delayed'] == 1 and trade['sell'] == frames[7]['day']
    assert 'trigger_day' not in trade
    assert {h['code'] for h in result['holdings']} == {'b', 'c'}
    frames[4]['quotes']['b'].volume = 0
    targets[3] = targets[4] = 30
    frames[4]['quotes']['a'].volume = 0
    reduced = forward(frames, periods, targets)
    assert [tr['code'] for tr in reduced['trades']] == ['a']
    assert reduced['trades'][0]['trigger_day'] == frames[3]['day']


def test_mid_target_blocks_additions_without_forcing_exit():
    frames = _sample(5, {0:'abcd', 1:'ef'})
    result = forward(frames, [10]*5, [90, 31, 31, 31, 31])
    assert not result['daily_orders'][1] and not result['trades']
    assert result['curve'][-1]['positions'] == 4


@pytest.mark.parametrize('field', ['target', 'trigger_day', 'fees', 'cash', 'orders', 'delayed'])
def test_verify_rejects_changed_execution_evidence(field):
    frames = _sample(5)
    targets, periods = [90, 90, 0, 0, 0], [10]*5
    report = forward(frames, periods, targets)
    if field == 'target':
        targets[2] = 90
    elif field == 'cash':
        report['curve'][3]['cash'] += 10
    elif field == 'orders':
        report['daily_orders'][0][0]['amount'] -= 2000
    else:
        report['trades'][0][field] = '2024-12-31' if field == 'trigger_day' else 1
    with pytest.raises(ValueError):
        verify(report, frames, periods, targets)


@pytest.mark.parametrize('periods,targets', [([5], []), ([8], [90]), ([5], [91]), ([15], [-1]),
                                            ([5], [True]), ([5], [30.])])
def test_reject_invalid_schedule(periods, targets):
    with pytest.raises(ValueError):
        forward(_sample(1), periods, targets, verify_ledger=False)
