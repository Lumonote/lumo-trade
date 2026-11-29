"""Price-basis provenance. Unknown legacy cache is never silently certified."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pandas as pd
import numpy as np


def stamp_prices(df: pd.DataFrame, source: str, adjustment: str, *, amount_unit="元", volume_unit="股") -> pd.DataFrame:
    """Stamp a single provider response, before any merge with cached prices."""
    result = df.copy()
    result.attrs["price_provenance"] = {
        "source": source, "adjustment": adjustment,
        "batch_id": uuid4().hex,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    result.attrs.update(amount_unit=amount_unit, volume_unit=volume_unit)
    return result


def price_basis_status(df: pd.DataFrame) -> dict:
    provenance = dict(getattr(df, "attrs", {}).get("price_provenance") or {})
    source = str(provenance.get('source') or '').strip().lower()
    try:
        fetched_at_valid = pd.notna(pd.Timestamp(provenance.get('fetched_at')))
    except (TypeError, ValueError):
        fetched_at_valid = False
    valid = False
    if df is not None and not df.empty and all(k in df for k in ("open","high","low","close")):
        values = df[["open","high","low","close"]].apply(pd.to_numeric,errors="coerce")
        valid = bool(np.isfinite(values).all().all() and (values > 0).all().all()
                     and (values.high >= values[["open","close","low"]].max(axis=1)).all()
                     and (values.low <= values[["open","close","high"]].min(axis=1)).all())
    verified = bool(valid and
        df is not None and not df.empty and source not in {'', 'unknown', 'legacy', 'unverified'}
        and provenance.get("adjustment") in {"qfq", "hfq"}
        and provenance.get("batch_id") and fetched_at_valid
        and not provenance.get("mixed")
    )
    return {**provenance, "verified": verified,
            "reason": "single_adjusted_provider_batch" if verified else
            "missing_or_mixed_adjustment_provenance"}
