import numpy as np
import pandas as pd
import pytest

from scripts.summarize_opportunity_audit import block_interval


def test_block_interval_preserves_same_day_cross_section():
    frame = pd.DataFrame({
        "entry_date": np.repeat([f"202606{day:02d}" for day in range(1, 11)], 2),
        "ret": [3.0, -1.0] * 10,
    })
    result = block_interval(frame, "ret")
    assert result["net_mean_95pct_low"] == pytest.approx(0.8)
    assert result["net_mean_95pct_high"] == pytest.approx(0.8)


def test_block_interval_requires_five_observed_decision_days():
    frame = pd.DataFrame({"entry_date": ["20260601"] * 100, "ret": [1.0] * 100})
    assert block_interval(frame, "ret") == {"net_mean_95pct_low": None, "net_mean_95pct_high": None}
