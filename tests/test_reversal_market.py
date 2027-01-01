"""环境门槛只使用合成的、按交易日排列的指数序列。"""
import pytest

from analysis.reversal_market import describe_market, market_level


@pytest.mark.parametrize('regime', ['risk_off', 'halt', None, '', 'unknown'])
def test_market_block_overrides_rising_index(regime):
    assert market_level(regime, list(range(100, 121))) == 0


@pytest.mark.parametrize('missing', [0, -1, None, True, '90', float('nan'), float('inf')])
def test_market_rejects_missing_or_invalid_observations(missing):
    for i in (0, 7, 20):
        prices = list(range(100, 121))
        prices[i] = missing
        assert market_level('recovery', prices) == 0


def test_market_window_includes_today_and_ignores_earlier_history():
    prices = list(range(100, 121))
    assert market_level('risk_on', prices[:-1]) == 0
    assert market_level('risk_on', [None] + prices) == 2
    assert market_level('neutral', prices) == 2
    assert market_level('neutral', [101.3] * 21) == 1
    assert market_level('neutral', prices[::-1]) == 0


def test_strict_requires_both_moving_averages_to_rise():
    prices = [100] * 20 + [101]
    assert market_level('neutral', prices) == 2
    for i in (-21, -6):
        flat = prices.copy()
        flat[i] = 101
        assert market_level('risk_on', flat) == 1
        flat[i] = 102
        assert market_level('risk_on', flat) == 1


def test_recovery_can_pass_early_but_never_passes_strict():
    prices = [120] * 15 + list(range(90, 96))
    assert market_level('neutral', prices) == 0
    assert market_level('recovery', prices) == 1
    assert market_level('recovery', list(range(100, 121))) == 1
    assert market_level('recovery', [100] * 21) == 1
    prices[-6] = prices[-1]
    assert market_level('recovery', prices) == 0
    assert '未使用宏观统计数据' in describe_market()
