"""Telemetría local de NEXUS. No guarda URLs, cabeceras ni textos de excepciones."""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import RLock
from time import monotonic
from typing import Any, Iterator

from config import RSS_FEEDS

LOG_FILE = Path.home() / "Library" / "Logs" / "NEXUS" / "engine.log"
logger = logging.getLogger("nexus.engine.status")
logger.propagate = False
logger.setLevel(logging.INFO)
logger.addHandler(logging.NullHandler())
_lock = RLock()
_sources: dict[str, dict[str, Any]] = {}
_LABELS = {
    "market": "Mercado", "companies": "Empresas", "fred": "FRED", "pe": "PER",
    "cftc": "Posiciones CFTC", "gld": "Tenencias de GLD", "reserves": "Reservas oficiales",
    "fred_calendar": "Calendario FRED", "fed_fomc_calendar": "Calendario Fed",
    "ecb_meeting_calendar": "Calendario BCE", "newsapi": "NewsAPI",
    **{"rss:" + feed["name"]: "RSS · " + feed["name"] for feed in RSS_FEEDS
       if isinstance(feed, dict) and feed.get("name")},
}
_ERROR_TYPES = frozenset({
    "ConnectionError", "ReadTimeout", "ConnectTimeout", "Timeout", "TimeoutError", "HTTPError",
    "OSError", "ValueError", "JSONDecodeError", "ParseError", "Deadline", "NoData", "PartialData",
    "InvalidData", "RuntimeError", "SourceError", "RequestException", "SSLError", "URLError",
})


@contextmanager
def engine_log() -> Iterator[None]:
    """Solo el servidor crea el archivo. No volcar el logger raíz: puede contener credenciales."""
    handler = None
    try:
        LOG_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handler = RotatingFileHandler(LOG_FILE, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        logger.info("Motor iniciado")
    except OSError:
        logging.warning("No se pudo abrir el registro local del motor")
    try:
        yield
    finally:
        if handler is not None:
            logger.info("Motor detenido")
            logger.removeHandler(handler)
            handler.close()


def _stamp(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if date.tzinfo is not None and date <= datetime.now(timezone.utc):
            return date.astimezone(timezone.utc).isoformat(timespec="seconds")
    except (ValueError, OverflowError):
        pass
    return None


def record_source(
    name: str, *, status: str, duration_ms: float, items: int,
    error_type: str | None = None, cached_at_utc: str | None = None,
) -> None:
    """Un acierto de caché no renueva el último éxito ni borra el fallo anterior."""
    if name not in _LABELS or status not in {"ok", "error", "cached", "partial", "disabled", "skipped"}:
        return
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    cached = _stamp(cached_at_utc)
    duration = round(max(0.0, duration_ms), 2) if math.isfinite(duration_ms) else None
    error = error_type if error_type in _ERROR_TYPES else "SourceError"
    with _lock:
        row = _sources.setdefault(name, {})
        row.update(status=status, items=max(0, items), duration_ms=duration, checked_at_utc=now)
        if status == "ok" or (status == "partial" and items > 0):
            row["last_success_utc"] = now
        elif cached and not row.get("last_success_utc"):
            row["last_success_utc"] = cached
        if status == "error" or error_type:
            row.update(last_error_utc=now, last_error=error)
    logger.info("fuente=%s estado=%s elementos=%s ms=%s error=%s",
                name, status, items, duration, error if error_type or status == "error" else "-")


class SourceAttempt:
    """El llamador distingue respuestas vacías, descargas parciales y caché degradada."""
    def __init__(self, name: str) -> None:
        self.name = name
        self.started = monotonic()

    def elapsed_ms(self) -> float:
        return (monotonic() - self.started) * 1000

    def resume(self, previous_ms: float) -> None:
        self.started = monotonic() - previous_ms / 1000

    def finish(self, status: str, items: int, error: str | None = None, *, cached: str | None = None) -> None:
        record_source(self.name, status=status, duration_ms=self.elapsed_ms(),
                      items=items, error_type=error, cached_at_utc=cached)

    def coverage(self, count: int, expected: int) -> None:
        if count <= 0:
            self.finish("error", 0, "NoData")
        elif count < expected:
            self.finish("partial", count, "PartialData")
        else:
            self.finish("ok", count)


def source_status() -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    with _lock:
        rows = [
            {"name": key, "label": label, "status": "unknown", "items": None, "duration_ms": None,
             "last_success_utc": None, "last_error_utc": None, "last_error": None,
             "checked_at_utc": None, **_sources.get(key, {})}
            for key, label in _LABELS.items()
        ]
    for row in rows:
        stamp = row["last_success_utc"]
        row["age_seconds"] = max(0, int((now - datetime.fromisoformat(stamp)).total_seconds())) if stamp else None
    return rows


def record_scheduled(lock: Path, mode: str, *, captured: str | None = None, failed: bool = False) -> None:
    """Marcador independiente del historial: también refleja el último intento sin app."""
    target = lock.with_suffix(".status.json")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent, delete=False) as f:
            temporary = Path(f.name)
            json.dump({"finished_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       "captured_at_utc": _stamp(captured), "mode": mode, "status": "error" if failed else "ok"},
                      f, allow_nan=False)
        os.replace(temporary, target)
    except OSError:
        logger.warning("No se pudo guardar el estado de la ejecución programada")
        if temporary:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def last_scheduled(lock: Path) -> dict[str, Any] | None:
    try:
        raw = json.loads(lock.with_suffix(".status.json").read_text(encoding="utf-8"))
        if (not isinstance(raw, dict) or raw.get("mode") not in ("headless", "engine")
                or raw.get("status") not in ("error", "ok") or not _stamp(raw.get("finished_at_utc"))):
            return None
        return {"finished_at_utc": _stamp(raw["finished_at_utc"]), "captured_at_utc": _stamp(raw.get("captured_at_utc")),
                "mode": raw["mode"], "status": raw["status"]}
    except (OSError, ValueError):
        return None


# Solo una construcción por SnapshotService. ContextVar desacopla las pruebas y
# peticiones auxiliares de esa construcción aunque FastAPI use varios hilos.
_PHASES = {"market", "companies", "pe", "fred", "gold", "cache", "news", "calendar", "decision", "report"}
_active: ContextVar["BuildProgress | None"] = ContextVar("nexus_build", default=None)


class BuildProgress:
    def __init__(self) -> None:
        self._lock = RLock()
        self._phase: str | None = None
        self._result: str | None = None
        self._times: dict[str, float] = {}
        self._since = 0.0
        self._started = 0.0
        self._duration = 0.0

    @contextmanager
    def measure(self) -> Iterator[None]:
        with self._lock:
            self._phase = None
            self._result = "running"
            self._times = {}
            self._started = monotonic()
        token = _active.set(self)
        completed = False
        try:
            yield
            completed = True
        finally:
            with self._lock:
                self.enter(None)
                self._duration = monotonic() - self._started
                self._result = "ok" if completed else "error"
                logger.info("construcción=%s ms=%.2f", self._result, self._duration * 1000)
            _active.reset(token)

    def enter(self, phase: str | None) -> None:
        with self._lock:
            now = monotonic()
            if self._phase:
                elapsed = now - self._since
                self._times[self._phase] = self._times.get(self._phase, 0.0) + elapsed
                logger.info("fase=%s ms=%.2f", self._phase, elapsed * 1000)
            self._since = now
            self._phase = phase
            emit_event("phase:" + (phase or "idle"))

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            times = dict(self._times)
            now = monotonic()
            if self._phase:
                times[self._phase] = times.get(self._phase, 0.0) + now - self._since
            duration = now - self._started if self._result == "running" else self._duration
            return {"phase": self._phase, "result": self._result, "duration_ms": round(duration * 1000, 2),
                    "phases_ms": {key: round(value * 1000, 2) for key, value in times.items()}}


def enter_phase(name: str) -> None:
    build = _active.get()
    if build is not None and name in _PHASES:
        build.enter(name)


def emit_event(kind: str) -> None:
    """Señal breve por la tubería que ya drena la app, sin red ni sondeos."""
    if os.environ.get("NEXUS_ENGINE_EVENTS") != "1":
        return
    if kind not in {"ready", "phase:idle"} and not (kind.startswith("phase:") and kind[6:] in _PHASES):
        return
    try:
        os.write(1, f"[nexus] {kind}\n".encode("ascii"))
    except OSError:
        pass
