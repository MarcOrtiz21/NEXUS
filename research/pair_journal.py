"""Diario privado v1: esquema cerrado, sólo anexado y lectura acotada sin abrir el motor."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from market_calendar import parse_observation_date
from .series import ASSETS, number, timestamp

FILENAME = "score_pairs.v1.jsonl"
MAX_LINE = 4096
MAX_BYTES = 64 * 1024 * 1024
# Identifica la base integrada de datos y señales, no la rama experimental original.
MODEL = "nexus-macro.76de541.v1"
METHOD = "buy-scale.80-capturas.dias-5-20.v1"
REJECTIONS = {"historial_invalido", "replica_discrepante", "datos_invalidos", "sin_score"}
STATES = {"OK", "STALE", "INVALID", "MISSING", "UNKNOWN", "ERROR", "CONFLICT"}
ACTIONS = {"COMPRAR", "COMPRAR PARCIAL", "MANTENER POSICIONES", "REDUCIR RIESGO", "ESPERAR / NO ABRIR"}
_LOCK = threading.Lock()


def _check(condition: bool) -> None:
    if not condition:
        raise ValueError("Registro de contraste no válido.")


def _iso(value: str) -> bool:
    parsed = timestamp(value)
    return parsed is not None and value == parsed.isoformat()


def _json(row: dict) -> bytes:
    return json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def _plan(plan: dict) -> None:
    _check(isinstance(plan, dict) and set(plan) == {"score", "macro_action", "operational_action",
                                                   "allocation", "macro_allocation"})
    _check(type(plan["score"]) is int and 0 <= plan["score"] <= 100)
    _check(plan["macro_action"] in ACTIONS and plan["operational_action"] in ACTIONS)
    for field in ("allocation", "macro_allocation"):
        weights = plan[field]
        _check(isinstance(weights, dict) and set(weights) == {*ASSETS, "CASH"})
        _check(all(type(v) is int and 0 <= v <= 100 for v in weights.values()) and sum(weights.values()) == 100)


def _history(row: dict) -> None:
    """Validación del método v1; nunca alimenta el motor ni adivina un factor ausente."""
    _check(row["history_method"] == METHOD and row["model_version"] == MODEL)
    _check(type(row["history_min_samples"]) is int and row["history_min_samples"] == 30)
    _check(_iso(row["history_as_of"]) and timestamp(row["history_as_of"]) <= timestamp(row["captured_at"]))
    n = row["history_rows"]
    _check(type(n) is int and 0 <= n <= 80)
    latest = row["history_last_at"]
    _check((_iso(latest) and timestamp(latest) <= timestamp(row["history_as_of"])) if n else latest is None)
    stats = row["history_effective"]
    _check(isinstance(stats, dict) and set(stats) == {"5d", "20d"})
    rates = []
    for key in ("5d", "20d"):
        item = stats[key]
        _check(isinstance(item, dict) and set(item) == {"buys", "hit_pct"})
        buys, rate = item["buys"], item["hit_pct"]
        _check(type(buys) is int and 0 <= buys <= max(0, n - 1))
        _check((number(rate) and 0 <= rate <= 100) if buys else rate is None)
        rates.append(rate if buys >= row["history_min_samples"] else None)
    effective = min(rates) if None not in rates else rates[0]
    expected = 1.0 if effective is None or effective >= 55 else (0.85 if effective >= 40 else 0.7)
    before, after = row["score_before_history"], row["score_after_history"]
    _check(type(before) is int and type(after) is int and abs(before) <= 1000)
    _check(number(row["history_buy_scale"]) and row["history_buy_scale"] == expected)
    applied = expected if before > 50 else 1.0
    _check(number(row["applied_scale"]) and row["applied_scale"] == applied)
    _check(after == 50 + round((before - 50) * applied))
    for key, raw in (("without_history", before), ("with_history", after)):
        _plan(row[key])
        _check(row[key]["score"] == max(0, min(100, raw)))
    if before == after:
        _check(row["without_history"] == row["with_history"])


def validate(row: dict) -> None:
    """Sin texto libre, símbolos adicionales, detalles de fuentes, titulares ni objetos anidados libres."""
    common = {"schema", "kind", "captured_at", "signal_id"}
    _check(isinstance(row, dict) and common <= row.keys())
    _check(type(row["schema"]) is int and row["schema"] == 1 and _iso(row["captured_at"]))
    if row["kind"] == "rejected":
        _check(set(row) == common | {"reason"} and row["reason"] in REJECTIONS)
    else:
        _check(row["kind"] == "pair" and set(row) == common | {
            "model_version", "history_method", "history_as_of", "history_last_at", "history_rows",
            "history_effective", "history_buy_scale", "history_min_samples", "applied_scale", "score_before_history",
            "score_after_history", "with_history", "without_history", "market_status", "actionable",
            "calendar_blocked", "paused", "stale", "data_quality",
        })
        _check(row["market_status"] in {"HEALTHY", "CAUTION", "BLOCKED", "PANIC", "UNKNOWN"})
        _check(all(type(row[k]) is bool for k in ("calendar_blocked", "paused", "actionable", "stale")))
        quality = row["data_quality"]
        _check(isinstance(quality, dict) and set(quality) == {"Assets." + k for k in ASSETS})
        for item in quality.values():
            _check(isinstance(item, dict) and set(item) == {"status", "as_of", "captured_at"})
            _check(item["status"] in STATES and (item["captured_at"] is None or _iso(item["captured_at"])))
            obs = parse_observation_date(item["as_of"])
            _check(item["as_of"] is None or (obs and item["as_of"] == obs.isoformat()))
        _history(row)
    body = {k: v for k, v in row.items() if k != "signal_id"}
    _check(row["signal_id"] == hashlib.sha256(_json(body)).hexdigest())


def seal(payload: dict) -> dict:
    """Huella de integridad reproducible sobre los campos admitidos, no una firma de autenticidad."""
    row = {**payload, "signal_id": hashlib.sha256(_json(payload)).hexdigest()}
    validate(row)
    return row


@contextmanager
def _journal(root: Path, *, writing: bool) -> Iterator[int]:
    """Nombre fijo, no seguir enlaces ni aceptar ficheros compartidos. Leer nunca crea nada."""
    _check(not Path(root).is_symlink())
    folder = Path(root) / "history"
    if writing:
        folder.mkdir(mode=0o700, exist_ok=True)
    directory = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        mode = os.O_RDWR | os.O_APPEND | os.O_CREAT if writing else os.O_RDONLY
        fd = os.open(FILENAME, mode | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
        try:
            meta = os.fstat(fd)
            _check(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1)
            _check(meta.st_uid == os.getuid() and meta.st_mode & 0o077 == 0)
            fcntl.flock(fd, (fcntl.LOCK_EX if writing else fcntl.LOCK_SH) | fcntl.LOCK_NB)
            yield fd
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def append(root: Path, row: dict) -> str:
    """Ante archivo lleno, bloqueo o final truncado, detener sin rotar ni borrar."""
    line = _json(row) + b"\n"
    if len(line) > MAX_LINE:
        return "linea_grande"
    validate(json.loads(line))
    with _LOCK, _journal(root, writing=True) as fd:
        n = os.fstat(fd).st_size
        if n + len(line) > MAX_BYTES:
            return "limite_de_archivo"
        if n and os.pread(fd, 1, n - 1) != b"\n":
            return "final_incompleto"
        if os.write(fd, line) != len(line):
            return "escritura_parcial"
    return "guardado"


def read(root: Path) -> Iterator[dict]:
    """Una línea dañada podría esconder un veto: nunca publicar un panel parcial."""
    with _journal(root, writing=False) as fd, os.fdopen(os.dup(fd), "rb") as source:
        remaining = os.fstat(fd).st_size
        _check(remaining <= MAX_BYTES)
        # Prefijo inmutable: soltar enseguida el bloqueo para no impedir nuevas observaciones.
        fcntl.flock(fd, fcntl.LOCK_UN)
        while remaining:
            line = source.readline(min(remaining, MAX_LINE + 1))
            _check(len(line) <= MAX_LINE and line.endswith(b"\n"))
            remaining -= len(line)
            row = json.loads(line)
            validate(row)
            _check(_json(row) + b"\n" == line)
            yield row
