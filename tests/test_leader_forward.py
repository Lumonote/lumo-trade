"""合成行情复核逐日延持、趋势卖单与换季参数冻结。"""
from datetime import date, timedelta

import pytest

from analysis.screener_portfolio import Quote
from scripts.leader_forward import forward, verify
from scripts.regime_forward import forward as baseline


def _frames(prices, *, split=None):
    days = [date(2024, 12, 31)]
    days.extend(d for i in range(56) if (d := date(2025, 1, 2)+timedelta(days=i)).weekday() < 5)
    frames, changes = [], [0.]*20
    for t, px in enumerate(prices):
        ref = prices[t-1] if t else px
        if t == split:
            ref /= 2
        changes.append((px/ref-1)*100)
        quote = Quote('样本', px, changes[-1], ref, ref*1.1, ref*.9, 100, 0, True, open=px-.1,
                      volume=100, returns=tuple(changes[-20:]))
        frames.append(dict(day=days[t].isoformat(), regime='neutral', index=100, available=[True],
                           quotes={'a': quote}, signals=[{'a':'入选'} if not t else {}]))
    return frames


def _schedule(frames, extension=5, trail=0):
    # 季末信号在下一季成交，后续信号的周期及规则完全不同。
    tail = len(frames)-1
    return [5]+[15]*tail, [extension]+[0]*tail, [trail]+[0]*tail


@pytest.mark.parametrize('period', [5, 10, 15])
@pytest.mark.parametrize('cost', [.2, .5])
def test_zero_rules_preserve_original_ledger(period, cost):
    frames = _frames([10, 10]+[10.5]*21)
    n = len(frames)
    result = forward(frames, [period]*n, [0]*n, [0]*n, cost=cost)
    assert result == forward(frames, [period]*n, [0]*n, [0]*n, cost=cost, verify_ledger=False)
    assert result.pop('daily_events')[period] == [dict(code='a', action='卖出', reason='到期')]
    trade, = result['trades']
    assert trade.pop('extended') == 0 and trade.pop('base_period') == period
    assert result == baseline(frames, [period]*n, [90]*n, cost=cost)


@pytest.mark.parametrize('cap', [5, 10, 15])
def test_each_extension_is_one_day_and_signal_day_cap_survives_rollover(cap):
    frames = _frames([10, 10, 10.5, 10.7]+[5.4]*20, split=4)
    result = forward(frames, *_schedule(frames, cap))
    trade, = result['trades']
    assert trade['extended'] == cap and trade['base_period'] == 5
    assert trade['signal'] == '2024-12-31' and trade['buy'] == '2025-01-02'
    assert trade['sell'] == frames[6+cap]['day'] and trade['delayed'] == 0
    assert trade['pnl'] == pytest.approx(trade['qty']*.8-trade['fees'])
    assert [t for t, rows in enumerate(result['daily_events']) if rows and rows[0]['action'] == '延持'] == list(range(5, 5+cap))
    partial = forward(frames[:6], *_schedule(frames[:6], cap))
    assert partial['curve'] == result['curve'][:6] and not partial['rebalance']


@pytest.mark.parametrize('reason', ['fees', 'suspended', 'limit', 'history', 'below'])
def test_extension_requires_sellable_profitable_close_and_mean(reason):
    prices = [10, 10]+[10.01 if reason == 'fees' else 10.8]*7
    if reason == 'below':
        prices[5] = 10.1
    frames = _frames(prices)
    q = frames[5]['quotes']['a']
    if reason == 'suspended':
        q.volume = 0
    if reason == 'limit':
        q.lower = q.close
    if reason == 'history':
        q.returns = ()
    result = forward(frames, *_schedule(frames))
    assert result['trades'][0]['extended'] == 0
    assert result['trades'][0]['sell'] == frames[6]['day']


def test_trailing_exit_precedes_extension_and_cannot_be_revoked():
    frames = _frames([10, 10, 11, 11.5, 11.6, 10.8, 9.72, 9.72, 10.3, 10.5])
    frames[7]['quotes']['a'].volume = 0
    result = forward(frames, *_schedule(frames, trail=.05))
    trade, = result['trades']
    assert trade['exit_reason'] == '趋势回撤' and trade['trigger_day'] == frames[5]['day']
    assert trade['extended'] == 0 and trade['delayed'] == 2 and trade['sell'] == frames[8]['day']
    assert result['daily_events'][5] == [dict(code='a', action='卖出', reason='趋势回撤')]
    assert not any(result['daily_events'][6:])
    partial = forward(frames[:8], *_schedule(frames[:8], trail=.05))
    assert partial['rebalance'][0]['trigger_day'] == trade['trigger_day']
    assert partial['rebalance'][0]['price_type'] == 'close'


@pytest.mark.parametrize('high,low', [(10.49, 9.7), (10.5, 9.975)])
def test_unarmed_or_exact_drawdown_never_triggers(high, low):
    frames = _frames([10, 10, high, low, 10., 10., 10., 10.])
    report = forward(frames, *_schedule(frames, 0, .05))
    assert report['trades'][0]['exit_reason'] == '到期'


def test_trailing_exit_after_extension_and_fresh_review_daily():
    frames = _frames([10, 10, 10.9, 11, 11.1, 11.2, 10.4, 10.2, 10.3])
    report = forward(frames, *_schedule(frames, 5, .05))
    trade, = report['trades']
    assert trade['extended'] == 1 and trade['trigger_day'] == frames[6]['day']
    assert trade['sell'] == frames[7]['day'] and trade['delayed'] == 0


@pytest.mark.parametrize('field', ['extended', 'base_period', 'fees', 'cash', 'events', 'orders'])
def test_audit_rejects_changed_evidence(field):
    frames = _frames([10, 10]+[10.5]*12)
    params = _schedule(frames)
    report = forward(frames, *params)
    if field == 'cash':
        report['curve'][4]['cash'] += 5
    elif field == 'events':
        report['daily_events'][5].clear()
    elif field == 'orders':
        report['daily_orders'][0].clear()
    else:
        report['trades'][0][field] += 1
    with pytest.raises(ValueError):
        verify(report, frames, *params)


@pytest.mark.parametrize('period,extension,trail', [(6, 5, 0), (5, 1, 0), (10, 0, .04), (10, 0, True)])
def test_invalid_schedule(period, extension, trail):
    with pytest.raises(ValueError):
        forward(_frames([10]), [period], [extension], [trail])


def test_min_gain_requires_net_profit_after_both_fees_and_is_rechecked_daily():
    frames = _frames([10, 10, 10.7, 11., 11.01, 11.04, 11.03]+[11.04]*7)
    params = _schedule(frames)
    previous = forward(frames, *params)
    assert previous == forward(frames, *params, min_gain=0.)
    assert previous['trades'][0]['extended'] == 5
    report = forward(frames, *params, min_gain=.10)
    assert report == forward(frames, *params, min_gain=.10, verify_ledger=False)
    assert '高于 10%' in report['daily_events'][5][0]['reason']
    assert report['trades'][0]['extended'] == 1
    assert report['trades'][0]['sell'] == frames[7]['day']
    assert forward(frames, *params, cost=.5, min_gain=.10)['trades'][0]['extended'] == 0
    with pytest.raises(ValueError, match='延持'):
        verify(previous, frames, *params, min_gain=.10)


def test_exact_ten_percent_net_gain_does_not_extend():
    # 买入 1400 股含费 14017.50 元。按当日收盘估卖扣 27.03 元后恰得 15419.25 元。
    px = (15419.25+27.03)/1400
    frames = _frames([10, 10, 10.5, 11., 11., px, px, 11.])
    trade, = forward(frames, *_schedule(frames), min_gain=.10)['trades']
    assert trade['net'] == .10 and trade['extended'] == 0


@pytest.mark.parametrize('threshold', [-.1, True, float('nan'), float('inf')])
def test_min_gain_rejects_invalid_thresholds(threshold):
    frames = _frames([10])
    with pytest.raises(ValueError):
        forward(frames, *_schedule(frames), min_gain=threshold)
