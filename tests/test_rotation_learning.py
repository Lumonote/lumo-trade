import json

import numpy as np
import pytest

from analysis import rotation_learning as learning


def _panel(start="2025-01-01", end="2027-01-01", stocks=24):
    dates = np.arange(start, end, dtype="datetime64[D]")
    days = dates[np.is_busday(dates)].astype(str).tolist()
    rng = np.random.default_rng(17)
    shape = (len(days), stocks)
    features = rng.random((*shape, 3), dtype=np.float32)
    returns = rng.normal(0, .01, shape).astype(np.float32)
    returns[2:] += .05 * (features[:-2, :, 0] - .5)
    return features, returns, days, np.ones(shape, dtype=bool)


def test_labels_use_five_compounded_returns_and_full_eligible_ranks():
    x, r, _, valid = _panel(end="2025-01-15", stocks=7)
    r[:] = 0
    r[1] = np.nan  # 买入当天涨跌不在收益窗口
    r[2, 0], r[6, 0] = .2, -.2
    r[4, 1] = -.03
    r[5, 4] = np.nan
    valid[0, 5] = False
    x[0, 6, 1] = np.nan
    cols, ranks = learning._labels(x, r, valid, 0)
    np.testing.assert_array_equal(cols, [0, 1, 2, 3])
    np.testing.assert_allclose(ranks, [0, 1/3, 5/6, 5/6])
    with pytest.raises(ValueError):
        learning._labels(x, r[:6], valid, 0)


def test_quarter_boundaries_and_prediction_masks(monkeypatch):
    x, r, days, valid = _panel()
    valid[-3] = False
    valid[-2, :-1] = False
    x[-1, :3, 0] = [np.nan, np.inf, -.01]
    valid[-1, 3] = False
    monkeypatch.setattr(learning, "_MAX_SAMPLES", 1200)
    scores, log = learning.predict(x, r, days, valid)
    json.dumps(log, allow_nan=False)
    assert [row["predict_start"] for row in log] == [
        "2025-07-01", "2025-10-01", "2026-01-01",
    ]
    assert [row["frozen"] for row in log] == [False, False, True]
    assert log[-1]["predict_end"] == days[-1]
    assert log[-1]["train_days"] == 252
    for row in log:
        start = days.index(row["predict_start"])
        assert days.index(row["label_end"]) == start - 1
        assert days.index(row["train_end"]) == start - 7
        assert 100 <= row["train_days"] <= 252
        assert 0 < row["samples"] <= 1200
    assert scores.dtype == np.float32
    assert scores.shape == r.shape
    first = days.index("2025-07-01")
    assert np.isnan(scores[:first]).all()
    assert np.isfinite(scores[first:-3]).all()
    assert np.isnan(scores[-3]).all()
    assert np.isnan(scores[-2, :-1]).all() and scores[-2, -1] == .5
    assert np.isnan(scores[-1, :4]).all() and np.isfinite(scores[-1, 4:]).all()
    assert np.nanmin(scores) == 0 and np.nanmax(scores) == 1


def test_no_lookahead_in_quarter_or_frozen_year_and_prefix_invariance():
    x, r, days, valid = _panel(start="2023-01-02")
    scores, log = learning.predict(x, r, days, valid)
    assert log[0]["predict_start"] == "2023-07-03"
    assert log[-1]["label_end"] == "2025-12-31"
    frozen = days.index("2026-01-01")
    r[frozen:] = np.nan
    end = days.index("2026-09-01")
    shorter, short_log = learning.predict(x[:end], r[:end], days[:end], valid[:end])
    np.testing.assert_array_equal(shorter, scores[:end])
    assert short_log[:-1] == log[:-1]
    assert short_log[-1] == dict(log[-1], predict_end=days[end - 1])
    # 删掉预测首日及以后的涨跌幅，首季预测必须保持不变。
    first = days.index(log[0]["predict_start"])
    stop = days.index(log[1]["predict_start"])
    r[first:] = np.nan
    altered, _ = learning.predict(x[:stop], r[:stop], days[:stop], valid[:stop])
    np.testing.assert_array_equal(altered, scores[:stop])


def test_insufficient_history_or_missing_labels_do_not_fit():
    x, r, days, valid = _panel()
    r[50:] = np.nan
    scores, log = learning.predict(x, r, days, valid)
    assert not log and np.isnan(scores).all()
    with pytest.raises(ValueError):
        learning.predict(x, r, days[::-1], valid)
    with pytest.raises(ValueError):
        learning.predict(x, r, days, valid[:, :-1])
