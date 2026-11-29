#!/usr/bin/env python3
"""Recover dated local facts into a separate database, with an explicit coverage report.

No value is inferred from an archived final score. Optional fetches use existing
providers; failures and unavailable credentials leave missing data, never zeros.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def recover(source, target):
    from data_store.schema import migrate
    source, target = Path(source).resolve(), Path(target).resolve()
    if source == target or target.exists():
        raise ValueError("Recovery requires a new, separate output database")
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.row_factory = sqlite3.Row
        src.execute("BEGIN")
        migrate(dst)
        fields = {r[1] for r in dst.execute("PRAGMA table_info(daily_basic)")}
        recovered = 0
        cache_sources = []
        source_tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ("daily_basic", "financial_statement", "financial_statement_version"):
            if table not in source_tables:
                continue
            columns = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
            placeholders = ','.join('?' for _ in columns)
            dst.executemany(f"INSERT OR IGNORE INTO {table}({','.join(columns)}) VALUES({placeholders})",
                            (tuple(r) for r in src.execute(f"SELECT {','.join(columns)} FROM {table}")))
        if "kv_cache" in source_tables:
            for row in src.execute("SELECT key,payload FROM kv_cache WHERE namespace='market_capital' "
                                   "AND key LIKE 'raw:daily_basic:%' ORDER BY key"):
                items = json.loads(row["payload"])
                if not isinstance(items, list):
                    continue
                accepted = 0
                for item in items:
                    if not isinstance(item, dict) or not item.get("ts_code") or not item.get("trade_date"):
                        continue
                    dated = str(item["trade_date"]).replace('-', '')
                    if dated != row["key"].rsplit(':',1)[-1].replace('-', ''):
                        continue
                    values = {k: v for k,v in item.items() if k in fields and v is not None}
                    columns = list(values)
                    dst.execute(f"INSERT INTO daily_basic({','.join(columns)}) "
                                f"VALUES({','.join('?' for _ in columns)}) "
                                "ON CONFLICT(ts_code,trade_date) DO NOTHING", tuple(values.values()))
                    accepted += 1
                recovered += accepted
                cache_sources.append({"key":row["key"],"accepted_rows":accepted,
                                      "sha256":hashlib.sha256(row["payload"].encode()).hexdigest()})
        dst.commit()
        coverage = dict(zip(("daily_basic_rows","daily_basic_days","pe_rows","market_cap_rows","turnover_rows"),
                       dst.execute("SELECT COUNT(*),COUNT(DISTINCT trade_date),COUNT(pe_ttm),COUNT(circ_mv),"
                                   "COUNT(turnover_rate) FROM daily_basic").fetchone()))
        coverage["dated_financial_versions"] = dst.execute("SELECT COUNT(*) FROM financial_statement_version").fetchone()[0]
        coverage["source_db"] = str(source)
        coverage["output_db"] = str(target)
        coverage["cache_sources"] = cache_sources
        coverage["full_strategy_replay_ready"] = False
        coverage["missing_requirements"] = [
            "original scoring snapshots for past runs", "complete point-in-time financial/valuation inputs",
            "verified adjustment basis and complete market/exit coverage",
        ]
    return coverage


def fetch_inputs(target, codes, start, end):
    from data_store import connection, daily_basic_repo, financial_statements_repo, ohlcv_repo, tushare_client
    from data_store.ohlcv_fetch import fetch_daily
    from analysis.financial_statements_provider import fetch_three_statements
    from unittest.mock import patch
    import os
    results = []
    with patch.dict(os.environ, {"KRONOS_SQLITE_PATH": str(target)}):
        connection.reset_for_testing()
        try:
            pro = tushare_client.get_pro()
            for code in codes:
                record = {"code":code, "daily_basic_rows":0, "ohlcv_rows":0, "financial_rows":0, "failures":[]}
                bars = fetch_daily(code, start.replace('-', ''), end.replace('-', ''))
                if not bars.empty:
                    record["ohlcv_rows"] = ohlcv_repo.upsert_df(code, "1d", bars)
                else:
                    record["failures"].append("adjusted_price_provider_unavailable")
                if pro is None:
                    record["failures"].append("daily_basic_provider_not_configured")
                else:
                    try:
                        frame = pro.daily_basic(ts_code=tushare_client.to_ts_code(code),
                                                start_date=start.replace('-', ''),end_date=end.replace('-', ''))
                        record["daily_basic_rows"] = daily_basic_repo.upsert_df(frame)
                        if not record["daily_basic_rows"]:
                            record["failures"].append("daily_basic_provider_empty")
                    except Exception as exc:
                        record["failures"].append(type(exc).__name__)
                financial = fetch_three_statements(code)
                for kind in financial_statements_repo.STATEMENT_TYPES:
                    record["financial_rows"] += financial_statements_repo.save_statements(
                        code, kind, financial.get(kind) or [], source=financial.get("source"))
                if not record["financial_rows"]:
                    record["failures"].append("financial_provider_unavailable")
                results.append(record)
        finally:
            connection.reset_for_testing()
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--fetch-codes", default="", help="Optional comma-separated provider requests")
    parser.add_argument("--start", default="2026-02-01")
    parser.add_argument("--end", default="2026-11-29")
    args = parser.parse_args()
    coverage = recover(args.source, args.output)
    if args.fetch_codes:
        coverage["fetch_attempts"] = fetch_inputs(args.output, args.fetch_codes.split(','), args.start, args.end)
    path = Path(args.output).with_suffix('.coverage.json')
    path.write_text(json.dumps(coverage, ensure_ascii=False,indent=2))
    print(json.dumps({k:v for k,v in coverage.items() if k != 'cache_sources'}, ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()
