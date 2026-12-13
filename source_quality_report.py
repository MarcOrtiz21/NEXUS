"""Diagnóstico descriptivo de noticias y respaldos; no participa en las señales."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable

from gold_demand import RBI_HALF_YEARLY_MAX_AGE_DAYS
from risk_filters.calendar import CPI_DATES, FOMC_DATES


def _date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        raw = value.strip()
        try:
            return date.fromisoformat(raw)
        except ValueError:
            try:
                return _date(datetime.fromisoformat(raw.replace("Z", "+00:00")))
            except ValueError:
                pass
    return None


def _label(value: Any, default: str) -> str:
    return (" ".join(value.split())[:100] or default) if isinstance(value, str) else default


def news_coverage(
    news_items: Iterable[dict[str, Any]] | None, *, today: date | None = None,
) -> dict[str, Any]:
    """Describe la muestra deduplicada, no el universo disponible ni un filtro."""
    today = today or datetime.now(timezone.utc).date()
    groups: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0, 0])
    for row in news_items or []:
        if not isinstance(row, dict):
            continue
        provider = _label(row.get("provider"), "desconocido")
        source = _label(row.get("source"), "Sin identificar")
        published = _date(row.get("published_at"))
        index = 1 if published is None else 2 if published > today else 0
        groups[provider, source][index] += 1

    rows = [
        {
            "provider": provider,
            "source": source,
            "total": sum(counts),
            "dated": counts[0],
            "undated": counts[1],
            "future_dated": counts[2],
        }
        for (provider, source), counts in sorted(groups.items())
    ]
    return {
        "scope": "deduplicated_snapshot_sample",
        **{field: sum(row[field] for row in rows) for field in ("total", "dated", "undated", "future_dated")},
        "sources": rows,
    }


def _last_date(values: Iterable[str]) -> date | None:
    return max((parsed for value in values if (parsed := _date(value)) is not None), default=None)


def maintenance_warnings(
    gold_official_demand: dict[str, Any] | None = None, *, today: date | None = None,
) -> list[dict[str, Any]]:
    """Solo avisa sobre el alcance de un respaldo, no sobre disponibilidad oficial."""
    today = today or datetime.now(timezone.utc).date()
    notices: list[dict[str, Any]] = []
    for key, label, values in (
        ("fomc_manual", "Respaldo manual FOMC", FOMC_DATES),
        ("cpi_manual", "Respaldo manual IPC de EE. UU.", CPI_DATES),
    ):
        coverage_end = _last_date(values)
        remaining = (coverage_end - today).days if coverage_end else None
        if remaining is None or remaining < 60:
            status = "unknown" if remaining is None else "expired" if remaining < 0 else "expiring"
            notices.append({
                "key": key,
                "title": label,
                "status": status,
                "coverage_end": coverage_end.isoformat() if coverage_end else None,
                "days_remaining": remaining,
                "detail": {
                    "unknown": "No hay una fecha de cobertura válida en este respaldo manual.",
                    "expired": "El respaldo manual no tiene fechas posteriores. Esto no indica un fallo de la fuente oficial.",
                    "expiring": "Al respaldo manual le quedan menos de 60 días de cobertura.",
                }[status],
            })

    demand = gold_official_demand if isinstance(gold_official_demand, dict) else {}
    for reserve in demand.get("reserves") or []:
        if not isinstance(reserve, dict) or reserve.get("id") != "rbi" or reserve.get("cadence") != "semiannual":
            continue
        # Idéntica base temporal que la usada por gold_demand para aceptar el
        # informe; la fecha de publicación se muestra, no sustituye al periodo.
        period_end = _date(reserve.get("as_of"))
        publication = _date(reserve.get("release_date"))
        age = (today - period_end).days if period_end else None
        if age is None or age < 0 or age > 200:
            status = "unknown" if age is None or age < 0 else "expired" if age > RBI_HALF_YEARLY_MAX_AGE_DAYS else "expiring"
            deadline = period_end + timedelta(days=RBI_HALF_YEARLY_MAX_AGE_DAYS) if period_end and age >= 0 else None
            notices.append({
                "key": "rbi_semiannual",
                "title": "Respaldo semestral RBI",
                "status": status,
                "coverage_end": deadline.isoformat() if deadline else None,
                "days_remaining": (deadline - today).days if deadline else None,
                "age_days": age,
                "published_at": publication.isoformat() if publication else None,
                "detail": {
                    "unknown": "No se puede confirmar la fecha de observación del informe semestral.",
                    "expired": "El informe semestral supera el límite de antigüedad del respaldo.",
                    "expiring": "El informe semestral tiene más de 200 días; conviene revisar si hay otro más reciente.",
                }[status],
            })
        break
    return notices


def source_quality_report(
    news_items: Iterable[dict[str, Any]] | None,
    gold_official_demand: dict[str, Any] | None,
    *,
    today: date | None = None,
) -> dict[str, Any]:
    return {
        "news_coverage": news_coverage(news_items, today=today),
        "maintenance_warnings": maintenance_warnings(gold_official_demand, today=today),
    }



def status_report(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    """Adapta un snapshot ya servido: no reconstruye ni consulta el motor."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    news = snapshot.get("news")
    news = news if isinstance(news, dict) else {}
    items = news.get("items")
    items_known = isinstance(items, list)
    complete = news.get("coverage")
    has_complete_report = isinstance(complete, dict)
    coverage = dict(complete) if has_complete_report else news_coverage(items if items_known else None)
    total = news.get("count")
    count_known = isinstance(total, int) and not isinstance(total, bool) and total >= 0
    coverage["snapshot_total"] = total if count_known else None
    if not has_complete_report:
        coverage["scope"] = "visible_snapshot_items" if items_known else "no_snapshot_sample"
    coverage["truncated"] = (
        total > coverage["total"] if count_known and (has_complete_report or items_known) else None
    )
    coverage["available"] = items_known or has_complete_report

    gold = snapshot.get("gold")
    demand = gold.get("demand") if isinstance(gold, dict) else None
    official = demand.get("official") if isinstance(demand, dict) else None
    return {
        "news_coverage": coverage,
        "maintenance_warnings": maintenance_warnings(official),
    }
