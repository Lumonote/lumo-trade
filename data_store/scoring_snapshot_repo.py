"""Immutable, JSON-only score inputs; old final scores are not raw inputs."""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd

from data_store.connection import get_conn
from data_store.price_provenance import price_basis_status


def encode(value):
    if isinstance(value, pd.DataFrame):
        return {"__frame__": True, "columns": list(value.columns),
                "records": encode(value.to_dict("records")), "attrs": encode(value.attrs)}
    if isinstance(value, dict):
        return {str(k): encode(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, np.ndarray, pd.Series)):
        return [encode(v) for v in value]
    if isinstance(value, (date, datetime, pd.Timestamp)):
        return value.isoformat()
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, (np.integer, int)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        return float(value) if math.isfinite(value) else None
    if value is None or isinstance(value, str):
        return value
    raise TypeError(f"Unsupported snapshot value: {type(value).__name__}")


def decode(value):
    if isinstance(value, dict) and value.get("__frame__") is True:
        frame = pd.DataFrame(value["records"], columns=value["columns"])
        for col in ("timestamps", "timestamp", "date", "trade_date"):
            if col in frame:
                frame[col] = pd.to_datetime(frame[col])
        frame.attrs.update(value.get("attrs") or {})
        return frame
    if isinstance(value, dict):
        return {k: decode(v) for k, v in value.items()}
    if isinstance(value, list):
        return [decode(v) for v in value]
    return value


def snapshot_hash(snapshot):
    payload = {k: v for k, v in snapshot.items() if k != "content_hash"}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def build_snapshot(stock_code, historical_data, fundamental_data, market_data, global_hot_news):
    return {
        "schema_version": 1, "stock_code": str(stock_code),
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "inputs": encode({"historical_data": historical_data, "fundamental_data": fundamental_data,
                          "market_data": market_data, "global_hot_news": global_hot_news}),
        "price_basis": price_basis_status(historical_data),
        "replayable": False, "reason": "component_capture_pending",
    }


def save_for_run(conn, run_id, code, snapshot):
    if not snapshot:
        return
    snapshot = encode(snapshot)
    digest = snapshot_hash(snapshot)
    if snapshot.get("content_hash") != digest:
        raise ValueError("Score snapshot integrity mismatch")
    conn.execute(
        "INSERT OR IGNORE INTO opportunity_input_snapshot VALUES(?,?,?,?,?,?)",
        (run_id, code, snapshot["captured_at"], snapshot["schema_version"], digest,
         json.dumps(snapshot, ensure_ascii=False, allow_nan=False, separators=(",", ":"))),
    )


def load_for_run(run_id):
    rows = get_conn().execute(
        "SELECT code, payload_json FROM opportunity_input_snapshot WHERE run_id=? ORDER BY code",
        (run_id,),
    ).fetchall()
    return {r["code"]: json.loads(r["payload_json"]) for r in rows}
