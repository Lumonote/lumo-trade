"""Point-in-time research checks with independent prefix and raw-return oracles."""
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
import sqlite3

import numpy as np
import pytest

from analysis import bull_stock_factors as bf
from scripts import research_bottom_factors as rf


def synthetic_panel(rows=135, cols=80):
    rng = np.random.default_rng(387)
    pct = rng.normal(-0.04, 1.8, (rows, cols))
    close = 10 * np.cumprod(1 + pct / 100, axis=0)
    amt = rng.uniform(5000, 12000, (rows, cols))
    flow = rng.normal(0, 500, (rows, cols)) - pct * 200
    panel = rf.RPanel(
        dates=[(date(2025, 1, 1) + timedelta(days=i)).isoformat() for i in range(rows)],
        codes=[f"{600000+i:06d}" for i in range(cols)], names=[f"company{i}" for i in range(cols)],
        pct=pct, close=close, amt=amt, net=flow, elg=flow * .6, lg=flow * .4,
        md=-flow * .3, sm=-flow * .7, st=np.zeros((rows, cols), dtype=bool),
        index={key: np.linspace(100, 120, rows) for key in rf.INDEX_CODES},
        mv=np.full((rows, cols), 100000.0),
    )
    if rows > 95:
        # One incomplete snapshot whose preceding implied close remains correct.
        panel.close[85] *= .94
        panel.pct[85] = (panel.close[85] / panel.close[84] - 1) * 100
        for field in ("pct", "close", "amt", *rf._TIERS):
            getattr(panel, field)[90:92, 0] = np.nan
        panel.net[65:69, 3] = np.nan
        panel.sm[65:70, 4] = np.nan
    panel.traded = rf._raw_valid(panel)
    return panel


def assert_row_equal(actual, expected, row, atol=2e-5):
    assert actual.keys() == expected.keys()
    for key in actual:
        np.testing.assert_allclose(actual[key][row], expected[key][-1], rtol=3e-5,
                                   atol=atol, equal_nan=True, err_msg=f"{key} at row {row}")


def test_causal_features_match_independently_repaired_every_prefix():
    raw = synthetic_panel()
    saved = {key: getattr(raw, key).copy() for key in (*rf._PANEL_FIELDS, "traded", "mv")}
    actual = rf.build_features(raw)
    for t in range(len(raw.dates)):
        prefix = rf._signal_panel(rf._panel_prefix(raw, t + 1))
        bf.repair_panel(prefix, flow_fields=("amt", *rf._TIERS))
        expected = rf._build_features_prepared(prefix)
        assert_row_equal(actual, expected, t)
    for key, value in saved.items():
        np.testing.assert_array_equal(getattr(raw, key), value)


@pytest.mark.parametrize("cutoff", [84, 85, 86, 90, 91, 92, 121])
def test_future_append_and_perturbation_cannot_change_past_signals(cutoff):
    raw = synthetic_panel()
    prefix = rf._panel_prefix(raw, cutoff + 1)
    expected = rf.build_features(prefix)
    # Future changes also force different stale-day detection and future ST names.
    raw.close[cutoff + 1:] *= 1.7
    raw.pct[cutoff + 1:] += 12
    raw.net[cutoff + 1:] *= -100
    raw.mv[cutoff + 1:] *= 1000
    raw.st[cutoff + 1:] = True
    raw.names = ["*ST future"] * len(raw.codes)
    actual = rf.build_features(raw)
    for key in expected:
        np.testing.assert_allclose(actual[key][:cutoff + 1], expected[key], rtol=3e-5,
                                   atol=2e-5, equal_nan=True, err_msg=key)


def test_cutoff_cannot_repair_its_own_stale_snapshot_or_gap():
    raw = synthetic_panel()
    actual = rf.build_features(raw)
    assert actual["ret1"][85, 1] == pytest.approx(round(raw.pct[85, 1], 2))
    assert not actual["valid"][91, 0]
    prefix = rf._panel_prefix(raw, 94)
    bf.repair_panel(prefix, flow_fields=("amt", *rf._TIERS))
    assert prefix.traded[91, 0]
    assert not np.isfinite(prefix.amt[85, 1])
    assert actual["ret1"][85, 1] != pytest.approx(prefix.pct[85, 1])


def test_future_st_rename_does_not_change_historical_gap_limit():
    raw = synthetic_panel(5, 1)
    raw.pct[:] = [0.0]
    raw.close[:, 0] = [100, np.nan, 108, 108, 108]
    raw.pct[1, 0] = raw.amt[1, 0] = np.nan
    raw.names = ["*ST future"]
    raw.st[-1, 0] = True
    bf.repair_panel(raw)
    assert raw.pct[1, 0] == pytest.approx(8)


def test_gap_uses_last_known_st_status_when_missing_row_has_no_name():
    raw = synthetic_panel(5, 1)
    raw.pct[:] = [0.0]
    raw.close[:, 0] = [100, np.nan, 108, 108, 108]
    raw.pct[1, 0] = raw.amt[1, 0] = np.nan
    raw.st[0, 0] = True
    bf.repair_panel(raw)
    assert np.isnan(raw.pct[1, 0])


def test_shared_factors_match_production_with_missing_flow():
    raw = synthetic_panel()
    research = rf.build_features(raw)
    for t in (60, 68, 85, 86, 91, 92, 120, 134):
        prefix = rf._signal_panel(rf._panel_prefix(raw, t + 1, start=t - bf.LOOKBACK + 1))
        bf.repair_panel(prefix, flow_fields=("amt", *rf._TIERS))
        production = bf.compute_features(prefix)
        for key in ("ret5", "ret20", "ret60", "pos60", "dd60", "lu20", "vol60", "amt5",
                    "energy", "dip60", "frc60", "valid_days", "eligible"):
            np.testing.assert_allclose(research[key][t], production[key], rtol=3e-5,
                                       atol=2e-5, equal_nan=True, err_msg=f"{key} at {t}")


def test_strategy_repair_matches_real_service_61_day_input_boundary():
    raw = synthetic_panel(130, 80)
    raw.close[59:64, 0] = [100, np.nan, np.nan, np.nan, 103]
    raw.pct[60:64, 0] = [np.nan, np.nan, np.nan, 0]
    raw.amt[60:63, 0] = np.nan
    raw.traded = rf._raw_valid(raw)
    t = 122  # service window starts at 62; gap's known starting close is outside it
    whole = rf._signal_panel(rf._panel_prefix(raw, t + 1))
    window = rf._signal_panel(rf._panel_prefix(raw, t + 1, start=t - 60))
    bf.repair_panel(whole, flow_fields=("amt", *rf._TIERS))
    bf.repair_panel(window, flow_fields=("amt", *rf._TIERS))
    assert whole.traded[62, 0] and not window.traded[0, 0]
    expected = bf.compute_features(window)
    actual = rf.build_features(raw)
    for key in rf._STRATEGY_FEATURES:
        np.testing.assert_array_equal(actual[key][t], expected[key], err_msg=key)


def test_forward_labels_ignore_asof_price_revision_seams():
    raw = synthetic_panel()
    features = rf.build_features(raw)
    targets = rf.build_targets(raw, features)
    t, h, code = 83, 5, 1
    expected = (np.prod(1 + raw.pct[t + 2:t + h + 2, code] / 100) - 1) * 100
    assert targets[f"nxt{h}"][t, code] == pytest.approx(expected)
    features["price"][:] = 123
    second = rf.build_targets(raw, features)
    np.testing.assert_array_equal(second[f"nxt{h}"], targets[f"nxt{h}"])


def test_forward_labels_preserve_recorded_returns_with_unknown_flow_amount():
    raw = synthetic_panel(20, 1)
    raw.amt[4, 0] = np.nan
    features = rf.build_features(raw)
    targets = rf.build_targets(raw, features)
    expected = (np.prod(1 + raw.pct[2:7, 0] / 100) - 1) * 100
    assert targets['nxt5'][0, 0] == pytest.approx(expected)


def test_market_index_rolling_mean_recovers_after_missing_window():
    raw = synthetic_panel(30, 2)
    raw.index['hs300'][0] = np.nan
    raw.index['hs300'][5] = np.nan
    features = rf.build_features(raw)
    context = rf.market_context(raw, features)
    assert np.isnan(context['hs300_dev20'][24])
    expected = (raw.index['hs300'][25] / raw.index['hs300'][6:26].mean() - 1) * 100
    assert context['hs300_dev20'][25] == pytest.approx(expected)


def make_db(path: Path, panel):
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE moneyflow_dc (ts_code TEXT,name TEXT,pct_change REAL,close REAL,"
                     "net_amount REAL,net_amount_rate REAL,buy_elg_amount REAL,buy_elg_amount_rate REAL,"
                     "buy_lg_amount REAL,buy_lg_amount_rate REAL,buy_md_amount REAL,buy_md_amount_rate REAL,"
                     "buy_sm_amount REAL,buy_sm_amount_rate REAL,trade_date TEXT,top_n INTEGER)")
        conn.execute("CREATE TABLE market_daily (ts_code TEXT,trade_date TEXT,close REAL)")
        conn.execute("CREATE TABLE daily_basic (ts_code TEXT,trade_date TEXT,circ_mv REAL)")
        rows = []
        for t, d in enumerate(panel.dates):
            for i, c in enumerate(panel.codes):
                if not np.isfinite(panel.pct[t, i]):
                    continue
                row = [c + ".SH", panel.names[i], panel.pct[t, i], panel.close[t, i]]
                for tier in rf._TIERS:
                    flow = getattr(panel, tier)[t, i]
                    row += [flow, flow / panel.amt[t, i] * 100]
                rows.append((*row, d, 0))
        conn.executemany("INSERT INTO moneyflow_dc VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.execute("INSERT INTO daily_basic VALUES (?,?,?)", (panel.codes[0] + ".SH", panel.dates[-1], 543210))


def test_raw_cache_and_dated_marketcap(tmp_path):
    source = synthetic_panel()
    db, cache = tmp_path / "data.sqlite", tmp_path / "cache"
    make_db(db, source)
    panel = rf.load_panel(str(db), str(cache))
    cached = rf.load_panel(str(db), str(cache))
    assert panel.pct[85, 1] == pytest.approx(source.pct[85, 1])
    assert np.isnan(panel.pct[91, 0])
    assert np.isnan(panel.mv[:-1]).all()
    assert panel.mv[-1, 0] == 543210
    f = rf.build_features(panel)
    assert np.isnan(f["ln_mv"][:-1]).all()
    for key in rf._PANEL_FIELDS:
        np.testing.assert_array_equal(getattr(panel, key), getattr(cached, key))
    with np.load(next(cache.glob("*.npz"))) as saved:
        assert saved["pct"][85, 1] == pytest.approx(source.pct[85, 1])
        assert np.isnan(saved["pct"][91, 0])


def test_cache_invalidates_same_day_changes_new_rows_source_and_version(tmp_path, monkeypatch):
    source = synthetic_panel(3, 2)
    db, cache = tmp_path / "data.sqlite", tmp_path / "cache"
    make_db(db, source)
    rf.load_panel(str(db), str(cache))
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE moneyflow_dc SET pct_change=7 WHERE trade_date=? AND ts_code=?",
                     (source.dates[0], source.codes[0] + ".SH"))
    changed = rf.load_panel(str(db), str(cache))
    assert changed.pct[0, 0] == 7
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO moneyflow_dc SELECT '600099.SH',name,pct_change,close,net_amount,"
                     "net_amount_rate,buy_elg_amount,buy_elg_amount_rate,buy_lg_amount,buy_lg_amount_rate,"
                     "buy_md_amount,buy_md_amount_rate,buy_sm_amount,buy_sm_amount_rate,trade_date,top_n "
                     "FROM moneyflow_dc LIMIT 1")
    assert "600099" in rf.load_panel(str(db), str(cache)).codes
    second_db = tmp_path / "another.sqlite"
    make_db(second_db, source)
    rf.load_panel(str(second_db), str(cache))
    monkeypatch.setattr(rf, "RAW_PANEL_CACHE_VERSION", rf.RAW_PANEL_CACHE_VERSION + 1)
    rf.load_panel(str(second_db), str(cache))
    assert len(list(cache.glob("*.npz"))) == 5


def test_production_picks_uses_prefix_repair(tmp_path, monkeypatch):
    source = synthetic_panel(100, 80)
    db = tmp_path / "data.sqlite"
    make_db(db, source)
    raw = rf.load_panel(str(db), None)
    rs = rf.Research(raw, {}, {}, {})
    observed = []
    real_compute = bf.compute_features

    def capture(panel, t=None):
        observed.append((panel.dates[-1], panel.pct[-1].copy(), panel.traded[-1].copy()))
        return real_compute(panel, t)

    monkeypatch.setattr(bf, "compute_features", capture)
    rf.production_picks(str(db), rs)
    date85, pct85, valid85 = observed[85 - 60]
    assert date85 == source.dates[85]
    np.testing.assert_allclose(pct85, np.round(source.pct[85], 2))
    assert not observed[91 - 60][2][0]
    assert valid85.all()


def test_cache_hit_closes_sqlite_connection(tmp_path, monkeypatch):
    source = synthetic_panel(3, 2)
    db = tmp_path / "data.sqlite"
    make_db(db, source)
    original = rf._connect
    connections = []

    def track(path):
        connection = original(path)
        connections.append(connection)
        return connection

    monkeypatch.setattr(rf, "_connect", track)
    for _ in range(2):
        rf.load_panel(str(db), str(tmp_path / "cache"))
    for connection in connections:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connection.execute("SELECT 1")


def test_strategy_picks_match_independent_production_sql_path_exactly(tmp_path):
    source = synthetic_panel(70, 600)
    rng = np.random.default_rng(892)
    scale = np.linspace(.5, 3, 600)[None, :]
    signs = np.where(np.arange(70)[:, None] % 2, -1, 1)
    source.pct[:] = signs * scale - .3
    source.close[:] = 10 * np.cumprod(1 + source.pct / 100, axis=0)
    source.amt[:] = np.linspace(15000, 5000, 70)[:, None]
    source.net[:] = -source.pct * 100 + rng.normal(0, 100, source.pct.shape)
    source.traded = rf._raw_valid(source)
    db = tmp_path / "data.sqlite"
    make_db(db, source)
    raw = rf.load_panel(str(db), None)
    f = rf.build_features(raw)
    rs = rf.Research(raw, f, {}, {})
    research, production = rf.ambush(rs), rf.production_picks(str(db), rs)
    for key in production:
        assert production[key].any(), key
        np.testing.assert_array_equal(research[key]['picks'], production[key], err_msg=key)
