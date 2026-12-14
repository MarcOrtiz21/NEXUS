"""
Payload JSON para la app nativa SwiftUI (NEXUS Native).

Reutiliza el motor Python y expone un contrato estable vía FastAPI.
"""

from __future__ import annotations

import hashlib
import json
import logging

from config import GLOBAL_MARKET_LABELS
from engine_status import enter_phase
from native_alerts import native_alerts
from source_quality_report import news_coverage
from functools import cache
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict

if TYPE_CHECKING:
    from research.pair_capture import PairRecorder

from decision_intelligence import (
    apply_stance_confidence,
    build_fx_gold_digest,
    build_fx_gold_plan,
    build_session_digest,
    build_session_plan,
    classify_market_regime,
    compact_rotation_themes,
    data_quality_summary,
    detect_market_anomalies,
    format_obs_date,
    freshness_layers,
    fx_gold_operational_alignment,
    prior_history_row,
    rotation_operational_alignment,
    score_attribution,
    track_record_thesis,
)
from forex_engine import (
    forex_bidirectional_rates,
    forex_dual_perspective,
    forex_pair_strength,
    forex_signal,
    gold_signal,
)
from gold_calibration import calibrate_live_horizon
from gold_outlook import build_gold_outlook, MODEL_VERSION, model_fingerprint
from gold_backtest import load_gold_backtest_report
from gold_history import gold_change_summary, gold_history_summary, record_gold_snapshot
from gold_demand import build_gold_demand
from gold_validation import settle_predictions_from_prices, validation_summary
from gold_experiment import update_experiment
from history_view import (
    compare_to_prior,
    filter_history_period,
    load_history_jsonl,
    load_history_period,
    summarize_history,
)
from market_calendar import UNVERIFIED_MARKET_LABEL, UNVERIFIED_MARKET_REASON, assess_market_staleness, parse_utc_timestamp
from paper_trading import summarize_paper_trading
from risk_filters.calendar import build_calendar_context, fx_gold_upcoming_events
from risk_filters.news_feed import fx_gold_headlines
from risk_filters.sentiment import aggregate_news_narratives, analyze_news_items
from signal_track_record import evaluate_session_track_record
from user_settings import get_setting, normalize_watchlist
from utils import build_snapshot


def _seconds_until(iso_ts: str | None) -> int | None:
    if not iso_ts:
        return None
    try:
        target = datetime.fromisoformat(str(iso_ts).replace("Z", "+00:00"))
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        return max(0, int((target - datetime.now(timezone.utc)).total_seconds()))
    except Exception:
        return None


def _block_banner(calendar: Dict[str, Any], status: str, decision: Dict[str, Any]) -> Dict[str, Any] | None:
    """Banner accionable cuando hay bloqueo, pausa operativa o datos caducados."""
    should_block = bool(calendar.get("should_block_signals") or calendar.get("should_block"))
    pause = decision.get("operational_pause_reason")
    actionable = decision.get("actionable") is not False
    stale_since = decision.get("stale_since")
    next_event = calendar.get("next_event") or {}
    if not should_block and not pause and str(status).upper() != "BLOCKED" and actionable:
        return None

    # Solo datos caducados o incompletos (sin evento de calendario activo):
    # no fabricar un «Evento macro» ni un bloqueo de calendario inexistente.
    if not should_block and not actionable:
        obs_label = format_obs_date(str(stale_since)) if stale_since else None
        title = (
            f"Datos del {obs_label} — lectura caducada"
            if obs_label
            else f"{pause or 'Datos incompletos'} — sin permiso operativo"
        )
        guidance = (
            pause
            or (
                f"Última sesión disponible: {obs_label}. Se conserva la lectura como referencia sin autorizar entradas."
                if obs_label
                else "Faltan datos críticos para emitir una instrucción vigente. Actualiza para reevaluar."
            )
        )
        return {
            "severity": "STALE",
            "title": title,
            "guidance": guidance,
            "status": status,
            "block_hours": None,
            "event_title": None,
            "event_at": None,
            "countdown_seconds": None,
            "action_hint": decision.get("operational_action") or decision.get("action"),
            "estimated": False,
            "time_quality": None,
            "source": "freshness",
        }

    event_title = next_event.get("title") or "Evento macro"
    event_when = (
        next_event.get("when_utc")
        or next_event.get("date")
        or next_event.get("datetime")
        or next_event.get("when")
    )
    hours = calendar.get("block_hours")
    secs = _seconds_until(event_when)
    if secs is None and isinstance(next_event.get("hours_until"), (int, float)):
        secs = max(0, int(float(next_event["hours_until"]) * 3600))
    guidance = pause or "No abrir posiciones nuevas hasta que levante el filtro de riesgo."
    source = str(calendar.get("source") or next_event.get("source") or "")
    time_quality = str(calendar.get("time_quality") or "")
    if not time_quality:
        time_quality = "oficial" if "fred" in source.lower() else "aproximada"
    estimated = time_quality == "aproximada" and should_block
    if should_block:
        if estimated:
            guidance = (
                f"Ventana aproximada ({hours}h), hora no oficial ({source or 'RSS/manual'}). "
                f"{guidance} Espera al evento «{event_title}» y reevalúa."
            )
        else:
            guidance = (
                f"Calendario activo ({hours}h). {guidance} "
                f"Espera al evento «{event_title}» y reevalúa."
            )
    title = "Ventana aproximada — no forzar entradas" if estimated else "Riesgo activo — no forzar entradas"
    return {
        "severity": "BLOCK",
        "title": title,
        "guidance": guidance,
        "status": status,
        "block_hours": hours,
        "event_title": event_title,
        "event_at": event_when,
        "countdown_seconds": secs,
        "action_hint": decision.get("operational_action") or decision.get("action"),
        "estimated": estimated,
        "time_quality": time_quality,
        "source": source or None,
    }


def _status_chip(status: str, calendar: Dict[str, Any], decision: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Chip único: estado motor + macro si aplica."""
    should_block = bool(calendar.get("should_block_signals") or calendar.get("should_block"))
    hours = calendar.get("block_hours")
    decision = decision or {}
    stale_since = decision.get("stale_since")
    actionable = decision.get("actionable") is not False
    label = str(status or "—")
    if should_block and hours:
        label = f"{status} · Bloqueo {hours}h"
    elif should_block:
        label = f"{status} · Macro"
    elif not actionable and stale_since:
        label = f"{status} · Datos caducados"
    tone = "neutral"
    upper = str(status).upper()
    if upper == "HEALTHY" and not should_block:
        tone = "good"
    elif upper in {"BLOCKED", "PANIC"} or should_block:
        tone = "bad"
    elif upper == "CAUTION" or (not actionable and stale_since):
        tone = "warn"
    return {"label": label, "tone": tone, "status": status, "macro_block": should_block}


def _gold_backtest_snapshot(report: Dict[str, Any]) -> Dict[str, Any]:
    """La pantalla conserva métricas/gates; el endpoint de detalle ofrece muestras.

    No modificar el objeto que ya usa el motor para calibración/gates.
    """
    return {key: value for key, value in report.items() if key not in {"samples", "live_calibration"}}


def _history_snapshot(summary: Dict[str, Any]) -> Dict[str, Any]:
    """Conservar todos los periodos y puntos; no repetir la calidad por símbolo."""
    slim = dict(summary)
    for key in ("latest", "prior"):
        row = summary.get(key)
        if not isinstance(row, dict) or not isinstance(row.get("data_quality"), dict):
            continue
        compact = dict(row)
        counts: Dict[str, int] = {}
        for record in compact.pop("data_quality").values():
            if isinstance(record, dict):
                status = str(record.get("status") or "UNKNOWN")
                counts[status] = counts.get(status, 0) + 1
        compact.setdefault("data_quality_counts", counts)
        slim[key] = compact
    return slim


def _trim_sparklines(sparklines: Any, limit: int = 42) -> Dict[str, list]:
    """Keep mini-chart history bounded in the frequently requested snapshot."""
    if not isinstance(sparklines, dict):
        return {}
    return {
        str(ticker): points[-limit:]
        for ticker, points in sparklines.items()
        if isinstance(points, list)
    }


def _gold_capture_context(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Detecta recapturas posteriores a eventos macro relevantes para el oro."""
    relevant_terms = (
        "cpi", "inflation", "pce", "payroll", "employment", "unemployment",
        "fomc", "federal reserve", "fed rate", "nóminas", "empleo", "inflación",
    )
    for event in events:
        hours = event.get("hours_until")
        title = str(event.get("title") or "").strip()
        if (
            title
            and isinstance(hours, (int, float))
            and -48 <= float(hours) <= 0
            and any(term in title.lower() for term in relevant_terms)
        ):
            return {"trigger_event": title}
    return {}


def native_content_hash(snapshot: Dict[str, Any]) -> str:
    """Firma de lo que puede cambiar la lectura, no de cuándo se volvió a servir.

    Incluye los precios de todas las series visibles y los datos operativos.
    La edad, los contadores de segundos y las fechas de recepción no deben por
    sí solos invalidar una lectura. Los cambios de vigencia sí la invalidan.
    """
    def stable(value):
        if isinstance(value, dict):
            return {str(k): stable(v) for k, v in value.items() if k not in {
                "age_seconds", "age_label", "captured_at_utc", "countdown_seconds", "hours_until",
                "generated_at", "fetched_at", "checked_at_utc", "updated_at_utc",
            }}
        if isinstance(value, (tuple, list)):
            return [stable(v) for v in value]
        return value

    content = {key: snapshot.get(key) for key in (
        "status", "decision", "settings", "watchlist", "market", "assets", "global_markets",
        "forex", "rotation", "calendar", "block_banner", "session_plan", "track_record",
        "session_digest", "fx_digest",
    )}
    content["alerts"] = [{k: v for k, v in row.items() if k != "when_utc"}
                         for row in (snapshot.get("alerts") or []) if isinstance(row, dict)]
    content["layers"] = (snapshot.get("freshness") or {}).get("layers")
    content["news"] = [{k: v for k, v in row.items() if k != "captured_at"}
                       for row in (snapshot.get("news") or {}).get("items", []) if isinstance(row, dict)]
    content["news_coverage"] = (snapshot.get("news") or {}).get("coverage")
    content["sentiment"] = (snapshot.get("news") or {}).get("sentiment")
    content["gold"] = {key: (snapshot.get("gold") or {}).get(key) for key in (
        "outlook", "demand", "positioning", "history", "change", "experiment", "revisions",
    )}
    content["history"] = {k: (snapshot.get("history") or {}).get(k) for k in ("count", "latest", "action_changes")}
    content["paper"] = {k: (snapshot.get("paper") or {}).get(k) for k in (
        "trade_count", "valuation_count", "risk_summary", "latest",
    )}
    payload = stable(content)
    # Las velas no llevan la hora de recepción. Evitar recorrerlas dos veces en Python.
    payload["sparklines"] = snapshot.get("sparklines")
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def build_native_snapshot(
    *, export: bool = False, automatic: bool = False, pair_recorder: PairRecorder | None = None,
) -> Dict[str, Any]:
    # El motor calibra con las 80 últimas previas. Al exportar actualiza este
    # mismo lote con la fila confirmada; la vista conserva 120 y el informe 180 días.
    @cache
    def read_history():
        return load_history_jsonl(for_snapshot=True)

    # Carga diferida: no fijar la calibración antes de la descarga de mercado.
    shadow = {"pair_recorder": pair_recorder} if pair_recorder is not None else {}
    raw = build_snapshot(use_news=True, export=export, automatic=automatic, history_loader=read_history, **shadow)
    history_batch = read_history()
    enter_phase("report")
    data = raw["data"]
    decision = dict(raw.get("decision_dict") or {})
    freshness_reason = None
    if not isinstance(decision.get("actionable"), bool):
        staleness = assess_market_staleness(data, now=parse_utc_timestamp(raw.get("captured_at_utc")))
        freshness_reason = staleness["reason"]
        decision["actionable"] = freshness_reason is None and not bool(decision.get("missing_inputs"))
        if staleness["is_stale"] and not decision.get("stale_since"):
            decision["stale_since"] = staleness["stale_since"]
        else:
            decision.setdefault("stale_since", None)
    else:
        decision.setdefault("stale_since", None)
    if decision["actionable"] is False and not decision.get("operational_pause_reason"):
        obs_label = format_obs_date(str(decision["stale_since"])) if decision.get("stale_since") else None
        decision["operational_pause_reason"] = (
            f"Datos de mercado caducados (desde {obs_label})"
            if obs_label
            else UNVERIFIED_MARKET_LABEL if freshness_reason == UNVERIFIED_MARKET_REASON else "Datos críticos incompletos"
        )
    news_items = raw.get("news_items") or []
    calendar = raw.get("calendar") or {}
    events_detail = calendar.get("events_detail") or []
    upcoming = [
        event for event in events_detail
        if isinstance(event.get("hours_until"), (int, float)) and 0 <= float(event["hours_until"]) <= 72
    ][:8]
    fx_upcoming = fx_gold_upcoming_events(events_detail)
    sentiment = analyze_news_items(news_items)

    fx = (data.get("Forex") or {}).get("EURUSD") or {}
    uup = (data.get("Assets") or {}).get("UUP") or {}
    gld = (data.get("Assets") or {}).get("GLD") or {}
    fx_sig = forex_signal(fx, uup, news_items)
    dual = forex_dual_perspective(fx_sig)
    rates = forex_bidirectional_rates(fx)
    strength = forex_pair_strength(fx, uup)
    gold_sig = gold_signal(
        gld,
        uup,
        vix=data.get("VIX"),
        us10y=data.get("US10Y"),
        cpi_yoy=data.get("CPI_YoY_Pct"),
        real_yield_10y=data.get("Real_Yield_10Y_Pct"),
    )
    gold_backtest = load_gold_backtest_report()
    positioning_gate = (gold_backtest.get("feature_gates") or {}).get("positioning")
    data["CFTC_Positioning_Model_Eligible"] = positioning_gate == "ENABLED"
    holdings_gate = (gold_backtest.get("feature_gates") or {}).get("etf_holdings")
    data["GLD_Holdings_Model_Eligible"] = holdings_gate == "ENABLED"
    if isinstance(data.get("GoldETFHoldings"), dict):
        data["GoldETFHoldings"] = {**data["GoldETFHoldings"], "score_enabled": data["GLD_Holdings_Model_Eligible"]}
    gold_outlook = build_gold_outlook(data, gld, uup)
    calibrations = gold_backtest.get("live_calibration") or {}
    for key, horizon in (("short_term", "21"), ("medium_term", "63")):
        params = calibrations.get(horizon) or {}
        gold_outlook[key] = calibrate_live_horizon(
            gold_outlook[key], params, eligible=bool(params.get("eligible"))
        )
    history_write = None
    if export:
        try:
            history_write = record_gold_snapshot(
                data,
                gold_outlook,
                captured_at=raw.get("captured_at_utc"),
                capture_context=_gold_capture_context(events_detail),
            )
            gold_points = (data.get("PriceSparklines") or {}).get("GLD") or []
            price_rows = [
                (point.get("date"), point.get("close", point.get("value")))
                for point in gold_points
                if isinstance(point, dict) and point.get("date")
                and point.get("close", point.get("value")) is not None
            ]
            history_write["outcomes_settled"] = settle_predictions_from_prices(price_rows)
        except Exception as exc:
            # La persistencia del modelo nunca debe impedir abrir o actualizar
            # la estación de trabajo.
            logging.exception("No se pudo persistir la perspectiva del oro: %s", exc)
            history_write = {"error": str(exc)}
    gold_history = gold_history_summary(model_version=MODEL_VERSION, model_fingerprint=model_fingerprint())
    gold_change = gold_change_summary(
        gold_outlook,
        captured_at=raw.get("captured_at_utc"),
    )
    gold_history["validation"] = {
        "short": validation_summary(horizon_days=21, model_version=MODEL_VERSION, model_fingerprint=model_fingerprint()),
        "medium": validation_summary(horizon_days=63, model_version=MODEL_VERSION, model_fingerprint=model_fingerprint()),
    }
    if history_write is not None:
        gold_history["last_write"] = history_write
    try:
        gold_experiment = update_experiment(gold_outlook, persist=export)
    except Exception:
        logging.exception("No se pudo consultar el experimento de oro")
        gold_experiment = {"status": "UNAVAILABLE", "score_enabled": False, "horizons": []}

    history_rows = history_batch[-120:]
    history = summarize_history(limit=120, rows=history_rows)
    comparison = compare_to_prior(history_rows)
    rotation_dict = raw.get("rotation_dict") or {}
    appended = (raw.get("export_paths") or {}).get("appended")
    prior_row = prior_history_row(history_rows, exported=export, appended=appended)
    baseline_kind = "none" if prior_row is None else (
        "earlier_saved" if export and appended is not False else "last_saved"
    )
    session_digest = build_session_digest(
        {
            "captured_at": raw.get("captured_at_utc"),
            "score": decision.get("score"),
            "operational_action": decision.get("operational_action") or decision.get("action"),
            "vix": data.get("VIX"),
            "rotation_themes": compact_rotation_themes(rotation_dict),
        },
        prior_row,
    )
    fx_digest = build_fx_gold_digest(
        {
            "eurusd": fx.get("price"),
            "gld": gld.get("price"),
            "forex_action": fx_sig.get("action"),
            "gold_bias": gold_sig.get("bias"),
        },
        prior_row,
    )
    session_digest["baseline_kind"] = baseline_kind
    fx_digest["baseline_kind"] = baseline_kind
    rotation_alignment = rotation_operational_alignment(decision, rotation_dict, calendar)
    fx_alignment = fx_gold_operational_alignment(decision, calendar, fx_sig, gold_sig)
    fx_plan = build_fx_gold_plan(decision, calendar, fx_sig, gold_sig)
    if not decision.get("confidence_note"):
        apply_stance_confidence(decision, data, calendar)
    decision["confidence_basis"] = "data_quality"
    session_plan = build_session_plan(decision, calendar, fx_sig, gold_sig)
    headlines = fx_gold_headlines(news_items)
    period_rows = load_history_period("90d", rows=history_batch)
    history_periods = {
        period: summarize_history(
            period=period,
            max_points=120,
            rows=filter_history_period(period_rows, period),
        )
        for period in ("7d", "30d", "90d")
    }
    track_record = raw.get("track_record") or {}
    if track_record.get("method") != "spy_session_closes" or "samples" in track_record:
        track_record = evaluate_session_track_record(rows=history_batch)
    freshness = freshness_layers(data)

    sources = sorted({str(item.get("source") or "RSS") for item in news_items})
    snapshot = {
        "schema": "nexus.native.v1",
        "captured_at_utc": raw.get("captured_at_utc"),
        "settings": {
            "refresh_interval_seconds": get_setting("refresh_interval_seconds"),
            "calendar_block_hours": get_setting("calendar_block_hours"),
            "calendar_blocks_signals": get_setting("calendar_blocks_signals"),
            "sentiment_blocks_signals": get_setting("sentiment_blocks_signals"),
            "macos_notifications": get_setting("macos_notifications"),
            "last_view": get_setting("last_view"),
        },
        "audit": {
            "exported": export,
            "captured_at_utc": raw.get("captured_at_utc"),
            "cache_age_seconds": data.get("_cache_age_seconds"),
        },
        "status": raw.get("status_value"),
        "alerts": native_alerts(raw),
        "status_chip": _status_chip(str(raw.get("status_value")), calendar, decision),
        "block_banner": _block_banner(calendar, str(raw.get("status_value")), decision),
        "decision": decision,
        "intelligence": {
            "regime": classify_market_regime(data),
            "score_attribution": score_attribution(data, decision),
            "anomalies": detect_market_anomalies(data),
            "data_quality": data_quality_summary(data),
            **({"daily_references": data["DailyReferences"]} if data.get("DailyReferences") else {}),
            "freshness": freshness,
            "track_thesis": track_record_thesis(track_record),
        },
        "freshness": freshness,
        "session_plan": session_plan,
        "session_digest": session_digest,
        "fx_digest": fx_digest,
        "rotation_alignment": rotation_alignment,
        "fx_alignment": fx_alignment,
        "rotation": rotation_dict,
        "calendar": {
            "should_block": bool(calendar.get("should_block_signals")),
            "block_hours": calendar.get("block_hours"),
            "next_event": calendar.get("next_event"),
            "confidence": calendar.get("confidence"),
            "source": calendar.get("source"),
            "time_quality": calendar.get("time_quality"),
            "estimated_window": calendar.get("time_quality") == "aproximada",
            "upcoming": upcoming,
            "fx_upcoming": fx_upcoming,
            "gold_upcoming": calendar.get("gold_events_30d") or fx_upcoming,
            "context": build_calendar_context(calendar),
        },
        "watchlist": normalize_watchlist(get_setting("watchlist")),
        "sparklines": _trim_sparklines(data.get("PriceSparklines")),
        "market": {
            "VIX": data.get("VIX"),
            "VIX_MA5": data.get("VIX_MA5"),
            "VIX_MA10": data.get("VIX_MA10"),
            "VIX_MA20": data.get("VIX_MA20"),
            "US10Y": data.get("US10Y"),
            "US2Y": data.get("US2Y"),
            "Yield_Curve_Spread": data.get("Yield_Curve_Spread"),
            "CPI_YoY_Pct": data.get("CPI_YoY_Pct"),
            "CPI_MoM_Pct": data.get("CPI_MoM_Pct"),
            "CPI_3M_Annualized_Pct": data.get("CPI_3M_Annualized_Pct"),
            "Core_CPI_MoM_Pct": data.get("Core_CPI_MoM_Pct"),
            "Core_CPI_3M_Annualized_Pct": data.get("Core_CPI_3M_Annualized_Pct"),
            "Core_CPI_YoY_Pct": data.get("Core_CPI_YoY_Pct"),
            "PCE_MoM_Pct": data.get("PCE_MoM_Pct"),
            "PCE_3M_Annualized_Pct": data.get("PCE_3M_Annualized_Pct"),
            "PCE_YoY_Pct": data.get("PCE_YoY_Pct"),
            "Core_PCE_MoM_Pct": data.get("Core_PCE_MoM_Pct"),
            "Core_PCE_3M_Annualized_Pct": data.get("Core_PCE_3M_Annualized_Pct"),
            "Core_PCE_YoY_Pct": data.get("Core_PCE_YoY_Pct"),
            "Energy_CPI_MoM_Pct": data.get("Energy_CPI_MoM_Pct"),
            "Energy_CPI_YoY_Pct": data.get("Energy_CPI_YoY_Pct"),
            "Real_Yield_10Y_Pct": data.get("Real_Yield_10Y_Pct"),
            "Real_Yield_10Y_1M_Change_Pp": data.get("Real_Yield_10Y_1M_Change_Pp"),
            "Breakeven_10Y_Pct": data.get("Breakeven_10Y_Pct"),
            "WTI_Price": data.get("WTI_Price"),
            "WTI_1M_Change_Pct": data.get("WTI_1M_Change_Pct"),
            "Unemployment_Rate_Pct": data.get("Unemployment_Rate_Pct"),
            "Unemployment_1M_Change_Pp": data.get("Unemployment_1M_Change_Pp"),
            "Payrolls_1M_Change_Thousands": data.get("Payrolls_1M_Change_Thousands"),
            "Industrial_Production_MoM_Pct": data.get("Industrial_Production_MoM_Pct"),
            "Correlation_Proxy": data.get("Correlation_Proxy"),
            "M2_Change_Pct": data.get("M2_Change_Pct"),
            "China_M2_YoY_Pct": data.get("China_M2_YoY_Pct"),
            "PE_Forward": data.get("PE_Forward"),
            "PE_Forward_Percentile": data.get("PE_Forward_Percentile"),
            "PE_Trailing": data.get("PE_Trailing"),
        },
        "assets": data.get("Assets") or {},
        "global_markets": data.get("GlobalMarkets") or {},
        "global_market_labels": GLOBAL_MARKET_LABELS,
        "forex": {
            "EURUSD": fx,
            "signal": fx_sig,
            "dual": dual,
            "rates": rates,
            "strength": strength,
            "plan": fx_plan,
            "headlines": headlines,
        },
        "gold": {
            "GLD": gld,
            "label": "Oro (GLD)",
            "signal": gold_sig,
            "outlook": gold_outlook,
            "positioning": data.get("GoldCFTC") or {},
            "demand": build_gold_demand(
                data.get("GoldOfficialDemand") or {},
                (data.get("PriceSparklines") or {}).get("GLD") or [],
                data.get("GoldETFHoldings"),
            ),
            "history": gold_history,
            "change": gold_change,
            "backtest": _gold_backtest_snapshot(gold_backtest),
            "revisions": data.get("GoldRevisions") or {},
            "experiment": gold_experiment,
        },
        "news": {
            "coverage": news_coverage(news_items),
            "items": news_items[:40],
            "count": len(news_items),
            "sources": sources,
            "linkage": {
                "method": "explicit_keyword_heuristic",
                "causal": False,
                "note": "Empresa por nombre o ticker. Fed/CPI/NFP son eventos. Resultados o IA no cuelgan un titular de un cesto.",
            },
            "narratives": aggregate_news_narratives(news_items),
            "sentiment": {
                "dominant": sentiment.get("dominant_sentiment"),
                "details": sentiment.get("details"),
                "panic_score": sentiment.get("panic_score"),
            },
        },
        "history": _history_snapshot(history),
        "comparison": _history_snapshot(comparison),
        "history_periods": {period: _history_snapshot(view) for period, view in history_periods.items()},
        "asset_ranking": comparison.get("asset_ranking", []),
        "change_attribution": comparison.get("attribution"),
        "paper": summarize_paper_trading(limit=40),
        "track_record": track_record,
    }
    snapshot["audit"]["snapshot_hash"] = native_content_hash(snapshot)
    return snapshot
