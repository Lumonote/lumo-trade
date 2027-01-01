"""用合成行情验证同日候选名单的单笔归因。"""
from copy import deepcopy
from datetime import date, timedelta

import pytest

from analysis.screener_portfolio import Quote
from scripts.reversal_candidate_audit import compare_candidates


def _quote(px=10):
    return Quote('样本', px, 0, px, px*1.1, px*.9, 100, 5, True, open=px, volume=1000)


def _pair(raw='a', filtered='a', days=12):
    before, after = [], []
    for i in range(days):
        frame = dict(day=(date(2025, 2, 3)+timedelta(days=i)).isoformat(),
                     quotes={code: _quote() for code in raw}, available=[True])
        before.append(dict(frame, signals=[dict.fromkeys(raw if i == 0 else '', '命中')]))
        after.append(dict(frame, signals=[dict.fromkeys(filtered if i == 0 else '', '保留')]))
    return before, after


@pytest.mark.parametrize('period,proceeds', [(6, 9450-16.54), (10, 8550-14.96)])
def test_close_buy_fixed_lot_fee_and_designated_expiry(period, proceeds):
    before, after = _pair()
    before[1]['quotes']['a'].open = 9.5
    before[7]['quotes']['a'].open = 10.5
    before[11]['quotes']['a'].close = 9.5
    result = compare_candidates(before, deepcopy(after), period)
    stats = result['before']
    # 含费一万元只能买入 900 股，买入佣金 6.75 元、滑点 4.50 元。
    assert stats == result['after']
    assert stats['mean'] == pytest.approx(proceeds/9011.25-1)
    assert stats['n'] == 1 and stats['wins'] == stats['win_rate'] == (period == 6)
    assert stats['blocked'] == stats['pending'] == 0


def test_common_days_separate_rankings_and_no_input_mutation():
    before, after = _pair('zfcbda', 'fcbda')
    before[7]['quotes']['z'].open = 10.5
    before[1]['signals'][0]['a'] = '过滤整天'
    original = deepcopy((before, after))
    result = compare_candidates(before, after, 6)
    assert (before, after) == original
    assert (result['before_days'], result['after_days'], result['common_days']) == (2, 1, 1)
    assert result['before']['n'] == result['after']['n'] == 5
    assert result['before']['win_rate'] == .2
    assert result['after']['win_rate'] == 0


def test_empty_and_nonoverlapping_days_have_no_closed_sample():
    empty = dict(n=0, wins=0, win_rate=None, mean=None, blocked=0, pending=0)
    assert compare_candidates([], [], 6) == dict(before=empty, after=empty, before_days=0,
                                                  after_days=0, common_days=0)
    before, after = _pair(filtered='')
    result = compare_candidates(before, after, 10)
    assert result['before_days'] == 1 and result['after_days'] == result['common_days'] == 0
    assert result['before'] == result['after'] == empty


def test_blocked_buys_never_backfill_a_rank():
    before, after = _pair('zfcbda', 'a')
    quotes = before[1]['quotes']
    quotes['z'].close = quotes['z'].upper
    quotes['f'].close = None
    quotes['c'].volume = 0
    del quotes['b']
    quotes['d'] = _quote(100)
    result = compare_candidates(before, after, 6)
    assert result['before'] == dict(n=0, wins=0, win_rate=None, mean=None, blocked=5, pending=0)
    assert result['after']['n'] == 1


@pytest.mark.parametrize('period', [6, 10])
def test_split_limit_down_suspension_and_delayed_exit(period):
    before, after = _pair(days=period+5)
    for day in before[2:]:
        day['quotes']['a'] = _quote(5)
    kind = 'open' if period == 6 else 'close'
    q = before[period+1]['quotes']['a']
    setattr(q, kind, q.lower)
    q = before[period+2]['quotes']['a']
    q.volume = 0
    q = before[period+3]['quotes']['a']
    q.reference = 5 if period == 6 else 4.5
    setattr(q, kind, 5.25)
    stats = compare_candidates(before, after, period)['after']
    assert stats['mean'] == pytest.approx((9450-16.54)/9011.25-1)
    assert stats['n'] == 1 and stats['blocked'] == stats['pending'] == 0
    cutoff = period+3
    delayed = compare_candidates(before[:cutoff], after[:cutoff], period)['before']
    assert delayed['n'] == 0 and delayed['pending'] == 1


def test_repeated_code_is_independent_and_unfinished_orders_are_pending():
    before, after = _pair(days=9)
    for i in (1, 2, 8):
        for frames in (before, after):
            frames[i]['signals'][0]['a'] = '反转'
    result = compare_candidates(before, after, 6)
    assert result['common_days'] == 4
    assert result['before']['n'] == 2
    assert result['after']['pending'] == 2


def test_reject_misaligned_dates_cross_year_quotes_and_new_signals():
    before, after = _pair()
    with pytest.raises(ValueError, match='交易日'):
        compare_candidates(before[:-1], after, 6)
    with pytest.raises(ValueError, match='交易日'):
        compare_candidates(before[1:], after[:-1], 6)
    with pytest.raises(ValueError, match='6 日或 10 日'):
        compare_candidates(before, after, 5)
    altered = deepcopy(after)
    altered[7]['quotes']['a'].open = 11
    with pytest.raises(ValueError, match='行情'):
        compare_candidates(before, altered, 6)
    after[0]['signals'][0]['b'] = '新加入'
    with pytest.raises(ValueError, match='子集'):
        compare_candidates(before, after, 6)
    before, after = _pair()
    before[-1]['day'] = after[-1]['day'] = '2026-01-02'
    with pytest.raises(ValueError, match='同年'):
        compare_candidates(before, after, 10)
