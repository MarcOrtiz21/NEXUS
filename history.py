"""
Persistencia histórica de decisiones NEXUS.

Guarda snapshots auditables en JSONL y un resumen cómodo en CSV.
"""

import csv
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from config import DECISIONS_HISTORY_CSV, DECISIONS_HISTORY_JSONL, PAPER_PORTFOLIO_JSON
from storage_io import append_jsonl, compact_json, json_values, writer_lock
from history_view import load_history_jsonl
from market_calendar import DEFAULT_US_EQUITY_CALENDAR, NY_TZ, parse_utc_timestamp

_HISTORY_IO_LOCK = threading.RLock()


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _price_snapshot(data: Dict[str, Any]) -> Dict[str, float | None]:
    prices = {
        ticker: metrics.get("price")
        for ticker, metrics in data.get("Assets", {}).items()
    }
    eurusd = (data.get("Forex") or {}).get("EURUSD") or {}
    if isinstance(eurusd, dict):
        prices["EURUSD"] = eurusd.get("price")
    return prices


def compact_history_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """Mantiene las incidencias no empresariales y los recuentos de todo el universo."""
    quality = row.get("data_quality")
    if not isinstance(quality, dict):
        return dict(row)
    counts: Dict[str, int] = {}
    failures = {}
    for key, entry in quality.items():
        state = entry.get("status") if isinstance(entry, dict) else None
        state = str(state or "UNKNOWN").upper()
        counts[state] = counts.get(state, 0) + 1
        if state != "OK" and not key.startswith("RotationCompanies."):
            failures[key] = entry
    result = {**row, "data_quality": failures}
    # Una segunda simulación no vuelve a contar solo las incidencias restantes.
    result.setdefault("data_quality_counts", counts)
    return result


def _session_bucket(row: Dict[str, Any]) -> datetime | None:
    stamp = parse_utc_timestamp(row.get("captured_at"))
    calendar = DEFAULT_US_EQUITY_CALENDAR
    if stamp is None or not calendar.covers(stamp.astimezone(NY_TZ).date()):
        return None
    # El cierre anterior identifica el intervalo hasta el siguiente cierre
    # estrictamente posterior (#3), incluidos festivos y sesiones abreviadas.
    return calendar.last_expected_session_close(stamp)


def _history_signature(row: Dict[str, Any]) -> tuple:
    fields = ("action", "macro_action", "operational_action", "operational_pause_reason",
              "actionable", "stale_since", "market_status", "score", "confidence",
              "allocation", "macro_allocation", "forex_action", "gold_bias", "vix",
              "rotation_themes", "data_quality_counts")
    prices = {
        key: round(value, 4) if isinstance(value, (float, int)) else value
        for key, value in (row.get("prices") or {}).items()
    }
    return tuple(row.get(key) for key in fields) + (prices,)


def _same_decision(prior: Dict[str, Any], current: Dict[str, Any]) -> bool:
    bucket = _session_bucket(current)
    if bucket is None or _session_bucket(prior) != bucket or not isinstance(prior.get("prices"), dict):
        return False
    return _history_signature(compact_history_row(prior)) == _history_signature(current)


def build_decision_snapshot(
    data: Dict[str, Any],
    decision,
    news_items: List[Dict[str, Any]],
    market_status: str | None = None,
    rotation: Any = None,
) -> Dict[str, Any]:
    from decision_intelligence import compact_rotation_themes
    from forex_engine import forex_signal, gold_signal

    macro_allocation = decision.macro_allocation or decision.allocation
    vix = data.get("VIX")
    fx = (data.get("Forex") or {}).get("EURUSD") or {}
    uup = (data.get("Assets") or {}).get("UUP") or {}
    gld = (data.get("Assets") or {}).get("GLD") or {}
    fx_sig = forex_signal(fx, uup, news_items)
    gold_sig = gold_signal(
        gld,
        uup,
        vix=vix,
        us10y=data.get("US10Y"),
        cpi_yoy=data.get("CPI_YoY_Pct"),
    )
    return compact_history_row({
        "captured_at": _now_utc_iso(),
        "action": decision.operational_action,
        "macro_action": decision.macro_action,
        "operational_action": decision.operational_action,
        "operational_pause_reason": decision.operational_pause_reason,
        "actionable": getattr(decision, "actionable", True) is not False,
        "stale_since": getattr(decision, "stale_since", None),
        "market_status": market_status,
        "score": decision.score,
        "confidence": decision.confidence,
        "confidence_note": getattr(decision, "confidence_note", None),
        "favored_assets": decision.favored_assets,
        "allocation": decision.allocation,
        "macro_allocation": macro_allocation,
        "asset_scores": decision.asset_scores,
        "rationale": decision.rationale,
        "inputs_used": decision.inputs_used,
        "missing_inputs": decision.missing_inputs,
        "prices": _price_snapshot(data),
        "vix": float(vix) if isinstance(vix, (int, float)) else None,
        "rotation_themes": compact_rotation_themes(rotation),
        "forex_action": fx_sig.get("action"),
        "gold_bias": gold_sig.get("bias"),
        "data_quality": data.get("DataQuality", {}),
        "news_count": len(news_items),
        "news_sources": sorted({item.get("source", "RSS") for item in news_items}),
    })


def export_decision_snapshot(
    data: Dict[str, Any],
    decision,
    news_items: List[Dict[str, Any]],
    jsonl_path: Path = DECISIONS_HISTORY_JSONL,
    csv_path: Path = DECISIONS_HISTORY_CSV,
    market_status: str | None = None,
    rotation: Any = None,
) -> Dict[str, str | bool]:
    snapshot = json_values(build_decision_snapshot(
        data, decision, news_items, market_status=market_status, rotation=rotation
    ))

    row = {
        "captured_at": snapshot["captured_at"],
        "action": snapshot["operational_action"],
        "macro_action": snapshot["macro_action"],
        "operational_action": snapshot["operational_action"],
        "market_status": snapshot.get("market_status"),
        "score": snapshot["score"],
        "confidence": snapshot["confidence"],
        "favored_assets": ", ".join(snapshot["favored_assets"]),
        "allocation": compact_json(snapshot["allocation"]),
        "missing_inputs": ", ".join(snapshot["missing_inputs"]),
        "news_count": snapshot["news_count"],
        "spy_price": snapshot["prices"].get("SPY"),
        "qqq_price": snapshot["prices"].get("QQQ"),
    }
    with _HISTORY_IO_LOCK, writer_lock(jsonl_path):
        previous = load_history_jsonl(path=jsonl_path, limit=1)
        appended = not previous or not _same_decision(previous[-1], snapshot)
        if appended:
            append_jsonl(jsonl_path, snapshot)
            csv_path.parent.mkdir(parents=True, exist_ok=True)
            exists = csv_path.exists() and csv_path.stat().st_size > 0
            with csv_path.open("a", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(row.keys()))
                if not exists:
                    writer.writeheader()
                writer.writerow(row)

        paper_result = None
        if snapshot["actionable"]:
            try:
                from paper_trading import update_paper_portfolio
                paper_result = update_paper_portfolio(decision, snapshot["prices"], captured_at=snapshot["captured_at"])
            except Exception as exc:
                logging.exception("No se pudo actualizar paper trading: %s", exc)

    result = {"jsonl": str(jsonl_path), "csv": str(csv_path), "appended": appended}
    if paper_result:
        result["paper"] = str(PAPER_PORTFOLIO_JSON)
    return result
