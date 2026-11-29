"""Summarize an offline opportunity audit without changing production data or weights."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.analyze_installed_opportunities import stats


def block_interval(frame: pd.DataFrame, column: str, block_days: int = 5) -> dict:
    """Exploratory 95% interval preserving adjacent observed entry days in blocks."""
    sample = frame[["entry_date", column]].copy()
    sample[column] = pd.to_numeric(sample[column], errors="coerce").replace([np.inf, -np.inf], np.nan)
    sample = sample.dropna(subset=[column, "entry_date"])
    daily = sample.groupby("entry_date")[column].agg(["sum", "count"]).sort_index()
    if len(daily) < block_days:
        return {"net_mean_95pct_low": None, "net_mean_95pct_high": None}
    values = daily.to_numpy(dtype=float)
    rng = np.random.default_rng(20261129)
    starts = rng.integers(0, len(values), size=(4000, int(np.ceil(len(values) / block_days))))
    indices = ((starts[:, :, None] + np.arange(block_days)) % len(values)).reshape(4000, -1)[:, :len(values)]
    totals = values[indices].sum(axis=1)
    means = totals[:, 0] / totals[:, 1] - 0.2
    lower, upper = np.quantile(means, [0.025, 0.975])
    return {"net_mean_95pct_low": float(lower), "net_mean_95pct_high": float(upper)}


def summarize(snapshot: Path, output: Path, baseline: Path | None = None) -> dict:
    with sqlite3.connect(snapshot.resolve().as_uri() + "?mode=ro", uri=True) as conn:
        candidates = pd.read_sql_query("SELECT * FROM candidate_dataset", conn)
        recommendations = pd.read_sql_query("SELECT * FROM recommendation_dataset", conn)
    output.mkdir(parents=True, exist_ok=True)
    # Selection was fixed by archived rank before any outcome availability check.
    top = candidates[candidates.item_rank <= 10]
    summaries = []
    for name, frame in (("candidate_pool", candidates), ("archived_top10", top),
                        ("archived_recommendations", recommendations)):
        for horizon in (2, 3, 5, 10):
            allowed = frame[~frame[f"entry_untradeable_{horizon}d"].astype(bool)]
            key = f"recomputed_{horizon}d"
            summaries.append({"population": name, "horizon": horizon,
                              "selected_n": len(frame), "unavailable_n": int(frame[key].isna().sum()),
                              "untradeable_n": int(frame[f"entry_untradeable_{horizon}d"].sum()),
                              **stats(allowed, key), **block_interval(allowed, key, max(5, horizon))})
    summary_frame = pd.DataFrame(summaries)
    summary_frame.to_csv(output / "return_summary.csv", index=False)

    monthly = []
    for name, frame in (("archived_top10", top), ("archived_recommendations", recommendations)):
        for month, group in frame.groupby("month"):
            eligible = group[~group.entry_untradeable.astype(bool)]
            monthly.append({"population": name, "month": month, "selected_n": len(group),
                            "unavailable_n": int(group.recomputed_5d.isna().sum()),
                            **stats(eligible, "recomputed_5d")})
    pd.DataFrame(monthly).to_csv(output / "monthly_5d.csv", index=False)

    # Cross-sectional rank IC by decision day avoids pooling market regimes.
    factors = ["total_score", "s_quantitative", "s_technical", "s_momentum", "s_volume_health",
               "s_liquidity", "s_sector", "s_fundamental", "s_dragon_tiger", "rsi", "chase"]
    ic_rows = []
    eligible = candidates[(candidates.degraded == 0) & ~candidates.entry_untradeable.astype(bool)]
    for day, frame in eligible.groupby("entry_date"):
        for factor in factors:
            sample = frame[[factor, "recomputed_5d"]].apply(pd.to_numeric, errors="coerce")
            sample = sample.replace([np.inf, -np.inf], np.nan).dropna()
            if len(sample) >= 20 and sample[factor].nunique() > 1 and sample.recomputed_5d.nunique() > 1:
                ic = sample[factor].rank().corr(sample.recomputed_5d.rank())
                ic_rows.append({"entry_date": day, "factor": factor, "n": len(sample), "rank_ic": ic})
    daily_ic = pd.DataFrame(ic_rows, columns=["entry_date", "factor", "n", "rank_ic"])
    daily_ic.to_csv(output / "factor_daily_ic.csv", index=False)
    ic_summary = []
    days = sorted(daily_ic.entry_date.unique())
    split = days[len(days) // 2] if days else ""
    for factor, frame in daily_ic.groupby("factor"):
        ic_summary.append({"factor": factor, "days": len(frame), "mean_rank_ic": frame.rank_ic.mean(),
                           "positive_day_pct": (frame.rank_ic > 0).mean() * 100,
                           "first_half_ic": frame.loc[frame.entry_date < split, "rank_ic"].mean(),
                           "second_half_ic": frame.loc[frame.entry_date >= split, "rank_ic"].mean()})
    pd.DataFrame(ic_summary).to_csv(output / "factor_ic_summary.csv", index=False)

    mismatch = recommendations[recommendations.return_5d.notna() & recommendations.recomputed_5d.notna()].copy()
    mismatch["difference_pp"] = mismatch.recomputed_5d - mismatch.return_5d
    mismatch[["report_date", "entry_date", "code", "return_5d", "recomputed_5d", "price_source_5d",
              "difference_pp"]].to_csv(output / "archived_return_comparison.csv", index=False)
    result = {
        "snapshot": str(snapshot), "holding_convention": "next trading open to Nth holding-day close; marks, not guaranteed fills",
        "cost_sensitivity_pct": 0.2,
        "return_summary": summaries,
        "factor_ic": ic_summary,
        "ic_split_entry_date": split,
        "archived_5d_comparable": len(mismatch),
        "archived_5d_difference_gt_0_1pp": int((mismatch.difference_pp.abs() > 0.1).sum()),
        "archived_5d_max_abs_difference_pp": float(mismatch.difference_pp.abs().max()) if len(mismatch) else None,
        "limitations": [
            "Historical archived ranks combine scoring versions; this is not a replay of the repaired complete strategy.",
            "Raw paths have no corporate-action factors; cached paths have no adjustment provenance.",
            "Unavailable outcomes are excluded, and coverage can be selective. Locked-up and zero-volume entries are excluded where observable.",
            "Overlapping holds and repeated securities are not independent trades; no CAGR or Sharpe is inferred.",
            "IC is descriptive on previously inspected history. No thresholds or weights were fitted to these outcomes.",
        ],
    }
    if baseline is not None:
        with sqlite3.connect(baseline.resolve().as_uri() + "?mode=ro", uri=True) as conn:
            old = pd.read_sql_query("SELECT report_date,code,recomputed_5d FROM recommendation_dataset", conn)
        comparison = recommendations[["report_date", "code", "recomputed_5d", "price_source_5d"]].merge(
            old, on=["report_date", "code"], suffixes=("_new", "_old"))
        comparison["difference_pp"] = comparison.recomputed_5d_new - comparison.recomputed_5d_old
        comparison.to_csv(output / "audit_source_fix_comparison.csv", index=False)
        result["source_fix_comparable"] = int(comparison.difference_pp.notna().sum())
        result["source_fix_changed_gt_0_1pp"] = int((comparison.difference_pp.abs() > 0.1).sum())
        result["source_fix_removed_incomplete_paths"] = int((comparison.recomputed_5d_old.notna() & comparison.recomputed_5d_new.isna()).sum())
    # pandas uses NaN for unavailable statistics; emit standard JSON nulls.
    result = json.loads(json.dumps(result, default=lambda v: v.item() if hasattr(v, "item") else str(v)))
    def clean(value):
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()}
        if isinstance(value, list):
            return [clean(v) for v in value]
        if isinstance(value, float) and not np.isfinite(value):
            return None
        return value
    result = clean(result)
    (output / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    print(summary_frame[summary_frame.horizon == 5].round(3).to_string(index=False))
    print(pd.DataFrame(ic_summary).round(4).to_string(index=False))
    print(json.dumps({k: v for k, v in result.items() if k.startswith(("archived_5d", "source_fix"))}, ensure_ascii=False))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    summarize(args.snapshot, args.output_dir, args.baseline)


if __name__ == "__main__":
    main()
