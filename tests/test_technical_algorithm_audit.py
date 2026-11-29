"""Independent invariants for indicators and historical model signals."""
import numpy as np
import pandas as pd
import pytest

from analysis.technical_analysis import QuantitativeModels, TechnicalAnalysis
from analysis.panel.features import _last, _technical_features


def _bars(n=300):
    rng = np.random.default_rng(42)
    close = pd.Series(100 + np.cumsum(rng.normal(0, 2, n)))
    return pd.DataFrame({
        "open": close, "high": close + 1, "low": close - 1,
        "close": close, "volume": rng.integers(50000, 200000, n).astype(float),
    })


def test_rsi_requires_full_changes_and_handles_flat_prices():
    rising = TechnicalAnalysis.calculate_rsi(pd.Series(np.arange(20.0)), 14)
    assert rising.iloc[:14].isna().all()
    assert rising.iloc[14] == 100.0
    falling = TechnicalAnalysis.calculate_rsi(pd.Series(np.arange(20.0)[::-1]), 14)
    assert falling.iloc[14] == 0.0
    flat = TechnicalAnalysis.calculate_rsi(pd.Series([10.0] * 20), 14)
    assert flat.iloc[14] == 50.0


def test_rsi_missing_changes_are_not_treated_as_zero_returns():
    close = pd.Series(np.arange(40.0))
    close.iloc[20] = np.nan
    result = TechnicalAnalysis.calculate_rsi(close, 14)
    assert result.iloc[20:35].isna().all()
    assert result.iloc[35] == 100.0


def test_kdj_respects_custom_smoothing_periods():
    bars = _bars(50)
    k, d, _ = TechnicalAnalysis.calculate_kdj(
        bars.high, bars.low, bars.close, d_period=7, j_period=5)
    hi = bars.high.iloc[1:10].max()
    lo = bars.low.iloc[1:10].min()
    rsv_9 = (bars.close.iloc[9] - lo) / (hi - lo) * 100
    assert k.iloc[9] == pytest.approx(k.iloc[8] * 6 / 7 + rsv_9 / 7)
    assert d.iloc[9] == pytest.approx(d.iloc[8] * 4 / 5 + k.iloc[9] / 5)


def test_atr_includes_overnight_gap_and_bollinger_uses_sample_std():
    atr = TechnicalAnalysis.calculate_atr(
        pd.Series([11., 11., 21.]), pd.Series([9., 9., 19.]),
        pd.Series([10., 10., 20.]), period=3)
    assert atr.iloc[-1] == 5.0  # true ranges: 2, 2, 11
    upper, middle, lower = TechnicalAnalysis.calculate_bollinger_bands(
        pd.Series([1., 2., 3., 4., 5.]), period=5)
    assert middle.iloc[-1] == 3.0
    assert upper.iloc[-1] == pytest.approx(3 + 2 * np.sqrt(2.5))
    assert lower.iloc[-1] == pytest.approx(3 - 2 * np.sqrt(2.5))


@pytest.mark.parametrize("n", [1, 10, 35, 80])
def test_all_optimized_models_preserve_input_length(n):
    model = QuantitativeModels(_bars(n))
    model.run_all_models_optimized()
    assert len(model.signals) == 30
    assert all(len(signals) == n for signals in model.signals.values())
    assert all(set(signals) <= {-1, 0, 1} for signals in model.signals.values())


def test_frama_responds_to_price_changes_and_is_scale_invariant():
    bars = _bars()
    actual = QuantitativeModels(bars).analyze_model_30_fractal_adaptive_ma()
    assert 1 in actual and -1 in actual
    scaled = bars.copy()
    scaled.loc[:, ["open", "high", "low", "close"]] *= 10
    assert actual == QuantitativeModels(scaled).analyze_model_30_fractal_adaptive_ma()


def test_ichimoku_compares_against_cloud_from_26_bars_ago():
    bars = _bars()
    actual = QuantitativeModels(bars).analyze_model_21_ichimoku_cloud()

    def midpoint(end, period):
        window = bars.iloc[end - period + 1:end + 1]
        return (window.high.max() + window.low.min()) / 2

    expected = [0] * len(bars)
    for i in range(77, len(bars)):
        cloud_day = i - 26
        cloud_a = (midpoint(cloud_day, 9) + midpoint(cloud_day, 26)) / 2
        cloud_b = midpoint(cloud_day, 52)
        if (midpoint(i, 9) > midpoint(i, 26)
                and midpoint(i - 1, 9) <= midpoint(i - 1, 26)
                and bars.close.iloc[i] > max(cloud_a, cloud_b)):
            expected[i] = 1
        elif (midpoint(i, 9) < midpoint(i, 26)
              and midpoint(i - 1, 9) >= midpoint(i - 1, 26)
              and bars.close.iloc[i] < min(cloud_a, cloud_b)):
            expected[i] = -1
    assert any(expected)
    assert actual == expected


def test_optimized_models_do_not_rewrite_past_signals_when_future_is_added():
    bars = _bars()
    full = QuantitativeModels(bars)
    full.run_all_models_optimized()
    prefix = QuantitativeModels(bars.iloc[:200])
    prefix.run_all_models_optimized()
    for name, signals in prefix.signals.items():
        assert full.signals[name][:200] == signals, name


def test_random_forest_only_trains_on_mature_forward_returns(monkeypatch):
    ensemble = pytest.importorskip("sklearn.ensemble")
    preprocessing = pytest.importorskip("sklearn.preprocessing")
    records = []

    class IdentityScaler:
        def fit_transform(self, x):
            return x.to_numpy()

        def transform(self, x):
            return x.to_numpy()

    class RecordingForest:
        def __init__(self, **kwargs):
            pass

        def fit(self, x, y):
            self.train_positions = x[:, 0].astype(int)
            self.labels = y.copy()

        def predict(self, x):
            records.append((int(x[0, 0]), self.train_positions.copy(), self.labels.copy()))
            return np.array([1])

    monkeypatch.setattr(preprocessing, "StandardScaler", IdentityScaler)
    monkeypatch.setattr(ensemble, "RandomForestClassifier", RecordingForest)
    model = QuantitativeModels(_bars(100))
    feature_names = [
        "rsi", "macd", "macd_signal", "macd_histogram", "kdj_k", "kdj_d", "kdj_j",
        "lwr", "bbi", "mtm", "price_momentum", "volume_momentum", "price_acceleration",
        "atr", "vwap", "order_flow_imbalance",
    ]
    for name in feature_names:
        model.df[name] = np.arange(100, dtype=float)
    signals = model.analyze_model_17_machine_learning_rf()
    assert signals[:54] == [0] * 54
    assert records[0][0] == 54
    for day, train_positions, labels in records:
        assert train_positions.max() <= day - 5
        returns = (model.df.close.iloc[train_positions + 5].to_numpy()
                   / model.df.close.iloc[train_positions].to_numpy() - 1)
        expected = np.where(returns > .03, 1, np.where(returns < -.03, -1, 0))
        np.testing.assert_array_equal(labels, expected)


def test_random_forest_does_not_rewrite_historical_signals():
    pytest.importorskip("sklearn")
    bars = _bars(180)
    full = QuantitativeModels(bars).analyze_model_17_machine_learning_rf()
    prefix = QuantitativeModels(bars.iloc[:140]).analyze_model_17_machine_learning_rf()
    assert full[:140] == prefix


def test_vectorized_model_17_identifies_its_rule_implementation():
    model = QuantitativeModels(_bars(80))
    result = model.analyze_model_17_machine_learning_rf_optimized()
    assert result == model.signals['machine_learning_rf']  # stable compatibility key
    meta = model.models_performance['machine_learning_rf']
    assert meta['implementation'] == 'vectorized_rules'
    assert meta['model_family'] == 'rules'
    assert '规则' in meta['中文名称'] and '随机森林' not in meta['中文名称']


def test_model_17_dependency_fallback_does_not_claim_random_forest(monkeypatch):
    import builtins
    original_import = builtins.__import__
    def without_sklearn(name, *args, **kwargs):
        if name.startswith('sklearn'):
            raise ImportError('simulated absent optional dependency')
        return original_import(name, *args, **kwargs)
    model = QuantitativeModels(_bars(80))
    monkeypatch.setattr(builtins, '__import__', without_sklearn)
    result = model.analyze_model_17_machine_learning_rf()
    assert len(result) == 80
    meta = model.models_performance['machine_learning_rf']
    assert meta['implementation'] == 'rule_fallback' and meta['model_family'] == 'rules'
    assert '随机森林' not in meta['中文名称']


def test_model_17_sklearn_path_has_random_forest_identity():
    pytest.importorskip('sklearn')
    model = QuantitativeModels(_bars(100))
    model.analyze_model_17_machine_learning_rf()
    meta = model.models_performance['machine_learning_rf']
    assert meta['implementation'] == 'sklearn_random_forest'
    assert meta['model_family'] == 'random_forest'


@pytest.mark.parametrize("value", [np.nan, np.inf, -np.inf])
def test_current_feature_does_not_fall_back_to_a_stale_value(value):
    assert _last(pd.Series([12.0, value])) is None
    bars = _bars(80)
    bars.loc[79, "close"] = value
    features = _technical_features(bars)
    assert all(features[key] is None for key in
               ("rsi", "macd_hist", "kdj_j", "ma_alignment", "boll_position"))
    assert "最新收盘价缺失" in features["confidence_note"]


def test_missing_current_volume_does_not_reuse_yesterday_volume():
    bars = _bars(80)
    bars.loc[79, "volume"] = np.nan
    assert _technical_features(bars)["volume_ratio"] is None
