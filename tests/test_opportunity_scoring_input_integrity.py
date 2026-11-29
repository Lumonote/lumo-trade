"""评分输入口径:亏损 PE、缺失增长率及市值单位不能产生虚假的奖励/惩罚。"""
import math

import pandas as pd
import pytest

from analysis.opportunity_scorer import OpportunityScorer


@pytest.fixture
def scorer():
    # 纯计算方法不需要构造抓取器或加载用户设置。
    return OpportunityScorer.__new__(OpportunityScorer)


@pytest.mark.parametrize("pe", [-10.0, "亏损(-10.0)"])
@pytest.mark.parametrize("market_cap", [None, 40.0, 100.0])
def test_loss_pe_never_receives_cheap_valuation_bonus(scorer, pe, market_cap):
    data = {"pe_ratio": pe}
    if market_cap is not None:
        data["total_market_cap"] = market_cap
    score, detail = scorer._score_fundamental("000001", data)
    assert score == 30.0
    assert detail["signals"] == ["⚠️ 业绩亏损"]


@pytest.mark.parametrize("pe,expected", [(0.0, 50.0), (10.0, 70.0), (20.0, 60.0), (60.0, 30.0)])
def test_positive_pe_bands_and_zero_sentinel(scorer, pe, expected):
    assert scorer._score_fundamental("000001", {"pe_ratio": pe})[0] == expected


@pytest.mark.parametrize("missing", [None, float("nan"), float("inf"), -float("inf")])
def test_missing_growth_is_neutral(scorer, missing):
    data = {"pe_ratio": None, "revenue_yoy": missing, "net_profit_yoy": missing}
    assert scorer._score_fundamental("000001", data)[0] == 50.0


@pytest.mark.parametrize("cap_yi", [10.0, 30.0, 100.0, 300.0, 600.0])
def test_nested_and_flat_circulation_caps_have_identical_scores(scorer, cap_yi):
    flat = {"circulation_market_cap": cap_yi}
    nested = {"financial_indicators": {"circulation_market_cap": cap_yi * 1e8}}
    history = pd.DataFrame({"amount": [1e8] * 20, "turnover_rate": [3.0] * 20})
    flat_score, flat_detail = scorer._score_liquidity("000001", history, flat)
    nested_score, nested_detail = scorer._score_liquidity("000001", history, nested)
    assert nested_score == flat_score
    assert nested_detail == flat_detail
    assert math.isfinite(nested_detail["circulation_market_cap"])


@pytest.mark.parametrize('amount_yuan,expected_wan,expected_score',
                         [(500000., 50., 25.), (1000000., 100., 25.),
                          (100000000., 10000., 70.)])
def test_liquidity_converts_explicit_units_without_magnitude_guessing(
        scorer, amount_yuan, expected_wan, expected_score):
    scores = []
    for unit, divisor in [('CNY', 1.), ('元', 1.), ('千元', 1000.), ('万元', 10000.)]:
        history = pd.DataFrame({'amount': [amount_yuan / divisor] * 20})
        history.attrs['amount_unit'] = unit
        score, detail = scorer._score_liquidity('000001', history)
        assert detail['avg_amount_20d_wan'] == expected_wan
        assert detail['amount_data_available'] is True
        scores.append(score)
    assert scores == [expected_score] * 4


def test_liquidity_canonical_amount_defaults_to_yuan(scorer):
    score, details = scorer._score_liquidity('000001', pd.DataFrame({'amount': [500000.] * 20}))
    assert score == 25.
    assert details['avg_amount_20d_wan'] == 50.
    assert details['liquidity_level'] == '极差'


@pytest.mark.parametrize('unit,values', [('unknown', [500000.] * 20),
                                       ('CNY', [500000.] * 19 + [float('nan')]),
                                       ('CNY', [500000.] * 19 + [float('inf')]),
                                       ('CNY', [500000.] * 19 + [-1.])])
def test_unknown_amount_unit_or_incomplete_window_is_missing(scorer, unit, values):
    history = pd.DataFrame({'amount': values})
    history.attrs['amount_unit'] = unit
    score, details = scorer._score_liquidity('000001', history)
    assert score == 50.
    assert details['amount_data_available'] is False
    assert 'error' in details
