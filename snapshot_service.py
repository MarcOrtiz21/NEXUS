"""Gestión de snapshots compartidos para los endpoints del dashboard.

El motor de NEXUS es relativamente costoso: combina mercado, noticias,
calendario, historial y señales. Este servicio evita que varias peticiones
simultáneas repitan el mismo trabajo y mantiene una ventana corta de caché en
memoria para la UI.
"""

from __future__ import annotations

from collections import OrderedDict
from threading import Condition
from time import monotonic
from typing import Any, Callable, Dict
from uuid import UUID

from config import DATA_DIR, NATIVE_SNAPSHOT_TTL_SECONDS
from native_api import build_native_snapshot
from engine_status import BuildProgress, emit_event
from research.pair_capture import LocalShadowRecording

DEFAULT_BUSY_WAIT_SECONDS = 25.0
DEFAULT_CACHED_WAIT_SECONDS = 0.2
DEFAULT_RETRY_AFTER_SECONDS = 10
MAX_RECOVERABLE_REFRESHES = 4


class SnapshotBusyError(TimeoutError):
    """El motor ya está calculando un snapshot y no puede iniciar otro ahora."""

    def __init__(
        self,
        message: str = "El motor sigue calculando el snapshot. Reintenta en unos segundos.",
        *,
        retry_after_seconds: int = DEFAULT_RETRY_AFTER_SECONDS,
    ) -> None:
        super().__init__(message)
        self.retry_after_seconds = max(1, int(retry_after_seconds))


class SnapshotService:
    """Caché TTL con single-flight: solo un consumidor recalcula a la vez."""

    def __init__(
        self,
        builder: Callable[..., Dict[str, Any]] = build_native_snapshot,
        ttl_seconds: int = NATIVE_SNAPSHOT_TTL_SECONDS,
        busy_wait_seconds: float = DEFAULT_BUSY_WAIT_SECONDS,
        cached_wait_seconds: float = DEFAULT_CACHED_WAIT_SECONDS,
        retry_after_seconds: int = DEFAULT_RETRY_AFTER_SECONDS,
        *, shadow: LocalShadowRecording | None = None,
    ) -> None:
        self._builder = builder
        self._shadow = shadow
        self.progress = BuildProgress()
        self._ttl_seconds = max(0, int(ttl_seconds))
        self._busy_wait_seconds = max(0.0, float(busy_wait_seconds))
        self._cached_wait_seconds = max(0.0, float(cached_wait_seconds))
        self._retry_after_seconds = max(1, int(retry_after_seconds))
        self._condition = Condition()
        self._cached: tuple[Dict[str, Any], float] | None = None
        self._last_exported: Dict[str, Any] | None = None
        self._completed_attempts: OrderedDict[UUID, Dict[str, Any]] = OrderedDict()
        self._in_flight_build = False
        self._in_flight_refresh = False
        self._in_flight_attempt: UUID | None = None

    def _fresh_snapshot_locked(self) -> Dict[str, Any] | None:
        if self._cached is None:
            return None
        snapshot, captured_monotonic = self._cached
        if monotonic() - captured_monotonic <= self._ttl_seconds:
            return snapshot
        return None

    def get(
        self,
        *,
        force: bool = False,
        export: bool = False,
        attempt_id: UUID | None = None,
        automatic: bool = False,
    ) -> Dict[str, Any]:
        """Devuelve el snapshot vigente o recalcula uno de forma exclusiva."""
        explicit_refresh = force or export

        with self._condition:
            if not explicit_refresh:
                fresh = self._fresh_snapshot_locked()
                if fresh is not None:
                    return fresh

            if explicit_refresh:
                if export and attempt_id is not None and attempt_id in self._completed_attempts:
                    return self._completed_attempts[attempt_id]
                # Una actualización completa nunca debe devolver una caché anterior
                # como si acabara de persistir datos nuevos ni encolar un segundo cálculo.
                if self._in_flight_build:
                    raise SnapshotBusyError(
                        "Ya hay una actualización del motor en curso. Reintenta en unos segundos.",
                        retry_after_seconds=self._retry_after_seconds,
                    )
            elif self._in_flight_build:
                wait = self._cached_wait_seconds if self._cached is not None else self._busy_wait_seconds
                deadline = monotonic() + wait
                while self._in_flight_build:
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        break
                    self._condition.wait(timeout=remaining)
                if self._in_flight_build:
                    if self._cached is not None:
                        return self._cached[0]
                    raise SnapshotBusyError(
                        "El motor sigue calculando el snapshot. Reintenta en unos segundos.",
                        retry_after_seconds=self._retry_after_seconds,
                    )
                fresh = self._fresh_snapshot_locked()
                if fresh is not None:
                    return fresh

            self._in_flight_build = True
            self._in_flight_refresh = explicit_refresh
            self._in_flight_attempt = attempt_id if export else None

        try:
            with self.progress.measure():
                options: Dict[str, Any] = {"export": export}
                if automatic:
                    options["automatic"] = True
                # El refresco externo programado llega sin identificador.
                # Las peticiones de la app ya usan uno al exportar.
                if self._shadow is not None and (not automatic or attempt_id is not None):
                    if (recorder := self._shadow.active_recorder()) is not None:
                        options["pair_recorder"] = recorder
                snapshot = self._builder(**options)
        except BaseException:
            with self._condition:
                self._finish_build_locked()
            raise

        with self._condition:
            self._cached = (snapshot, monotonic())
            if export:
                self._last_exported = snapshot
                if attempt_id is not None:
                    self._completed_attempts[attempt_id] = snapshot
                    if len(self._completed_attempts) > MAX_RECOVERABLE_REFRESHES:
                        self._completed_attempts.popitem(last=False)
            self._finish_build_locked()
        if export and automatic and attempt_id is None:
            # Solo una tarea externa: el POST de la app ya tiene su respuesta.
            emit_event("ready")
        return snapshot

    def _finish_build_locked(self) -> None:
        self._in_flight_build = False
        self._in_flight_refresh = False
        self._in_flight_attempt = None
        self._condition.notify_all()

    def peek_current(self) -> Dict[str, Any] | None:
        """No aplica TTL ni arranca un cálculo; las capturas servidas son inmutables."""
        with self._condition:
            return self._cached[0] if self._cached else None

    def version(self) -> Dict[str, Any]:
        with self._condition:
            snapshot = self._cached[0] if self._cached else {}
            return {
                "captured_at_utc": snapshot.get("captured_at_utc"),
                "snapshot_hash": (snapshot.get("audit") or {}).get("snapshot_hash"),
                "building": self._in_flight_build,
                "phase": self.progress.snapshot()["phase"] if self._in_flight_build else None,
            }

    def peek_exported(self, *, attempt_id: UUID | None = None) -> Dict[str, Any] | None:
        """Consulta el intento indicado o, sin identificador, el último refresco."""
        with self._condition:
            in_progress = (
                self._in_flight_refresh if attempt_id is None else self._in_flight_attempt == attempt_id
            )
            if in_progress:
                raise SnapshotBusyError(
                    "El motor sigue completando la actualización. Reintenta en unos segundos.",
                    retry_after_seconds=self._retry_after_seconds,
                )
            return self._last_exported if attempt_id is None else self._completed_attempts.get(attempt_id)

    def invalidate(self) -> None:
        """Fuerza la próxima lectura a recalcular el snapshot."""
        with self._condition:
            while self._in_flight_build:
                self._condition.wait()
            # Clear the cached payload. Zeroing the timestamp alone is unsafe:
            # on some hosts (CI containers) monotonic() starts near 0, so
            # captured=0.0 can still look "fresh" within the TTL window.
            self._cached = None
            self._last_exported = None
            self._completed_attempts.clear()


shadow_recording = LocalShadowRecording(DATA_DIR)
snapshot_service = SnapshotService(shadow=shadow_recording)
