"""截图六种形态的离线量价样本、反例及组合筛选回归。"""
import datetime as dt
import math
import time

import pytest

from webui.services import stock_screener_service as sc


KEYS = ("n_reversal", "volume_left_peak", "ma_convergence", "box_breakout",
        "old_duck_head", "strong_trend")


def _bars(prices):
    start = dt.date(2026, 1, 1)
    return [{"date": (start + dt.timedelta(days=i)).isoformat(), "close": price,
             "open": price * .999, "high": price * 1.002, "low": price * .998,
             "volume": 2000.0} for i, price in enumerate(prices)]


def _sample(key):
    if key == "n_reversal":
        return _bars([10.0] * 60 + [10 + .2 * i for i in range(1, 16)]
                     + [12.7, 12.2, 11.8, 11.5, 11.7, 12, 12.5, 13.3])
    if key == "volume_left_peak":
        bars = _bars([10.0] * 70 + [11.3])
        bars[60] = {**bars[60], "open": 10.9, "close": 11.0, "high": 11.1, "low": 10.8}
        bars[-1]["volume"] = 4000.0
        return bars
    if key == "ma_convergence":
        return _bars([10 + .4 * (1 - math.exp(-i / 20)) for i in range(90)])
    if key == "box_breakout":
        bars = _bars([10.0] * 20 + [10.4])
        bars[-1]["volume"] = 2001.0
        return bars
    if key == "old_duck_head":
        bars = _bars([12 - i * .075 for i in range(40)] + [9.0] * 20
                     + [9 + (i + 1) * .2 for i in range(20)]
                     + [12.7, 12.4, 12.1, 11.8, 11.5, 11.4, 11.5, 11.7, 12, 12.4, 12.8, 13.2])
        for row in bars[80:90]:
            row["volume"] = 800.0
        for row in bars[90:]:
            row["volume"] = 2500.0
        return bars
    return _bars([10 + .0005 * i * i for i in range(90)])


def _match(bars, key):
    return sc.preset_pass(sc.tech_features(bars), {"labels": [key]})


@pytest.mark.parametrize("key", KEYS)
def test_recognizable_chart_matches_and_reports_measured_evidence(key):
    ok, hits = _match(_sample(key), key)
    assert ok and len(hits) == 1
    assert any(character.isdigit() for character in hits[0])
    assert "评分" not in hits[0]


@pytest.mark.parametrize("key", KEYS)
def test_pattern_is_independent_of_price_and_volume_units_and_input_order(key):
    original = _sample(key)
    for price_scale, volume_scale in ((.1, 1), (100, 1), (1, 1000)):
        scaled = [{**row, **{name: row[name] * price_scale for name in ("open", "close", "high", "low")},
                   "volume": row["volume"] * volume_scale} for row in original]
        assert _match(list(reversed(scaled)), key)[0]


@pytest.mark.parametrize("key", KEYS)
def test_short_flat_or_undated_series_cannot_manufacture_patterns(key):
    assert not _match(_sample(key)[-20:], key)[0]
    assert not _match(_bars([10.0] * 120), key)[0]
    bars = _sample(key)
    bars[-1]["date"] = bars[-2]["date"]
    assert not _match(bars, key)[0]
    bars[-1]["date"] = ""
    assert not _match(bars, key)[0]


@pytest.mark.parametrize("key", ("n_reversal", "volume_left_peak", "box_breakout", "old_duck_head"))
@pytest.mark.parametrize("field,value", [("high", None), ("low", float("nan")), ("close", float("inf"))])
def test_missing_required_price_data_fails_closed(key, field, value):
    bars = _sample(key)
    bars[-1][field] = value
    assert not _match(bars, key)[0]


@pytest.mark.parametrize("price", [1.04, 1.62, 1.83, 3.01])
def test_decimal_flat_prices_do_not_create_ma_separation(price):
    features = sc.tech_features(_bars([price] * 65))
    assert features["above_ma20"] and features["prev_above_ma20"]
    assert not features["ma_convergence"] and not features["ma_bull"]
    assert not features["ma_golden_5_10"]
    assert all(features["_preset_values"][key] == price for key in ("ma5", "ma10", "ma20", "ma60"))


def test_sub_cent_ma_differences_are_not_display_rounded():
    features = sc.tech_features(_bars([10.] * 64 + [10.01]))
    assert features["ma5"] == features["ma60"] == 10.0
    assert features["ma_golden_5_10"] and features["ma_bull"]
    assert sc.preset_pass(features, {"labels": ["ma_bull_align"]})[0]


def test_box_requires_real_range_and_volume_strictly_above_baseline():
    bars = _sample("box_breakout")
    bars[-1]["volume"] = 2000
    assert not _match(bars, "box_breakout")[0]
    ramp = _bars([10 + i * .02 for i in range(21)])
    ramp[-1]["volume"] = 6000
    assert not _match(ramp, "box_breakout")[0]


def test_left_peak_requires_double_volume_and_stays_above_breakout():
    bars = _sample("volume_left_peak")
    bars[-1]["volume"] = 3999
    assert not _match(bars, "volume_left_peak")[0]
    bars = _sample("volume_left_peak")
    bars[-1]["volume"] = None
    assert not _match(bars, "volume_left_peak")[0]
    bars = _sample("volume_left_peak")
    next_day = _bars([10.8])[0]
    next_day["date"] = "2026-04-01"
    assert not _match(bars + [next_day], "volume_left_peak")[0]
    bars = _sample("volume_left_peak")
    after = _bars([11.3] * 10)
    for i, row in enumerate(after):
        row["date"] = (dt.date(2026, 4, 1) + dt.timedelta(days=i)).isoformat()
    assert not _match(bars + after, "volume_left_peak")[0]


def test_n_shape_cannot_hide_an_immediate_lower_low_or_unbroken_peak():
    bars = _sample("n_reversal")
    bars[75]["low"] = 9
    assert not _match(bars, "n_reversal")[0]
    bars = _sample("n_reversal")
    bars[-1].update(open=12.9, close=12.9, high=13.0, low=12.8)
    assert not _match(bars, "n_reversal")[0]


def test_duck_requires_shrinking_volume_and_support_even_after_golden_cross():
    bars = _sample("old_duck_head")
    for row in bars[80:90]:
        row["volume"] = 2100
    assert not _match(bars, "old_duck_head")[0]
    bars = _sample("old_duck_head")
    bars[-1]["low"] = sum(row["close"] for row in bars[-60:]) / 60 * .99
    assert not _match(bars, "old_duck_head")[0]
    bars = _sample("old_duck_head")
    bars[20]["close"] = None
    assert not _match(bars, "old_duck_head")[0]


def test_all_and_any_combine_new_presets_without_false_hit_evidence():
    features = sc.tech_features(_sample("strong_trend"))
    labels = ["strong_trend", "ma_convergence"]
    ok, hits = sc.preset_pass(features, {"labels": labels, "mode": "any"})
    assert ok and len(hits) == 1 and "强势趋势" in hits[0]
    assert sc.preset_pass(features, {"labels": labels, "mode": "all"}) == (False, [])
    assert sc.preset_pass(features, {"labels": labels}) == (False, [])


@pytest.mark.parametrize("key", KEYS)
def test_screen_refreshes_v2_cache_filters_real_patterns_and_reuses_new_features(key, monkeypatch):
    monkeypatch.setattr(sc, "_DISK_CACHE_READY", True)
    monkeypatch.setattr(sc, "_DISK_CACHE", None)
    monkeypatch.setattr(sc, "_FEATURE_MEMORY", {})
    # 上一实际版本没有六项形态字段；即使未过期也必须重新计算。
    for code in ("600001", "600002"):
        sc._FEATURE_MEMORY[code] = (time.time(), {"_version": 2, "above_ma20": True})
    calls = []
    positive = _sample(key)
    flat = _bars([10.0] * 120)

    def fetch(code, limit):
        calls.append(code)
        assert limit == sc.KLINE_BARS
        return positive if code == "600001" else flat

    sources = dict(
        market_rows_fn=lambda: [{"code": code, "name": code, "price": 10.0}
                                for code in ("600001", "600002")],
        flow_window_fn=lambda days: [], radar_rows_fn=lambda: [],
        accum_fn=lambda days: {}, dragon_fn=lambda days: [],
        quant_seats_fn=lambda days: {}, opportunity_fn=lambda: {}, bull_fn=lambda: {},
        kline_fetcher=fetch,
    )
    conditions = {"preset": {"labels": [key]}}
    first = sc.screen(conditions, **sources)
    assert first["ok"] and first["applied"] == ["preset"]
    assert [row["code"] for row in first["stocks"]] == ["600001"]
    assert first["stocks"][0]["hits"] == _match(positive, key)[1]
    assert sorted(calls) == ["600001", "600002"]
    assert sc.cached_features("600001")[key] is True
    assert sc.cached_features("600002")[key] is False
    assert sc.cached_features("600001")["_version"] == sc._FEATURE_VERSION
    second = sc.screen(conditions, **sources)
    assert second["stocks"] == first["stocks"]
    assert second["timings"]["kline_cache_hits"] == 2
    assert len(calls) == 2
