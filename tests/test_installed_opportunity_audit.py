"""Financial invariants for the offline opportunity audit, with no live data writes."""
import math

import pytest

from scripts.analyze_installed_opportunities import exit_return, next_day, ts_code, price_path, stats, latest_recommendations


def bar(open_price=100, high=101, low=99, close=100, pre_close=100):
    return {"open": open_price, "high": high, "low": low, "close": close, "pre_close": pre_close}


def test_entry_day_profit_cannot_be_sold_under_t_plus_one():
    path = [bar(high=110, low=90, close=100), bar(high=100.8, low=99.5, close=100.5)]
    assert exit_return(path, take_profit=1, stop_loss=5) == pytest.approx(0.5)


def test_both_barriers_same_day_assumes_loss_first():
    path = [bar(), bar(high=110, low=94)]
    assert exit_return(path, take_profit=1, stop_loss=5) == -5


def test_gap_loss_is_not_capped_at_the_stop_price():
    path = [bar(), bar(open_price=80, high=90, low=79, close=85)]
    assert exit_return(path, take_profit=1, stop_loss=5) == pytest.approx(-20)


def test_locked_down_bar_defers_sale_to_next_fill():
    path = [bar(), bar(open_price=90, high=90, low=90, close=90),
            bar(open_price=85, high=87, low=83, close=86, pre_close=90)]
    assert exit_return(path, take_profit=1, stop_loss=5) == pytest.approx(-15)


def test_locked_down_final_bar_is_unresolved():
    assert math.isnan(exit_return([bar(), bar(open_price=90, high=90, low=90, close=90)], 1, 5))


def test_gap_profit_uses_open_fill():
    assert exit_return([bar(), bar(open_price=104, high=106, low=103, close=105)], 1, 5) == pytest.approx(4)


def test_weekend_reports_share_one_next_entry_day():
    calendar = ["20260612", "20260615", "20260616"]
    assert {next_day(calendar, day) for day in ["2026-06-12", "2026-06-13", "2026-06-14"]} == {"20260615"}


def test_beijing_920_codes_are_not_mapped_to_shanghai():
    assert ts_code("920001") == "920001.BJ"
    assert ts_code("000001") == "000001.SZ"
    assert ts_code("600000") == "600000.SH"


def test_holding_path_never_splices_raw_and_adjusted_prices():
    calendar = ["20260615", "20260616"]
    raw = {("600000.SH", calendar[0]): bar()}
    cache = {("600000.SH", day): bar(50, 51, 49, 50, 50) for day in calendar}
    path, source = price_path("600000", calendar[0], 2, calendar, "2026-06-16",
                              [("raw", raw), ("cache", cache)])
    assert source == "cache"
    assert exit_return(path, 10, 10) == pytest.approx(0)


def test_two_incomplete_sources_do_not_make_a_complete_trade():
    calendar = ["20260615", "20260616"]
    raw = {("600000.SH", calendar[0]): bar()}
    cache = {("600000.SH", calendar[1]): bar(50, 51, 49, 50, 50)}
    assert price_path("600000", calendar[0], 2, calendar, "2026-06-16",
                      [("raw", raw), ("cache", cache)]) == (None, None)


def test_holding_path_rejects_future_and_nonfinite_prices():
    calendar = ["20260615", "20260616"]
    raw = {("600000.SH", day): bar() for day in calendar}
    assert price_path("600000", calendar[0], 2, calendar, "2026-06-15", [("raw", raw)]) == (None, None)
    raw[("600000.SH", calendar[1])]["close"] = float("inf")
    assert price_path("600000", calendar[0], 2, calendar, "2026-06-16", [("raw", raw)]) == (None, None)
    assert math.isnan(exit_return([bar(), raw[("600000.SH", calendar[1])]], 10, 10))


def test_audit_statistics_do_not_count_nonfinite_returns_as_wins():
    import pandas as pd
    frame = pd.DataFrame({"entry_date": ["20260615"] * 3, "return": [1, float("inf"), float("nan")]})
    result = stats(frame, "return")
    assert result["n"] == 1
    assert result["mean_pct"] == 1


def test_latest_report_replaces_whole_entry_decision_before_returns_are_known():
    import pandas as pd
    frame = pd.DataFrame([
        {"report_date": "2026-06-12", "entry_date": "20260615", "code": "600000", "return_5d": 20},
        {"report_date": "2026-06-14", "entry_date": "20260615", "code": "600001", "return_5d": None},
        {"report_date": "2026-06-15", "entry_date": "20260616", "code": "600002", "return_5d": 2},
    ])
    result = latest_recommendations(frame)
    assert result.code.tolist() == ["600001", "600002"]
    assert pd.isna(result.iloc[0].return_5d)
