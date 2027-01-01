"""独立复核提前退出信号、可成交日和留仓委托。"""
import datetime as dt

import pytest

from analysis.portfolio_execution import Expiry, run
from analysis.screener_portfolio import Quote
from scripts.reversal_validation import validate_horizon, validate_walkforward


def _rule(frame, code, age, ret, peak):
    return '回落' if age == 2 else ''


def _fixture(rule=_rule, *, buy='open', sell='close', days=9, blocked=False, period=6):
    frames = []
    for i in range(days):
        day = dt.date(2025, 12, 28) + dt.timedelta(days=i)
        # D 日开盘价 10，收盘价 10.8。次日参考价减半，随后收盘毛收益为 8% 和 6%。
        ref, op, close = [(10, 10, 10), (10, 10, 10.8), (5.4, 5.35, 5.4),
                          (5.4, 5.3, 5.3)][i] if i < 4 else (5.3, 5.2, 5.3)
        if blocked and i == 4:
            op = close = ref*.9
        q = Quote('样本', close, 1, ref, ref*1.1, ref*.9, 100, 5, True, open=op,
                  volume=0 if blocked and i == 5 else 1000)
        frames.append(dict(day=day.isoformat(), index=100, regime='neutral', quotes={'a': q},
                           signals=[{'a': '反转'} if i == 0 else {}], available=[True]))
    report = run(frames, [dict(name='强势反转', period=period, weight=100)],
                 dict(price_type=buy, max_positions=5), 100000, .2, expiry=Expiry(sell), early_exit=rule)
    return report, frames


def _audit(report, frames, rule=_rule, *, buy='open', sell='close', period=6):
    return validate_walkforward(report, frames, 100000, buy, sell, period, rule)


@pytest.mark.parametrize('sell', ['open', 'close'])
@pytest.mark.parametrize('buy', ['open', 'close'])
@pytest.mark.parametrize('blocked', [False, True])
def test_first_session_after_signal_or_first_unblocked_trade(buy, sell, blocked):
    report, frames = _fixture(buy=buy, sell=sell, blocked=blocked)
    audit = _audit(report, frames, buy=buy, sell=sell)
    trade, = report['trades']
    delay = 2 if blocked else 0
    assert trade['trigger_day'] == frames[3]['day']
    assert trade['sell'] == frames[4+delay]['day']
    assert trade['delayed'] == audit['blocked_exit_days'] == delay
    assert audit['total']['n'] == 1 and audit['total']['pending'] == 0
    assert audit['annual'][0]['n'] == audit['quarterly'][0]['n'] == 0
    assert audit['annual'][1]['n'] == audit['quarterly'][1]['n'] == 1
    with pytest.raises(ValueError, match='固定持有'):
        validate_horizon(report, frames, 100000, buy, sell, 6)
    if blocked:
        frames[5]['quotes']['a'].volume = 1
        with pytest.raises(ValueError, match='延迟或留仓'):
            _audit(report, frames, buy=buy, sell=sell)


def test_adjusted_gross_return_and_peak_at_first_eligible_close():
    report, frames = _fixture()

    def check(frame, code, age, ret, peak):
        assert code == 'a' and age in (1, 2) and frame is frames[1+age]
        assert ret == pytest.approx(.08 if age == 1 else .06)
        assert peak == pytest.approx(.08)
        return ' 回落 ' if ret < peak-.01 else ''

    assert _audit(report, frames, check)['passed']


@pytest.mark.parametrize('period', [2, 6, 10])
def test_no_trigger_matches_fixed_horizon_and_skips_missing_close(period):
    report, frames = _fixture(None, blocked=True, period=period, days=13)

    def empty(frame, code, age, ret, peak):
        assert 1 <= age < period-1 and frame['quotes'][code].volume > 0
        return ''

    fixed = validate_horizon(report, frames, 100000, 'open', 'close', period)
    assert _audit(report, frames, empty, period=period) == _audit(report, frames, None, period=period) == fixed


@pytest.mark.parametrize('field,bad', [('exit_reason', '其他'), ('delayed', 1),
                                       ('trigger_day', '2025-12-30'), ('sell', '2025-12-31')])
def test_reject_mismatched_trade_evidence(field, bad):
    report, frames = _fixture()
    report['trades'][0][field] = bad
    with pytest.raises(ValueError):
        _audit(report, frames)


def test_reject_missed_or_spurious_trigger():
    with pytest.raises(ValueError, match='延迟或留仓'):
        _audit(*_fixture(None))
    with pytest.raises(ValueError, match='早于'):
        _audit(*_fixture(), rule=lambda *_: '')


@pytest.mark.parametrize('days', [4, 5, 6])
def test_pending_exit_at_end_or_after_block(days):
    report, frames = _fixture(days=days, blocked=True)
    audit = _audit(report, frames)
    assert audit['total']['pending'] == 1 and audit['total']['n'] == 0
    assert audit['blocked_exit_days'] == days-4
    order, = report['rebalance']
    assert order['trigger_day'] == frames[3]['day']
    order['price_type'] = 'open'
    with pytest.raises(ValueError, match='期末卖出委托'):
        _audit(report, frames)
    report['rebalance'].clear()
    with pytest.raises(ValueError, match='遗漏'):
        _audit(report, frames)


@pytest.mark.parametrize('field', ['cash', 'positions'])
def test_daily_cash_and_position_reconciliation(field):
    report, frames = _fixture()
    report['curve'][2][field] += 1
    with pytest.raises(ValueError, match='现金|持仓'):
        _audit(report, frames)
