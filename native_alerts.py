"""Proyección para pantalla. Las alertas originales que consume la decisión no se modifican."""
from __future__ import annotations

import re
from typing import Any

from config import GLOBAL_MARKET_LABELS

_LEVELS = {"🚨": "critical", "🛑": "critical", "⚠": "warning", "✅": "positive", "📈": "positive",
           "ℹ": "info", "🌍": "info"}
_PARENS = re.compile(r"\s*\(fuente:.*$", re.IGNORECASE)
_TIMESTAMP = re.compile(r"\s*\((\d{4}-\d\d-\d\dT[^)]+|fecha estimada)\)")


def native_alerts(raw: dict[str, Any]) -> list[dict[str, Any]]:
    calendar = raw.get("calendar") or {}
    events = [row for row in calendar.get("events_detail") or [] if isinstance(row, dict) and row.get("title")]
    alerts = []
    for item in (raw.get("alerts") or [])[:16]:
        if not isinstance(item, str) or not item.strip():
            continue
        text = item.strip()
        marker = text[:1]
        level = _LEVELS.get(marker, "info")
        if marker in _LEVELS:
            text = text[1:].lstrip("\ufe0f ")
        title, _, detail = text.partition(": ")
        detail = detail.strip()
        source = "nexus"
        when = raw.get("captured_at_utc")
        if title.startswith("CALENDARIO"):
            label = _PARENS.sub("", detail)
            stamp = _TIMESTAMP.search(label)
            event = next((row for row in events
                          if label.startswith(row["title"]) and (stamp is None or not row.get("when_utc")
                                                                  or row["when_utc"] == stamp[1])), {})
            title = event.get("title") or _TIMESTAMP.sub("", label).strip() or "Evento de calendario"
            source = event.get("source") or calendar.get("source") or "calendar"
            when = event.get("when_utc") or (stamp[1] if stamp and stamp[1] != "fecha estimada" else None)
            detail = "Pausa por calendario" if level == "critical" else "Próximo evento"
            if event.get("time_quality", calendar.get("time_quality")) == "aproximada" or not when:
                detail += " · hora aproximada"
        elif title == "SENTIMIENTO":
            title, source = "Sentimiento de las noticias", "news"
        else:
            title = title.replace(" (stale_data)", "")
            for key, label in GLOBAL_MARKET_LABELS.items():
                detail = detail.replace(key, label)
        alerts.append({"level": level, "title": title, "detail": detail, "when_utc": when, "source": source})
    return alerts
