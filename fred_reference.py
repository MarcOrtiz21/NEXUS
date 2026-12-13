"""Publishable daily references, intentionally separate from operating prices."""

import math
from datetime import date

SERIES = {
    "VIXCLS": ("VIX", "index", "CBOE · FRED:VIXCLS", "daily_close"),
    "DGS10": ("US10Y", "percent", "Federal Reserve H.15 · FRED:DGS10", "daily_observation"),
}


def daily_reference(
    series_id: str,
    rows: list[dict] | None,
    *,
    primary_value: object,
    primary_status: str,
    as_of: date,
    max_age_days: int,
) -> dict | None:
    """Return one dated reference if the primary feed explicitly failed.

    Not a replacement quote, spread input, market freshness or operational
    flag. Callers must store this only in an informational namespace.
    """
    if (
        series_id not in SERIES
        or primary_value is not None
        or primary_status not in {"MISSING", "ERROR", "INVALID"}
        or max_age_days < 0
    ):
        return None

    values: dict[date, set[float]] = {}
    for row in rows or ():
        if not isinstance(row, dict):
            continue
        stamp, raw = row.get("date"), row.get("value")
        if not isinstance(stamp, str) or not isinstance(raw, (int, float, str)) or isinstance(raw, bool):
            continue
        try:
            observed = date.fromisoformat(stamp)
            value = float(raw)
        except (ValueError, OverflowError):
            continue
        if observed.isoformat() != stamp or not 0 <= (as_of - observed).days <= max_age_days:
            continue
        if not math.isfinite(value) or (series_id == "VIXCLS" and value <= 0):
            continue
        values.setdefault(observed, set()).add(value)
    if not values:
        return None

    observed = max(values)
    candidates = values[observed]
    if len(candidates) != 1:
        return None
    metric, unit, attribution, kind = SERIES[series_id]
    return {
        "metric": metric,
        "value": next(iter(candidates)),
        "unit": unit,
        "source": attribution,
        "series_id": series_id,
        "kind": kind,
        "observed_date": observed.isoformat(),
        "reference_only": True,
    }
