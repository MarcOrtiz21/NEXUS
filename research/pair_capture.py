"""Observador explícito. Reproduce el cálculo en memoria sin reutilizar las salidas como entradas."""

from __future__ import annotations

import os
import stat
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from market_calendar import parse_observation_date
from . import pair_journal as journal
from .series import ASSETS, timestamp


class _Rejected(Exception):
    """Sólo códigos constantes, nunca mensajes de error del proveedor."""


def _quality(data: dict) -> dict:
    result = {}
    quality = data.get("DataQuality") or {}
    dates = data.get("Series_AsOf") or {}
    times = data.get("Series_CapturedAt") or {}
    for ticker in ASSETS:
        key = "Assets." + ticker
        source = quality.get(key) or {}
        state = source.get("status")
        if state not in journal.STATES:
            state = "UNKNOWN"
        day = parse_observation_date(dates.get(key, source.get("as_of")))
        stamp = timestamp(times.get(key, source.get("captured_at")))
        if ((key in dates and source.get("as_of") and day != parse_observation_date(source["as_of"]))
                or (key in times and source.get("captured_at") and stamp != timestamp(source["captured_at"]))):
            state = "CONFLICT"
        result[key] = {"status": state, "as_of": day.isoformat() if day else None,
                       "captured_at": stamp.isoformat() if stamp else None}
    return result


def _history(cut: tuple | None, calibration: dict) -> dict:
    from config import HISTORY_CALIBRATION_MIN_SAMPLES

    if cut is None:
        raise _Rejected("historial_invalido")
    now, stamps = cut
    dates = [timestamp(t) for t in stamps]
    if any(t is None or t > now for t in dates) or dates != sorted(dates):
        raise _Rejected("historial_invalido")
    effective = {}
    for days, suffix in (("5d", ""), ("20d", "_20d")):
        effective[days] = {
            "buys": calibration["independent_macro_buy_count" + suffix],
            "hit_pct": calibration.get("independent_macro_buy_hit_rate" + suffix + "_pct"),
        }
    return {"history_method": journal.METHOD, "history_as_of": now.isoformat(),
            "history_min_samples": HISTORY_CALIBRATION_MIN_SAMPLES,
            "history_rows": len(dates), "history_last_at": dates[-1].isoformat() if dates else None,
            "history_effective": effective}


def _plan(decision: Any) -> dict:
    return {"score": decision.score, "macro_action": decision.macro_action,
            "operational_action": decision.operational_action,
            "allocation": dict(decision.allocation), "macro_allocation": dict(decision.macro_allocation)}


def _gates(decision: Any) -> tuple:
    return (decision.actionable, decision.operational_pause_reason, decision.stale_since,
            bool(decision.missing_inputs))


def _replicate(engine: Any, actual: Any) -> dict:
    """Dos instancias nuevas del mismo algoritmo; se compara con el resultado ya emitido."""
    from decision_engine import DecisionEngine

    if actual.missing_inputs:
        raise _Rejected("sin_score")
    if type(engine) is not DecisionEngine or engine.history_trace is None:
        raise _Rejected("replica_discrepante")

    def replay(scale: float, reason: str | None):
        replica = DecisionEngine(engine.data, engine.status, engine.alerts,
                                 sentiment_result=engine.sentiment_result, calendar=engine.calendar,
                                 history_scale=scale, history_reason=reason)
        replica.trace_history = True
        result = replica.evaluate(reference_time=engine.history_evaluated_at)
        if replica.history_trace is None or _gates(actual) != _gates(result):
            raise _Rejected("replica_discrepante")
        return _plan(result), replica.history_trace

    before, after = engine.history_trace
    current, current_trace = replay(engine.history_scale, engine.history_reason)
    if current_trace != engine.history_trace or current != _plan(actual):
        raise _Rejected("replica_discrepante")
    baseline, trace = replay(1.0, None)
    if trace != (before, before):
        raise _Rejected("replica_discrepante")
    return {
        "score_before_history": before, "score_after_history": after,
        "history_buy_scale": engine.history_scale,
        "applied_scale": engine.history_scale if before > 50 else 1.0,
        "with_history": current, "without_history": baseline,
        "market_status": engine.status.value, "actionable": actual.actionable,
        "calendar_blocked": bool(engine.calendar.get("should_block") or engine.calendar.get("should_block_signals")),
        "paused": bool(actual.operational_pause_reason), "stale": bool(actual.stale_since),
        "data_quality": _quality(engine.data),
    }


def observation(engine: Any, actual: Any, calibration: dict, cut: tuple | None, captured_at: datetime) -> dict:
    """Si no hay réplica exacta, dejar sólo un marcador que también invalida la señal anterior."""
    if captured_at.tzinfo is None:
        raise ValueError("La captura requiere zona.")
    base = {"schema": 1, "captured_at": captured_at.astimezone(timezone.utc).isoformat()}
    try:
        return journal.seal({**base, "kind": "pair", "model_version": journal.MODEL,
                             **_history(cut, calibration), **_replicate(engine, actual)})
    except _Rejected as exc:
        reason = exc.args[0]
    except Exception:
        reason = "datos_invalidos"
    return journal.seal({**base, "kind": "rejected", "reason": reason})


class PairRecorder:
    """Sólo una instancia pasada expresamente a build_snapshot permite escribir el diario."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self._lock = threading.Lock()
        self._counts = Counter()

    def observe(
        self, engine: Any, actual: Any, calibration: dict, cut: tuple | None,
        *, decided_at: datetime | None = None,
    ) -> None:
        try:
            row = observation(engine, actual, calibration, cut, decided_at or datetime.now(timezone.utc))
            result = journal.append(self.data_dir, row)
            if result == "guardado":
                result = row.get("reason", "pareja_guardada")
        except BlockingIOError:
            result = "diario_ocupado"
        except Exception:
            result = "diario_no_disponible"
        with self._lock:
            self._counts[result] += 1

    def counters(self) -> dict[str, int]:
        """Incluye los intentos que no llegaron al fichero, sin exponer rutas ni excepciones."""
        with self._lock:
            return dict(self._counts)


class LocalShadowRecording:
    """Opt-in privado para el servidor local; no programa ni inicia capturas."""

    def __init__(self, data_dir: Path):
        self.recorder = PairRecorder(data_dir)
        self.marker = Path(data_dir) / "history" / "score_pairs.enabled"

    def active_recorder(self) -> PairRecorder | None:
        try:
            if self.marker.parent.is_symlink() or self.marker.parent.parent.is_symlink():
                return None
            meta = self.marker.lstat()
        except OSError:
            return None
        if (stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1
                and meta.st_uid == os.getuid() and meta.st_mode & 0o077 == 0):
            return self.recorder
        return None

    def status(self) -> dict[str, Any]:
        return {"enabled": self.active_recorder() is not None, "counts": self.recorder.counters()}
