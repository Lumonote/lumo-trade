"""四种时点核对，全部使用内存行情。"""
import datetime as dt
import json

import pytest

from analysis.portfolio_execution import Expiry, run
from analysis.screener_portfolio import Quote
from scripts.reversal_validation import validate_timing


def _fixture(kind='close', length=10, sell='close', offset=5):
    frames = []
    for i in range(length):
        px = 10+i*.1
        q = Quote('样本', px, 1, px-.1, px+1, px-1, 100, 1, True,
                  open=px-.05, volume=0 if i == 6 else 1000)
        frames.append(dict(day=(dt.date(2025, 12, 28)+dt.timedelta(days=i)).isoformat(),
                           quotes={'a':q}, signals=[{'a':'命中'} if not i else {}],
                           available=[True], index=100, regime='neutral'))
    report = run(frames, [dict(name='强势反转', weight=100, period=5)],
                 dict(price_type=kind, max_positions=5), 100000, .2, expiry=Expiry(sell, offset-5))
    return report, frames


@pytest.mark.parametrize('buy', ['open', 'close'])
@pytest.mark.parametrize('sell', ['open', 'close'])
@pytest.mark.parametrize('offset', [5, 6])
def test_four_timings(buy, sell, offset):
    report, frames = _fixture(buy, sell=sell, offset=offset)
    trade = report['trades'][0]
    parsed = validate_timing(report, frames, 100000, buy, sell, offset)
    assert parsed['passed'] and parsed['total']['n'] == 1
    assert parsed['annual'][0]['n'] == 0 and parsed['annual'][1]['n'] == 1
    assert parsed['blocked_exit_days'] == int(offset == 5)
    json.dumps(parsed, allow_nan=False)
    setattr(frames[7]['quotes']['a'], sell, trade['exit']+.1)
    with pytest.raises(ValueError, match='卖出时点价格'):
        validate_timing(report, frames, 100000, buy, sell, offset)


@pytest.mark.parametrize('length', [7, 10])
def test_delay_or_remaining_requires_blocked_day(length):
    report, frames = _fixture(length=length)
    assert validate_timing(report, frames, 100000, 'close', 'close', 5)['blocked_exit_days'] == 1
    frames[6]['quotes']['a'].volume = 1000
    with pytest.raises(ValueError, match='延迟或留仓'):
        validate_timing(report, frames, 100000, 'close', 'close', 5)


def test_wrong_signal_price_limit_or_offset():
    report, frames = _fixture()
    with pytest.raises(ValueError, match='实际到期日'):
        validate_timing(report, frames, 100000, 'close', 'close', 6)
    with pytest.raises(ValueError, match='买入时点价格'):
        validate_timing(report, frames, 100000, 'open', 'close', 5)
    frames[1]['quotes']['a'].upper = frames[1]['quotes']['a'].close
    with pytest.raises(ValueError, match='涨停'):
        validate_timing(report, frames, 100000, 'close', 'close', 5)
    frames[0]['signals'][0].clear()
    with pytest.raises(ValueError, match='前一日买入信号'):
        validate_timing(report, frames, 100000, 'close', 'close', 5)


@pytest.mark.parametrize('kind,extra', [('low',0), ('open',-1), ('close',True), ('open',2)])
def test_expiry_rejects_invalid_rules(kind, extra):
    with pytest.raises(ValueError):
        Expiry(kind, extra)


def test_timing_can_change_exit_without_moving_day(tmp_path):
    from scripts.reversal_timing import evaluate, export, matched
    _, frames = _fixture()
    frames[6]['quotes']['a'].volume = 1000
    cases = [evaluate(frames, f'第{n}日', n) for n in (5, 6)]
    for case in cases:
        assert [r['n'] for r in matched(case['rows'])] == [1] * 4
        for r in case['rows']:
            trade = r['report']['trades'][0]
            day = frames[1+case['offset']]
            assert trade['sell'] == day['day']
            assert trade['exit'] == getattr(day['quotes']['a'], r['sell'])
            assert trade['delayed'] == 0
    export(tmp_path, cases)
    assert (tmp_path/'四组时点对比.html').is_file()
    assert len((tmp_path/'逐笔平仓.csv').read_text().splitlines()) == 9
