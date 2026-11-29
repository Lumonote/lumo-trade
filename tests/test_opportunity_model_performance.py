"""Static model descriptions are not measured backtest results."""
import numpy as np
import pandas as pd
import pytest

from analysis.technical_analysis import QuantitativeModels
from scripts.html_report_generator import LumoHTMLReportGenerator


def test_model_metadata_does_not_claim_unmeasured_win_rates():
    close = pd.Series(100 + np.sin(np.arange(80) / 3))
    bars = pd.DataFrame({"open": close, "high": close + 1, "low": close - 1,
                         "close": close, "volume": 100000.0})
    model = QuantitativeModels(bars)
    model.run_all_models_optimized()
    assert len(model.models_performance) == 30
    assert all(row["胜率"] == "未回测" for row in model.models_performance.values())
    # Even archived metadata must not manufacture a high-win-rate label.
    for row in model.models_performance.values():
        row["胜率"] = "85%"
    summary = model._get_model_summary()
    assert summary["高胜率模型"] == 0
    assert summary["顶级模型名称"] == []


@pytest.mark.parametrize("rate", ["80%", 80, "70%-80%"])
def test_html_recommendation_ignores_unverified_model_win_rates(rate):
    report = object.__new__(LumoHTMLReportGenerator)
    signals = {"a": "买入", "b": "买入", "c": "卖出", "d": "持有", "e": "持有"}
    baseline = report._generate_comprehensive_summary_section(
        {}, {}, {"current_signals": signals})
    asserted = report._generate_comprehensive_summary_section(
        {}, {}, {"current_signals": signals,
                 "model_summary": {"平均胜率": 80},
                 "quantitative_models": {key: {"胜率": rate} for key in signals}})
    assert "观望" in baseline
    assert asserted == baseline
    assert "适度加仓" not in asserted


def test_html_model_table_marks_legacy_win_rate_claims_as_unverified():
    report = object.__new__(LumoHTMLReportGenerator)
    signals = {"a": "买入", "b": "卖出", "c": "持有"}
    html, total = report._generate_quant_models_section(
        {key: {"胜率": "85%"} for key in signals}, signals)
    assert total == 3
    assert "85%" not in html
    assert html.count("待验证") == 3
    assert "回测胜率" in html


def test_html_still_uses_current_model_signals_for_recommendation():
    report = object.__new__(LumoHTMLReportGenerator)
    html = report._generate_comprehensive_summary_section(
        {}, {}, {"current_signals": {"a": "买入", "b": "买入"}})
    assert "适度加仓" in html
