"""A股股债收益率模型的单位、交叉、时间范围和缺口边界。"""
import datetime as dt
import json
import random

import pytest

from analysis.market_return_cost import build_return_cost


def sample(spreads, *, start="2025-01-01", bond=2, price=1000):
    dates = [(dt.date.fromisoformat(start) + dt.timedelta(days=i)).isoformat() for i in range(len(spreads))]
    prices = [{"date": day, "value": price} for day in dates]
    valuations = [{"date": day, "pe_ttm": 100 / (value + bond)} for day, value in zip(dates, spreads)]
    bonds = [{"date": day, "value": bond} for day in dates]
    return dates, prices, valuations, bonds


def test_same_day_units_and_reference_identity():
    dates, prices, pe, bonds = sample([2, 3])
    report = build_return_cost(prices, pe, bonds, dates[-1])
    assert report["available"] and report["observations"] == 2
    latest = report["latest"]
    assert latest["earnings_yield"] == 5
    assert latest["cn10y"] == 2
    assert latest["spread"] == 3
    assert latest["earnings_proxy"] == 50
    assert latest["reference_price"] == 2500
    assert latest["reference_price"] / latest["price"] == pytest.approx(latest["earnings_yield"] / latest["cn10y"])
    assert latest["history_samples"] == 1 and latest["spread_percentile"] is None
    assert report["comparison_date"] == dates[-1] and report["lag_sessions"] == 0


def test_crossings_wait_through_zero_plateau_and_do_not_repeat():
    dates, prices, pe, bonds = sample([0, 0, -1, 0, 0, 1, 0, 1, 0, -1])
    report = build_return_cost(prices, pe, bonds, dates[-1])
    assert [(event["date"], event["previous_date"], event["direction"]) for event in report["events"]] == [
        (dates[5], dates[2], "up"), (dates[9], dates[7], "down")]
    assert report["events"][0]["previous_spread"] == -1
    assert report["events"][0]["spread"] == 1


def test_missing_session_breaks_curve_and_crossing_and_stale_latest_keeps_date():
    dates, prices, pe, bonds = sample([-1, 0, 1, 1])
    report = build_return_cost(prices, [pe[0], pe[2]], bonds, dates[-1], sessions=dates)
    assert not report["events"]
    assert len(report["rows"]) == 4 and report["observations"] == 2
    assert report["rows"][1]["spread"] is None and report["rows"][1]["earnings_yield"] is None
    assert report["rows"][1]["cn10y"] == 2
    assert report["latest_date"] == dates[2] and report["lag_sessions"] == 1


def test_weekend_is_not_a_missing_market_session():
    dates, prices, pe, bonds = sample([-1, 1], start="2026-11-27")
    for records in (prices, pe, bonds):
        records[1]["date"] = "2026-11-30"
    report = build_return_cost(prices, pe, bonds, "2026-11-30", sessions=["2026-11-27", "2026-11-30"])
    assert len(report["events"]) == 1 and report["events"][0]["direction"] == "up"


@pytest.mark.parametrize("value", [True, False, 0, -10, None, "--", float("nan"), float("inf")])
def test_invalid_or_nonpositive_pe_is_not_a_rate(value):
    dates, prices, pe, bonds = sample([1])
    pe[0]["pe_ttm"] = value
    report = build_return_cost(prices, pe, bonds, dates[-1])
    assert not report["available"]
    assert report["rows"][0]["earnings_yield"] is None
    assert report["latest"] is None and report["lag_sessions"] is None
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize("rate", [0, -1])
def test_zero_or_negative_bond_keeps_spread_but_no_reference_point(rate):
    dates, prices, pe, bonds = sample([1])
    bonds[0]["value"] = rate
    latest = build_return_cost(prices, pe, bonds, dates[-1])["latest"]
    assert latest["cn10y"] == rate and latest["spread"] == 3 - rate
    assert latest["reference_price"] is None


@pytest.mark.parametrize("field", ["price", "valuation", "bond"])
def test_conflicting_duplicates_fail_closed_but_identical_duplicate_is_safe(field):
    dates, prices, pe, bonds = sample([1])
    records, key = {"price": (prices, "value"), "valuation": (pe, "pe_ttm"), "bond": (bonds, "value")}[field]
    records.append(dict(records[0]))
    report = build_return_cost(prices, pe, bonds, dates[-1], sessions=dates)
    assert report["available"] and report["latest"]["reference_price"] is not None
    records.append({**records[0], key: records[0][key] + 1})
    records.append(dict(records[0]))
    report = build_return_cost(prices, pe, bonds, dates[-1], sessions=dates)
    if field == "price":
        assert report["available"] and report["latest"]["price"] is None
        assert report["latest"]["reference_price"] is None
    else:
        assert not report["available"] and report["rows"][0]["spread"] is None


def test_future_and_explicit_unknown_publications_are_excluded_but_absent_dates_are_descriptive():
    dates, prices, pe, bonds = sample([1, 1, 1, 1])
    pe[0]["published_on"] = "未知"
    bonds[1]["published_on"] = "2027-01-01"
    pe[2]["published_on"] = dates[2]
    report = build_return_cost(prices, pe, bonds, dates[2], sessions=dates)
    assert len(report["rows"]) == 3 and report["observations"] == 1
    assert report["latest_date"] == dates[2]
    assert report["rows"][0]["pe_ttm"] is None
    assert report["rows"][1]["cn10y"] is None
    assert not report["events"]


def test_foreign_calendar_rows_and_missing_price_cannot_invent_sessions():
    dates, prices, pe, bonds = sample([1, 1, 1])
    report = build_return_cost([], pe, bonds, dates[-1])
    assert not report["available"] and not report["rows"]
    report = build_return_cost([], pe, bonds, dates[-1], sessions=dates[1:])
    assert report["observations"] == 2
    assert report["latest"]["price"] is None and report["latest"]["reference_price"] is None
    assert report["start"] == dates[1]


def test_percentile_excludes_current_day_and_requires_252_previous_observations():
    dates, prices, pe, bonds = sample([1] * 252 + [2])
    report = build_return_cost(prices, pe, bonds, dates[-1])
    assert report["latest"]["history_samples"] == 252
    assert report["latest"]["spread_percentile"] == 100
    short = build_return_cost(prices, pe, bonds, dates[-2])
    assert short["latest"]["history_samples"] == 251
    assert short["latest"]["spread_percentile"] is None
    pe[-1]["pe_ttm"] = pe[0]["pe_ttm"]
    tied = build_return_cost(prices, pe, bonds, dates[-1])
    assert tied["latest"]["spread_percentile"] == 50


def test_five_year_window_excludes_older_observations_and_handles_leap_date():
    dates, prices, pe, bonds = sample([1] * 252, start="2019-02-28")
    for records in (prices, pe, bonds):
        records.insert(0, {**records[0], "date": "2019-02-27"})
        records.append({**records[-1], "date": "2024-02-29"})
    report = build_return_cost(prices, pe, bonds, "2024-02-29")
    assert report["latest"]["history_samples"] == 252
    assert report["latest"]["spread_percentile"] == 50


def test_arithmetic_nonfinite_results_never_escape_json():
    dates, prices, pe, bonds = sample([1, 1])
    pe[0]["pe_ttm"] = 5e-324
    prices[0]["value"] = 1e308
    bonds[1]["value"] = 5e-324
    report = build_return_cost(prices, pe, bonds, dates[-1])
    json.dumps(report, allow_nan=False)
    assert report["rows"][0]["earnings_yield"] is None
    assert report["rows"][0]["reference_price"] is None
    assert report["rows"][1]["reference_price"] is None


def test_research_integration_uses_selected_a_share_index_and_raw_observations():
    from analysis.market_macro import build_research

    dates, prices, pe, bonds = sample([1, 1])
    bundle = {"as_of": dates[-1], "equities": {"csi300": prices, "chinext": prices},
              "valuations": {"csi300": pe, "chinext": [{"date": day, "pe_ttm": 100} for day in dates]},
              "series": {"cn10y": bonds}}
    default = build_research(bundle)["return_cost"]
    other = build_research(bundle, equity="chinext")["return_cost"]
    assert default["equity_name"] == "沪深300" and default["latest"]["spread"] == 1
    assert other["equity_name"] == "创业板指" and other["latest"]["spread"] == -1
    bundle["series"]["cn10y"].append({"date": dates[-1], "value": True})
    report = build_research(bundle)["return_cost"]
    assert report["latest_date"] == dates[0] and report["lag_sessions"] == 1
    assert report["rows"][-1]["cn10y"] is None


def random_observations():
    rng = random.Random(20261129)
    dates, day = [], dt.date(2023, 1, 3)
    while len(dates) < 640:
        if day.weekday() < 5:
            dates.append(day.isoformat())
        day += dt.timedelta(days=1)
    prices = [{"date": date, "value": rng.uniform(800, 18000)} for date in dates]
    valuations = [{"date": date, "pe_ttm": rng.uniform(8, 90)} for date in dates]
    bonds = [{"date": date, "value": rng.uniform(.5, 5)} for date in dates]
    # Keep confirmed sessions while omitting some inputs: causal invariants must also hold across gaps.
    valuations = [row for i, row in enumerate(valuations) if i % 37 != 0]
    bonds = [row for i, row in enumerate(bonds) if i % 53 != 0]
    return dates, prices, valuations, bonds


@pytest.mark.parametrize("cut_index", [1, 252, 417])
def test_appending_future_data_preserves_history_and_cutoff_prefix(cut_index):
    dates, prices, valuations, bonds = random_observations()
    cutoff = dates[cut_index]
    prefix = [[row for row in records if row["date"] <= cutoff] for records in (prices, valuations, bonds)]
    before = build_return_cost(*prefix, cutoff, sessions=dates[:cut_index + 1])
    clipped = build_return_cost(prices, valuations, bonds, cutoff, sessions=dates)
    after = build_return_cost(prices, valuations, bonds, dates[-1], sessions=dates)
    assert clipped == before
    assert [row for row in after["rows"] if row["date"] <= cutoff] == before["rows"]
    assert [event for event in after["events"] if event["date"] <= cutoff] == before["events"]


@pytest.mark.parametrize("scale", [.001, 1.37, 1000])
def test_price_unit_rescaling_preserves_rates_percentiles_and_crossings(scale):
    dates, prices, valuations, bonds = random_observations()
    original = build_return_cost(prices, valuations, bonds, dates[-1], sessions=dates)
    scaled = build_return_cost([{**row, "value": row["value"] * scale} for row in prices],
                               valuations, bonds, dates[-1], sessions=dates)
    assert original["latest"]["spread_percentile"] is not None
    assert scaled["latest"]["spread_percentile"] == original["latest"]["spread_percentile"]
    assert [(row["date"], row["direction"]) for row in scaled["events"]] == [
        (row["date"], row["direction"]) for row in original["events"]]
    for before, after in zip(original["rows"], scaled["rows"]):
        for field in ("date", "pe_ttm", "earnings_yield", "cn10y", "spread", "paired"):
            assert after[field] == before[field]
        for field in ("price", "earnings_proxy", "reference_price"):
            if before[field] is None:
                assert after[field] is None
            else:
                assert after[field] == pytest.approx(before[field] * scale)
