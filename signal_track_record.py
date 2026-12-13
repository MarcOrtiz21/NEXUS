"""
Validación retrospectiva de señales NEXUS frente a SPY.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections import Counter, deque
from collections.abc import Iterable
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List

from config import (
    HISTORY_CALIBRATION_MIN_SAMPLES,
    TRACK_RECORD_SESSIONS,
    TRACK_RECORD_WINDOW_DAYS,
    VIX_CALM_THRESHOLD,
    VIX_ELEVATED_THRESHOLD,
    VIX_PANIC_THRESHOLD,
    normalize_action,
)
from history_view import iter_history_jsonl, load_history_jsonl
from market_calendar import (
    DEFAULT_US_EQUITY_CALENDAR, NY_TZ, USEquityCalendar, parse_observation_date, parse_utc_timestamp, to_utc,
)

BUY_ACTIONS = {"COMPRAR", "COMPRAR PARCIAL"}
DEFENSIVE_ACTIONS = {"ESPERAR", "REDUCIR RIESGO"}


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _action_label(row: Dict[str, Any], layer: str = "operational") -> str:
    if layer == "macro":
        raw = row.get("macro_action") or row.get("action") or "DESCONOCIDO"
    else:
        raw = row.get("operational_action") or row.get("action") or "DESCONOCIDO"
    return normalize_action(raw)


def _forward_return(rows: List[Dict[str, Any]], start_idx: int, forward_days: int) -> float | None:
    start = rows[start_idx]
    start_price = start.get("prices", {}).get("SPY")
    start_ts = _parse_ts(start.get("captured_at"))
    if start_price in (None, 0) or start_ts is None:
        return None

    target_ts = start_ts.timestamp() + forward_days * 86400
    best_idx = None
    best_delta = None
    max_gap_seconds = max(3 * 86400, int(forward_days * 0.2 * 86400))
    for idx in range(start_idx + 1, len(rows)):
        later = rows[idx]
        later_ts = _parse_ts(later.get("captured_at"))
        later_price = later.get("prices", {}).get("SPY")
        if later_ts is None or later_price in (None, 0):
            continue
        delta = later_ts.timestamp() - target_ts
        if delta < 0 or later_ts.timestamp() < start_ts.timestamp():
            continue
        if delta > max_gap_seconds:
            continue
        if best_delta is None or delta < best_delta:
            best_delta = delta
            best_idx = idx

    if best_idx is None:
        return None

    end_price = rows[best_idx]["prices"]["SPY"]
    return round(((end_price / start_price) - 1) * 100, 2)


def _vix_bucket(vix: Any) -> str | None:
    if not isinstance(vix, (int, float)):
        return None
    if vix >= VIX_PANIC_THRESHOLD:
        return "estres"
    if vix >= VIX_ELEVATED_THRESHOLD:
        return "cautela"
    if vix < VIX_CALM_THRESHOLD:
        return "calma"
    return "normal"


def _vix_bucket_stats(samples: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for item in samples:
        if item.get("macro_action") not in BUY_ACTIONS:
            continue
        bucket = _vix_bucket(item.get("vix"))
        if bucket is None:
            continue
        grouped.setdefault(bucket, []).append(item)
    stats: Dict[str, Dict[str, Any]] = {}
    for name, items in grouped.items():
        hits = sum(1 for item in items if item.get("macro_correct"))
        stats[name] = {
            "count": len(items),
            "hit_rate_pct": round(hits / len(items) * 100, 1) if items else None,
        }
    return stats


def _horizon_public(summary: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "forward_days": summary.get("forward_days"),
        "sample_size": summary.get("sample_size"),
        "independent_sample_size": summary.get("independent_sample_size"),
        "macro_buy_count": summary.get("macro_buy_count"),
        "independent_macro_buy_count": summary.get("independent_macro_buy_count"),
        "macro_buy_hit_rate_pct": summary.get("macro_buy_hit_rate_pct"),
        "independent_macro_buy_hit_rate_pct": summary.get("independent_macro_buy_hit_rate_pct"),
        "macro_buy_avg_return_pct": summary.get("macro_buy_avg_return_pct"),
        "defensive_count": summary.get("defensive_count"),
        "defensive_hit_rate_pct": summary.get("defensive_hit_rate_pct"),
    }


def _summarize_horizon(rows: List[Dict[str, Any]], forward_days: int) -> Dict[str, Any]:
    # Las lecturas de referencia sirven para auditoría, no como señal ni
    # como precio de liquidación: su cierre también podría estar caducado.
    rows = [row for row in rows if row.get("actionable") is not False]
    evaluated: List[Dict[str, Any]] = []
    for idx in range(len(rows) - 1):
        fwd = _forward_return(rows, idx, forward_days)
        if fwd is None:
            continue
        row = rows[idx]
        macro_action = _action_label(row, "macro")
        operational_action = _action_label(row, "operational")
        evaluated.append({
            "captured_at": row.get("captured_at"),
            "macro_action": macro_action,
            "operational_action": operational_action,
            "score": row.get("score"),
            "vix": row.get("vix"),
            "spy_forward_return_pct": fwd,
            "macro_correct": macro_action in BUY_ACTIONS and fwd > 0,
            "defensive_correct": operational_action in DEFENSIVE_ACTIONS and fwd <= 0,
        })

    # Varios refreshes al día y ventanas forward solapadas son útiles para
    # auditoría, pero no constituyen observaciones estadísticas independientes.
    independent: List[Dict[str, Any]] = []
    last_ts: datetime | None = None
    minimum_gap = forward_days * 86400
    for item in evaluated:
        captured = _parse_ts(item.get("captured_at"))
        if captured is None:
            continue
        if last_ts is None or captured.timestamp() - last_ts.timestamp() >= minimum_gap:
            independent.append(item)
            last_ts = captured
    return _evaluation_stats(evaluated, independent, forward_days)


def _evaluation_stats(
    evaluated: List[Dict[str, Any]], independent: List[Dict[str, Any]], forward_days: int,
) -> Dict[str, Any]:
    """Agrega las muestras ya seleccionadas, sin decidir el calendario de evaluación."""
    if not evaluated:
        return {
            "sample_size": 0,
            "forward_days": forward_days,
            "macro_buy_count": 0,
            "macro_buy_avg_return_pct": None,
            "macro_buy_hit_rate_pct": None,
            "independent_sample_size": 0,
            "independent_macro_buy_count": 0,
            "independent_macro_buy_hit_rate_pct": None,
            "defensive_count": 0,
            "defensive_avg_return_pct": None,
            "defensive_hit_rate_pct": None,
            "independent_defensive_count": 0,
            "independent_defensive_hit_rate_pct": None,
            "overall_avg_return_pct": None,
            "samples": [],
            "recent_samples": [],
            "by_operational_signal": {},
            "message": "No hay suficientes snapshots separados para medir retornos forward.",
        }

    buy_macro = [item for item in evaluated if item["macro_action"] in BUY_ACTIONS]
    defensive_ops = [item for item in evaluated if item["operational_action"] in DEFENSIVE_ACTIONS]

    independent_buys = [item for item in independent if item["macro_action"] in BUY_ACTIONS]
    independent_defensive = [item for item in independent if item["operational_action"] in DEFENSIVE_ACTIONS]

    def _avg(items: List[Dict[str, Any]], key: str = "spy_forward_return_pct") -> float | None:
        values = [item[key] for item in items]
        if not values:
            return None
        return round(sum(values) / len(values), 2)

    def _hit_rate(items: List[Dict[str, Any]], flag: str) -> float | None:
        if not items:
            return None
        return round(sum(1 for item in items if item[flag]) / len(items) * 100, 1)

    by_signal: Dict[str, Dict[str, Any]] = {}
    for item in evaluated:
        label = item["operational_action"]
        bucket = by_signal.setdefault(label, {"count": 0, "returns": []})
        bucket["count"] += 1
        bucket["returns"].append(item["spy_forward_return_pct"])
    for bucket in by_signal.values():
        returns = bucket.pop("returns")
        bucket["avg_return_pct"] = round(sum(returns) / len(returns), 2) if returns else None
        bucket["hit_rate_pct"] = round(sum(1 for value in returns if value > 0) / len(returns) * 100, 1) if returns else None

    return {
        "sample_size": len(evaluated),
        "forward_days": forward_days,
        "macro_buy_count": len(buy_macro),
        "macro_buy_avg_return_pct": _avg(buy_macro),
        "macro_buy_hit_rate_pct": _hit_rate(buy_macro, "macro_correct"),
        "independent_sample_size": len(independent),
        "independent_macro_buy_count": len(independent_buys),
        "independent_macro_buy_hit_rate_pct": _hit_rate(independent_buys, "macro_correct"),
        "defensive_count": len(defensive_ops),
        "defensive_avg_return_pct": _avg(defensive_ops),
        "defensive_hit_rate_pct": _hit_rate(defensive_ops, "defensive_correct"),
        "independent_defensive_count": len(independent_defensive),
        "independent_defensive_hit_rate_pct": _hit_rate(independent_defensive, "defensive_correct"),
        "overall_avg_return_pct": _avg(evaluated),
        "samples": evaluated,
        "recent_samples": evaluated[-5:],
        "by_operational_signal": by_signal,
    }


def evaluate_track_record(
    forward_days: int = 5,
    limit: int | None = None,
    extra_horizons: tuple[int, ...] = (20,),
    *, rows: List[Dict[str, Any]] | None = None,
) -> Dict[str, Any]:
    """Medición heredada para calibración del motor. El informe no alimenta el score."""
    if rows is None:
        rows = load_history_jsonl(limit=limit)
    elif limit is not None:
        rows = list(deque(rows, maxlen=limit))
    if len(rows) < 2:
        return {
            "sample_size": 0,
            "independent_sample_size": 0,
            "forward_days": forward_days,
            "macro_buy_count": 0,
            "independent_macro_buy_count": 0,
            "macro_buy_count_20d": 0,
            "macro_buy_hit_rate_20d_pct": None,
            "independent_macro_buy_count_20d": 0,
            "independent_macro_buy_hit_rate_20d_pct": None,
            "vix_buckets": {},
            "message": "Historial insuficiente para calcular track record.",
        }

    primary = _summarize_horizon(rows, forward_days)
    extra = {horizon: _summarize_horizon(rows, horizon) for horizon in extra_horizons}
    h20 = extra.get(20) or {}
    if primary.get("sample_size", 0) == 0:
        primary["macro_buy_count_20d"] = h20.get("macro_buy_count") or 0
        primary["macro_buy_hit_rate_20d_pct"] = h20.get("macro_buy_hit_rate_pct")
        primary["macro_buy_avg_return_20d_pct"] = h20.get("macro_buy_avg_return_pct")
        primary["independent_macro_buy_count_20d"] = h20.get("independent_macro_buy_count") or 0
        primary["independent_macro_buy_hit_rate_20d_pct"] = h20.get("independent_macro_buy_hit_rate_pct")
        primary["vix_buckets"] = {}
        return primary

    primary["macro_buy_count_20d"] = h20.get("macro_buy_count") or 0
    primary["macro_buy_hit_rate_20d_pct"] = h20.get("macro_buy_hit_rate_pct")
    primary["macro_buy_avg_return_20d_pct"] = h20.get("macro_buy_avg_return_pct")
    primary["independent_macro_buy_count_20d"] = h20.get("independent_macro_buy_count") or 0
    primary["independent_macro_buy_hit_rate_20d_pct"] = h20.get("independent_macro_buy_hit_rate_pct")
    primary["forward_horizons"] = {
        forward_days: _horizon_public(primary),
        **{horizon: _horizon_public(summary) for horizon, summary in extra.items()},
    }
    primary["vix_buckets"] = _vix_bucket_stats(primary.get("samples") or [])
    return primary


def _session_signals(
    rows: Iterable[Dict[str, Any]], now: datetime, calendar: USEquityCalendar,
) -> tuple[List[datetime], Dict[int, Dict[str, Any]]]:
    """Agrupa por el primer cierre estrictamente posterior, no por día UTC."""
    cutoff = now - timedelta(days=TRACK_RECORD_WINDOW_DAYS)
    day = cutoff.astimezone(NY_TZ).date()
    # Visitar también las sesiones futuras para fechar las ventanas aún pendientes.
    through = now.astimezone(NY_TZ).date() + timedelta(days=3 * max(TRACK_RECORD_SESSIONS))
    sessions = []
    while day <= through:
        if calendar.covers(day) and (close := calendar.session_close(day)):
            sessions.append(close.astimezone(timezone.utc))
        day += timedelta(days=1)
    selected: Dict[int, tuple[datetime, Dict[str, Any]]] = {}
    for row in rows:
        if row.get("actionable", True) is not True:
            continue
        captured = parse_utc_timestamp(row.get("captured_at"))
        if captured is None or not cutoff <= captured <= now or not calendar.covers(captured.astimezone(NY_TZ).date()):
            continue
        index = bisect_right(sessions, captured)
        if index not in selected or selected[index][0] <= captured:
            selected[index] = (captured, row)
    return sessions, {index: selected[index][1] for index in sorted(selected)}


def _confirmed_closes(series: Dict[str, Any], now: datetime, calendar: USEquityCalendar) -> Dict[date, float]:
    """Una vela diaria descargada durante la sesión sigue siendo parcial al releerla."""
    fetched = parse_utc_timestamp(series.get("fetched_at"))
    if fetched is None or fetched > now:
        return {}
    prices = {}
    for point in series.get("points") or []:
        if not isinstance(point, dict):
            continue
        day = parse_observation_date(point.get("date"))
        price = point.get("close", point.get("value"))
        if day is None or not calendar.covers(day) or type(price) not in (int, float):
            continue
        close = calendar.session_close(day)
        if close and close <= fetched and math.isfinite(price) and price > 0:
            prices[day] = price
    return prices


def _session_horizon(
    sessions: List[datetime], selected: Dict[int, Dict[str, Any]], prices: Dict[date, float],
    now: datetime, horizon: int, include_samples: bool,
) -> Dict[str, Any]:
    evaluated, pending, independent = [], [], []
    next_free = 0
    for index, row in selected.items():
        end = index + horizon
        entry = sessions[index] if index < len(sessions) else None
        target = sessions[end] if end < len(sessions) else None
        sample = {
            "captured_at": row["captured_at"], "macro_action": _action_label(row, "macro"),
            "operational_action": _action_label(row), "score": row.get("score"), "vix": row.get("vix"),
            "entry_session": entry.date().isoformat() if entry else None,
            "target_session": target.date().isoformat() if target else None,
        }
        if not entry or not target:
            reason = "unverified_calendar"
        elif target > now:
            reason = "not_mature"
        elif entry.date() not in prices:
            reason = "missing_entry_close"
        elif target.date() not in prices:
            reason = "missing_target_close"
        else:
            start_price, end_price = prices[entry.date()], prices[target.date()]
            # Las ventanas pueden compartir un cierre, pero no un intervalo de rentabilidad.
            sample.update({
                "entry_close": start_price, "target_close": end_price,
                "spy_forward_return_pct": round((end_price / start_price - 1) * 100, 2),
                "macro_correct": sample["macro_action"] in BUY_ACTIONS and end_price > start_price,
                "defensive_correct": sample["operational_action"] in DEFENSIVE_ACTIONS and end_price <= start_price,
                "non_overlapping": index >= next_free,
            })
            evaluated.append(sample)
            if sample["non_overlapping"]:
                independent.append(sample)
                next_free = end
            continue
        pending.append({**sample, "reason": reason})

    stats = _evaluation_stats(evaluated, independent, horizon)
    for key in ("forward_days", "samples", "recent_samples", "message"):
        stats.pop(key, None)
    stats.update({
        "forward_sessions": horizon,
        "pending_count": len(pending),
        "pending_reasons": dict(Counter(item["reason"] for item in pending)),
    })
    if not evaluated:
        stats["message"] = (
            f"Sin ventanas completas a {horizon} sesiones de SPY. Pendientes: {len(pending)}."
            if pending else "Historial insuficiente: no hay capturas operativas en la ventana."
        )
    independent_buys = [item["spy_forward_return_pct"] for item in independent if item["macro_action"] in BUY_ACTIONS]
    stats["independent_macro_buy_avg_return_pct"] = (
        round(sum(independent_buys) / len(independent_buys), 2) if independent_buys else None
    )
    stats["vix_buckets"] = _vix_bucket_stats(evaluated)
    if include_samples:
        stats.update(samples=evaluated, pending_samples=pending)
    return stats


def evaluate_session_track_record(
    *, rows: Iterable[Dict[str, Any]] | None = None, price_series: Dict[str, Any] | None = None,
    now: datetime | None = None, calendar: USEquityCalendar = DEFAULT_US_EQUITY_CALENDAR,
    include_samples: bool = False, forward_sessions: int = TRACK_RECORD_SESSIONS[0],
    wait_if_missing: bool = False,
) -> Dict[str, Any]:
    """Informe a 5 y 20 sesiones. Nunca se pasa este resultado a history_buy_scale."""
    if forward_sessions not in TRACK_RECORD_SESSIONS:
        raise ValueError(f"Horizonte no admitido: {forward_sessions} sesiones.")
    realtime = now is None
    now = to_utc(now)
    sessions, selected = _session_signals(iter_history_jsonl() if rows is None else rows, now, calendar)
    if price_series is None and selected:
        from chart_series import chart_series_service
        price_series = chart_series_service.daily_for_report("SPY", wait_if_missing=wait_if_missing)
        # Una descarga síncrona puede terminar después de la hora de inicio de la lectura.
        if realtime and wait_if_missing:
            now = datetime.now(timezone.utc)
    prices = _confirmed_closes(price_series or {}, now, calendar)
    horizons = {
        str(n): _session_horizon(sessions, selected, prices, now, n, include_samples)
        for n in TRACK_RECORD_SESSIONS
    }
    primary = horizons[str(forward_sessions)]
    result = {
        **primary, "method": "spy_session_closes", "window_days": TRACK_RECORD_WINDOW_DAYS,
        "forward_horizons": horizons,
    }
    if include_samples:
        result["recent_samples"] = primary["samples"][-5:]
    return result


def history_buy_scale(
    track: Dict[str, Any] | None,
    min_samples: int | None = None,
) -> tuple[float, str | None]:
    """Escala el sesgo alcista según acierto COMPRAR vs SPY. No reescribe umbrales VIX."""
    track = track or {}
    floor = min_samples if min_samples is not None else HISTORY_CALIBRATION_MIN_SAMPLES
    # Compatibilidad con historiales exportados antes de separar muestras
    # independientes. Los snapshots nuevos siempre incluyen estas claves.
    count_key = "independent_macro_buy_count" if "independent_macro_buy_count" in track else "macro_buy_count"
    hit_key = "independent_macro_buy_hit_rate_pct" if "independent_macro_buy_hit_rate_pct" in track else "macro_buy_hit_rate_pct"
    count = int(track.get(count_key) or 0)
    hit = track.get(hit_key)
    if count < floor or not isinstance(hit, (int, float)):
        return 1.0, None
    effective = float(hit)
    count20_key = "independent_macro_buy_count_20d" if "independent_macro_buy_count_20d" in track else "macro_buy_count_20d"
    hit20_key = "independent_macro_buy_hit_rate_20d_pct" if "independent_macro_buy_hit_rate_20d_pct" in track else "macro_buy_hit_rate_20d_pct"
    count20 = int(track.get(count20_key) or 0)
    hit20 = track.get(hit20_key)
    if count20 >= floor and isinstance(hit20, (int, float)):
        effective = min(effective, float(hit20))
    if effective >= 55:
        return 1.0, None
    if effective >= 40:
        return 0.85, "la muestra reciente de COMPRAR apenas confirma el sentido de SPY"
    return 0.7, "la muestra reciente de COMPRAR no confirma el sentido de SPY frente al índice"


def track_record_chart_payload(
    forward_sessions: int = TRACK_RECORD_SESSIONS[0],
    chart_limit: int = 40,
) -> Dict[str, Any]:
    """Datos listos para dibujar hit-rates y barras de retorno forward."""
    summary = evaluate_session_track_record(forward_sessions=forward_sessions, include_samples=True)
    twenty = summary["forward_horizons"]["20"]
    samples = summary.get("samples") or []
    chart_samples = samples[-chart_limit:]
    hit_bars = [
        {
            "label": "Macro COMPRAR",
            "value": summary.get("macro_buy_hit_rate_pct"),
            "count": summary.get("macro_buy_count", 0),
            "color": "good",
        },
        {
            "label": "Ops DEFENSIVA",
            "value": summary.get("defensive_hit_rate_pct"),
            "count": summary.get("defensive_count", 0),
            "color": "warn",
        },
    ]
    if forward_sessions != 20 and int(twenty.get("macro_buy_count") or 0) > 0:
        hit_bars.append({
            "label": "Macro COMPRAR 20 sesiones",
            "value": twenty.get("macro_buy_hit_rate_pct"),
            "count": twenty.get("macro_buy_count", 0),
            "color": "good",
        })
    return {
        **summary,
        "chart_samples": chart_samples,
        "hit_bars": hit_bars,
    }


def format_track_record_report(forward_sessions: int = TRACK_RECORD_SESSIONS[0]) -> str:
    summary = evaluate_session_track_record(forward_sessions=forward_sessions, include_samples=True, wait_if_missing=True)
    twenty = summary["forward_horizons"]["20"]
    if summary.get("sample_size", 0) == 0:
        return summary.get("message", "Sin datos de track record.")

    buy_avg = summary.get("macro_buy_avg_return_pct")
    buy_hit = summary.get("macro_buy_hit_rate_pct")
    buy_hit_20 = twenty.get("macro_buy_hit_rate_pct")
    def_avg = summary.get("defensive_avg_return_pct")
    def_hit = summary.get("defensive_hit_rate_pct")
    lines = [
        f"TRACK RECORD NEXUS vs SPY ({summary['forward_sessions']} sesiones)",
        f"Evaluadas: {summary['sample_size']} · No solapadas: {summary['independent_sample_size']} · Pendientes: {summary['pending_count']}",
        "",
        "DIAGNÓSTICO MACRO (COMPRAR / COMPRAR PARCIAL)",
        f"  Señales: {summary['macro_buy_count']}",
        f"  Retorno medio SPY: {buy_avg:+.2f}%" if buy_avg is not None else "  Retorno medio SPY: —",
        f"  Acierto (SPY > 0): {buy_hit}%" if buy_hit is not None else "  Acierto: —",
    ]
    if forward_sessions != 20 and int(twenty.get("macro_buy_count") or 0) > 0:
        lines.append(f"  Acierto 20 sesiones: {buy_hit_20}%" if buy_hit_20 is not None else "  Acierto 20 sesiones: —")
    lines.extend([
        "",
        "SEÑAL OPERATIVA DEFENSIVA (ESPERAR / REDUCIR RIESGO)",
        f"  Señales: {summary['defensive_count']}",
        f"  Retorno medio SPY: {def_avg:+.2f}%" if def_avg is not None else "  Retorno medio SPY: —",
        f"  Acierto (SPY <= 0): {def_hit}%" if def_hit is not None else "  Acierto: —",
        "",
        "ÚLTIMAS MUESTRAS",
    ])
    for sample in summary.get("recent_samples", []):
        lines.append(
            f"  {sample['captured_at']}  macro={sample['macro_action']}  "
            f"ops={sample['operational_action']}  SPY {sample['spy_forward_return_pct']:+.2f}%"
        )
    return "\n".join(lines)
