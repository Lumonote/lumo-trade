"""合成信号和报价核对弱市亏损退出、主动降仓与账本。"""
from copy import deepcopy
from datetime import date, timedelta

import pytest

from analysis.screener_portfolio import Quote
from scripts.leader_forward import forward as baseline
from scripts.weak_forward import forward, verify


def _data(n=20, signals=None):
    if signals is None:
        signals = {0: 'edcba'}
    frames = []
    for t in range(n):
        quotes = {c: Quote(c, 10., 0, 10., 11., 9., 100, 0, True, open=10.1, volume=100, industry=c)
                  for c in 'abcdefg'}
        frames.append(dict(day=(date(2024, 12, 31)+timedelta(days=t)).isoformat(),
                           index=100, regime='neutral', quotes=quotes, available=[True],
                           signals=[dict.fromkeys(signals.get(t, ''), '入选')]))
    return frames


@pytest.mark.parametrize('period', [5, 10, 15])
@pytest.mark.parametrize('cost', [.2, .5])
def test_disabled_controls_reproduce_original_fields(period, cost):
    frames = _data(20, {0:'edcba', 5:'fg', 10:'cd', 17:'a'})
    frames[5]['regime'] = 'risk_off'
    frames[1]['quotes']['a'].close = 11
    original = deepcopy(frames)
    args = frames, [period]*20, [90]*20, [0]*20
    report = forward(*args, cost=cost)
    assert report == forward(*args, cost=cost, verify_ledger=False)
    prior = baseline(frames, [period]*20, [0]*20, [0]*20, cost=cost)
    for lot in prior['trades']:
        del lot['base_period'], lot['extended']
    assert report == prior and frames == original


def test_current_day_stop_precedes_cut_then_lowest_return_and_code_order():
    frames = _data(6, {0:'edcba', 2:'fg'})
    frames[2]['quotes']['e'].close = 9.42  # 毛亏 5.8%，计入双边费后超过 6%。
    frames[2]['quotes']['d'].close = 9.8
    targets, stops = [90, 90, 30, 90, 90, 90], [0, 0, .06, 0, 0, 0]
    report = forward(frames, [15]*6, targets, stops)
    assert [(e['code'], e['reason']) for e in report['daily_events'][2]] == [
        ('e', '亏损退出'), ('d', '主动降仓'), ('a', '主动降仓')]
    assert not report['daily_orders'][2]
    assert all(t['trigger_day'] == frames[2]['day'] and t['sell'] == frames[3]['day']
               for t in report['trades'])
    assert {p['code'] for p in report['holdings']} == {'b', 'c'}


def test_mid_target_cut_reduces_worst_not_largest_and_no_reuse_of_future_cash():
    frames = _data(5, {0:'abcd', 2:'efg'})
    frames[2]['quotes']['b'].close = 10.8
    frames[2]['quotes']['c'].close = 9.9
    report = forward(frames, [10]*5, [90, 90, 45, 90, 90], [0]*5)
    assert report['daily_events'][2] == [dict(code='c', action='卖出', reason='主动降仓')]
    assert report['daily_orders'][2] == []
    assert report['curve'][3]['positions'] == 3


def test_signal_day_period_and_maturity_take_priority_over_new_controls():
    frames = _data(9, {0:'a', 1:'bcd'})
    frames[5]['quotes']['a'].close = frames[5]['quotes']['b'].close = 9.2
    report = forward(frames, [5]+[15]*8, [90]*5+[16]*4, [0]*5+[.06]*4)
    assert [(e['code'], e['reason']) for e in report['daily_events'][5]] == [
        ('a', '到期'), ('b', '亏损退出'), ('c', '主动降仓')]
    assert next(t for t in report['trades'] if t['code'] == 'a').get('trigger_day') is None
    assert [h['code'] for h in report['holdings']] == ['d']


def test_irrevocable_stop_delayed_by_limit_and_suspension_no_repeated_cut():
    frames = _data(7, {0:'abc'})
    frames[2]['quotes']['a'].close = 9.3
    frames[3]['quotes']['a'].reference = 9.3
    frames[3]['quotes']['a'].lower = frames[3]['quotes']['a'].close = 8.37
    frames[4]['quotes']['a'].volume = 0
    frames[5]['quotes']['a'].reference = 8.37/2
    frames[5]['quotes']['a'].close = 4.5
    frames[5]['quotes']['a'].lower = 3.8
    targets, stops = [90]*3+[30, 30, 90, 90], [0, 0, .06, 0, 0, 0, 0]
    report = forward(frames, [15]*7, targets, stops)
    trade, = report['trades']
    assert trade['delayed'] == report['summary']['counts']['exit_blocked'] == 2
    assert trade['trigger_day'] == frames[2]['day'] and trade['sell'] == frames[5]['day']
    assert trade['exit_reason'] == '亏损退出' and trade['pnl'] == pytest.approx(-trade['qty']-trade['fees'])
    assert not any(report['daily_events'][3:])
    short = forward(frames[:5], [15]*5, targets[:5], stops[:5])
    assert short['curve'] == report['curve'][:5]
    assert short['rebalance'][0]['trigger_day'] == trade['trigger_day']


def test_stale_losing_mark_cannot_trigger_stop_but_zero_target_schedules_all():
    frames = _data(6, {0:'ab'})
    frames[2]['quotes']['a'].close = 9.2
    frames[3]['quotes']['a'].volume = 0
    report = forward(frames, [15]*6, [90]*4+[0, 90], [0, 0, 0, .06, 0, 0])
    assert report['daily_events'][3] == []
    assert [e['reason'] for e in report['daily_events'][4]] == ['主动降仓']*2
    assert report['summary']['pending'] == 0


def test_net_loss_including_exact_threshold():
    frames = _data(5, {0:'a'})
    # 含买入费的成本 14017.5 元，平价卖出再扣费 24.5 元。
    threshold = 42/14017.5
    report = forward(frames, [5]*5, [90]*5, [0, 0, threshold, 0, 0])
    assert report['trades'][0]['exit_reason'] == '亏损退出'
    assert report['trades'][0]['trigger_day'] == frames[2]['day']


@pytest.mark.parametrize('field', ['cash', 'fees', 'trigger_day', 'exit_reason', 'events', 'orders'])
def test_reject_tampered_records(field):
    frames = _data(5)
    args = frames, [5]*5, [90, 90, 0, 90, 90], [0]*5
    report = forward(*args)
    if field == 'cash':
        report['curve'][3]['cash'] += 1
    elif field == 'events':
        report['daily_events'][2].reverse()
    elif field == 'orders':
        report['daily_orders'][0][0]['amount'] -= 2000
    else:
        report['trades'][0][field] = 0
    with pytest.raises(ValueError):
        verify(report, *args)


@pytest.mark.parametrize('stops', [[], [-.06], [True], [float('nan')], [float('inf')]])
def test_bad_stop_schedule(stops):
    with pytest.raises(ValueError):
        forward(_data(1), [5], [90], stops, verify_ledger=False)


def test_independent_requires_same_day_membership_and_net_loss():
    frames = _data(6, {0:'abc'})
    frames[2]['quotes']['a'].close = frames[2]['quotes']['b'].close = 9.42
    frames[2]['independent'] = {'a', 'c'}
    frames[3]['independent'] = {'b'}
    args = frames, [15]*6, [90]*6, [0, 0, .06, .06, 0, 0]
    original = deepcopy(frames)
    report = forward(*args)
    assert frames == original and report == forward(*args, verify_ledger=False)
    assert report['daily_events'][2] == [dict(code='a', action='卖出', reason='个股独立风险')]
    assert report['daily_events'][3] == [dict(code='b', action='卖出', reason='个股独立风险')]
    assert [t['exit_reason'] for t in report['trades']] == ['个股独立风险']*2
    assert [h['code'] for h in report['holdings']] == ['c']
    frames[2]['independent'].clear()
    with pytest.raises(ValueError, match='卖出规则'):
        verify(report, *args)


def test_empty_set_disables_only_loss_exit_and_missing_key_keeps_old_rule():
    frames = _data(5, {0:'ab'})
    frames[2]['quotes']['a'].close = frames[2]['quotes']['b'].close = 9.2
    frames[2]['independent'] = set()
    report = forward(frames, [10]*5, [90, 90, 15, 90, 90], [0, 0, .06, .06, 0])
    assert report['daily_events'][2] == [dict(code='a', action='卖出', reason='主动降仓')]
    assert report['daily_events'][3] == [dict(code='b', action='卖出', reason='亏损退出')]


def test_independent_cannot_override_maturity_or_disabled_stop():
    frames = _data(8, {0:'a'})
    for t in (4, 5):
        frames[t]['independent'] = {'a'}
        frames[t]['quotes']['a'].close = 9.2
    report = forward(frames, [5]*8, [90]*8, [0]*5+[.06]*3)
    assert not report['daily_events'][4]
    assert report['daily_events'][5] == [dict(code='a', action='卖出', reason='到期')]
    assert report['trades'][0]['exit_reason'] == '到期'


def test_independent_requires_fresh_close_and_never_revokes_pending_sale():
    frames = _data(8, {0:'a'})
    for t, frame in enumerate(frames):
        frame['independent'] = {'a'} if t in (3, 4) else set()
    frames[2]['quotes']['a'].close = 9.2
    frames[3]['quotes']['a'].volume = 0
    frames[5]['quotes']['a'].close = 9.
    frames[6]['quotes']['a'].volume = 0
    report = forward(frames, [15]*8, [90]*8, [.06]*8)
    assert not report['daily_events'][3]
    trade, = report['trades']
    assert trade['trigger_day'] == frames[4]['day'] and trade['exit_reason'] == '个股独立风险'
    assert trade['sell'] == frames[7]['day'] and trade['delayed'] == 2
    short = forward(frames[:7], [15]*7, [90]*7, [.06]*7)
    assert short['rebalance'][0]['reason'] == '个股独立风险'
    assert short['curve'] == report['curve'][:7]


@pytest.mark.parametrize('invalid', [None, 'a', ['a']])
def test_invalid_independent_set_cannot_enable_unrestricted_stop(invalid):
    frames = _data(1)
    frames[0]['independent'] = invalid
    with pytest.raises(ValueError, match='名单'):
        forward(frames, [5], [90], [.06], verify_ledger=False)


def test_entry_only_blocks_new_orders_but_keeps_independent_and_maturity_exits():
    frames = _data(8, {0:'abc', 2:'de', 3:'fg'})
    for f in frames:
        f.update(entry_only=True, independent={'a'})
    frames[2]['quotes']['a'].close = frames[2]['quotes']['b'].close = 9.2
    args = frames, [5]*8, [90, 90]+[0]*6, [.06]*8
    report = forward(*args)
    assert report == forward(*args, verify_ledger=False)
    assert not any(report['daily_orders'][2:])
    assert report['daily_events'][2] == [dict(code='a', action='卖出', reason='个股独立风险')]
    assert report['curve'][3]['positions'] == 2
    assert [(e['code'], e['reason']) for e in report['daily_events'][5]] == [('b', '到期'), ('c', '到期')]
    frames[2]['entry_only'] = False
    with pytest.raises(ValueError, match='卖出规则'):
        verify(report, *args)


def test_entry_only_caps_new_orders_net_of_existing_positions():
    frames = _data(5, {0:'a', 2:'bcde'})
    frames[2]['entry_only'] = True
    report = forward(frames, [15]*5, [90, 90, 30, 90, 90], [0]*5)
    point = report['curve'][2]
    frozen = sum(o['amount'] for o in report['daily_orders'][2])
    assert 0 < frozen <= point['cash']-.7*100000*point['nav']+1e-6
    assert not any(report['daily_events'])


def test_entry_only_does_not_cancel_previous_active_reduction():
    frames = _data(5, {0:'a'})
    frames[3]['quotes']['a'].volume = 0
    periods, targets, stops = [10]*5, [90, 90, 0, 0, 90], [0]*5
    original = forward(frames, periods, targets, stops)
    for t, frame in enumerate(frames):
        frame['entry_only'] = t >= 3
    assert forward(frames, periods, targets, stops) == original
    trade, = original['trades']
    assert trade['exit_reason'] == '主动降仓' and trade['delayed'] == 1


def test_budget_optional_and_no_cut_matches_old_account():
    frames = _data(20, {0:'abc', 6:'de', 16:'fg'})
    args = [10]*20, [90]*20, [0]*20
    prior = forward(frames, *args)
    assert 'budgets' not in prior
    frames[4]['budget'] = (18., 1.5, .08, .7)
    current = forward(frames, *args)
    budgets = current.pop('budgets')
    assert len(budgets) == 20 and not any(b['cut'] for b in budgets)
    assert current == prior


def test_cut_uses_current_nav_including_fees_floors_target_and_resets_missing_day():
    frames = _data(5, {0:'a', 1:'b', 2:'c'})
    # 首笔 14000 元，买入费 17.50 元恰触发当日预算。
    frames[1]['budget'] = (18., 1.5, 17.5/100000, .7)
    args = [10]*5, [90]*5, [0]*5
    report = forward(frames, *args)
    assert report == forward(frames, *args, verify_ledger=False)
    cut, restored = report['budgets'][1:3]
    assert cut['cut'] and cut['target'] == 63
    assert cut['stock'] == pytest.approx(12.6) and cut['risk'] == pytest.approx(1.05)
    assert cut['dd'] == pytest.approx(-17.5/100000)
    assert not restored['cut'] and (restored['target'], restored['stock'], restored['risk']) == (90, 18, 1.5)
    assert report['daily_orders'][1][0]['amount'] == 10498.16
    assert report['daily_orders'][2][0]['amount'] > 14000


def test_budget_can_raise_stock_cap_and_volatility_still_limits_new_order():
    frames = _data(3, {0:'ab'})
    frames[0]['budget'] = (22.5, 3., .08, .7)
    frames[0]['quotes']['b'].returns = (-8., 8.)*10
    orders = forward(frames, [15]*3, [90]*3, [0]*3)['daily_orders'][0]
    assert orders[0] == dict(code='a', amount=22500.)
    assert 16000 < orders[1]['amount'] < 17000


def test_rolling_high_rolls_out_after_twenty_closes_including_today():
    frames = _data(25, {0:'a'})
    frames[2]['quotes']['a'].close = 10.9
    frames[3]['quotes']['a'].reference = 10.9
    for f in frames:
        f['budget'] = (18., 1.5, .01, .7)
    report = forward(frames, [15]*25, [89]*25, [0]*25)
    budgets = report['budgets']
    assert budgets[2]['dd'] == 0 and not budgets[2]['cut']
    assert budgets[21]['cut'] and budgets[21]['target'] == 62
    assert not budgets[22]['cut'] and budgets[22]['target'] == 89
    assert budgets[22]['dd'] > report['curve'][22]['dd']


def test_entry_only_keeps_existing_positions_despite_budget_cut():
    frames = _data(4, {0:'abc', 1:'de'})
    frames[1]['budget'] = (18., 1.5, .0001, .3)
    args = [10]*4, [90]*4, [0]*4
    active = forward(frames, *args)
    frames[1]['entry_only'] = True
    passive = forward(frames, *args)
    assert active['budgets'][1] == passive['budgets'][1]
    assert active['daily_events'][1] and not passive['daily_events'][1]
    assert not passive['daily_orders'][1] and passive['summary']['pending'] == 3


@pytest.mark.parametrize('field', ['dd', 'target', 'stock', 'risk', 'cut'])
def test_verify_detects_budget_tampering(field):
    frames = _data(3, {0:'a'})
    frames[1]['budget'] = (18., 1.5, .08, .7)
    args = frames, [10]*3, [90]*3, [0]*3
    report = forward(*args)
    report['budgets'][1][field] += 1
    with pytest.raises(ValueError, match='预算'):
        verify(report, *args)


@pytest.mark.parametrize('budget', [(18, 1.5), (101, 1.5, .1, .7), (18, -1, .1, .7),
                                    (18, 1.5, -.1, .7), (18, 1.5, .1, 1.1)])
def test_reject_malformed_budget(budget):
    frames = _data(1)
    frames[0]['budget'] = budget
    with pytest.raises(ValueError, match='预算'):
        forward(frames, [5], [90], [0], verify_ledger=False)
