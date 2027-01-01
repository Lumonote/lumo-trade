"""按收盘信号提前退出时保留原到期卖出时点，内置风控优先。"""
import pytest

from analysis.portfolio_execution import Expiry, run
from tests.test_portfolio_execution import FREE, frame, quote


def replay(frames, *, period=6, sell='close', policy=FREE, **kwargs):
    legs = [dict(name='研究', weight=100, period=period)]
    return run(frames, legs, policy, 100000, 0, expiry=Expiry(sell), **kwargs)


def bars():
    return [frame(i, {'a': quote()}, {'a': '测试'} if i == 0 else {}) for i in range(8)]


@pytest.mark.parametrize('kind,expected', [('open', 9.8), ('close',10.3)])
def test_callback_uses_adjusted_close_and_next_session_price(kind, expected):
    rows = bars()
    rows[2] = frame(2, {'a':quote(5.25,5)})
    rows[3] = frame(3, {'a':quote(5.10,5.25)})
    rows[4] = frame(4, {'a':quote(10.3,10.2,op=9.8)})
    seen = []

    def rule(current, code, age, ret, peak):
        assert current is rows[age+1] and code == 'a'
        seen.append(age)
        assert ret == pytest.approx(.05 if age == 1 else .02)
        assert peak == pytest.approx(.05)
        return '量能转弱' if age == 2 else ''

    result = replay(rows, sell=kind, early_exit=rule)
    assert seen == [1,2]
    trade, = result['trades']
    assert trade['trigger_day'] == rows[3]['day']
    assert trade['sell'] == rows[4]['day']
    assert trade['exit'] == expected
    assert trade['exit_reason'] == '量能转弱' and trade['delayed'] == 0
    pending = replay(rows[:4], sell=kind, early_exit=rule)
    assert not pending['trades'] and pending['curve'] == result['curve'][:4]
    order, = pending['rebalance']
    assert order['trigger_day'] == rows[3]['day'] and order['price_type'] == kind


@pytest.mark.parametrize('kind,price', [('open',9.1),('close',9.4)])
def test_delays_keep_exit_kind_and_trigger_day(kind,price):
    rows = bars()
    rows[3] = frame(3, {})
    rows[4] = frame(4, {'a':quote(9,10,op=9)})
    rows[5] = frame(5, {'a':quote(9.4,9,op=9.1)})
    r = replay(rows, sell=kind, period=3, early_exit=lambda *args:'提前退出')
    x, = r['trades']
    assert x['trigger_day'] == rows[2]['day']
    assert x['sell'] == rows[5]['day'] and x['delayed'] == 2
    assert x['exit'] == price and r['summary']['counts']['exit_blocked'] == 2
    pending = replay(rows[:5], sell=kind, period=3, early_exit=lambda *args:'提前退出')
    assert pending['rebalance'][0]['price_type'] == kind


def test_no_call_on_entry_unavailable_close_or_immediately_before_expiry():
    rows, seen = bars(), []
    rows[2] = frame(2, {'a':quote(volume=None)})

    def rule(current, code, age, ret, peak):
        seen.append(age)
        return ''

    regular = replay(rows)
    assert regular == replay(rows, early_exit=rule)
    assert seen == [2,3,4]
    assert 'trigger_day' not in regular['trades'][0]
    assert replay(rows, period=2, early_exit=rule) == replay(rows, period=2)
    assert seen == [2,3,4]


def test_original_stop_is_prioritized_and_still_uses_open():
    rows = bars()
    rows[2] = frame(2, {'a':quote(9.5)})
    rows[3] = frame(3, {'a':quote(9.8,9.5,op=9.3)})
    r = replay(rows, policy=dict(FREE,stop_loss=5), early_exit=lambda *args:pytest.fail())
    trade, = r['trades']
    assert trade['exit_reason'] == '止损' and 'trigger_day' not in trade
    assert trade['exit'] == 9.3


@pytest.mark.parametrize('reason',[1, None, False,'到期',' 到期 ','\t  '])
def test_invalid_reasons_never_become_sell_orders(reason):
    with pytest.raises(ValueError, match='提前退出'):
        replay(bars(),early_exit=lambda *args:reason)


def test_shadow_books_share_rule_for_health_assessment():
    rows = []
    for cycle in range(11):
        i = 4*cycle
        rows.extend([frame(i,{'a':quote()},{'a':'选入'}), frame(i+1,{'a':quote()}),
                     frame(i+2,{'a':quote()}),frame(i+3,{'a':quote(9.6)})])
    r = replay(rows, policy=dict(FREE,health_gate=True), early_exit=lambda *args:'提前退出')
    assert r['summary']['n'] == 10
    assert r['summary']['counts']['health_gate'] == 1
    assert r['branches'][0]['health'] == 'paused'
