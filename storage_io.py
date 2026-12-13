"""Primitivas locales compartidas por el motor y la ejecución sin interfaz."""
from __future__ import annotations

import fcntl
import json
import math
import os
import tempfile
from contextlib import contextmanager
from numbers import Integral, Real
from pathlib import Path
from typing import Any, Iterator


@contextmanager
def file_lock(lock_path: Path, *, blocking: bool = True) -> Iterator[bool]:
    """Bloquear un lateral estable: reemplazar el archivo de datos cambia su inodo."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            if blocking:
                raise
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def writer_lock(path: Path):
    # No usar el cerrojo global del scheduler: puede estar esperando al motor.
    return file_lock(path.with_name(f".{path.name}.lock"))


def json_values(value: Any) -> Any:
    """Copia JSON, sin contaminar el cálculo original con normalizaciones de disco."""
    if isinstance(value, dict):
        return {key: json_values(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_values(item) for item in value]
    if value is None or type(value) in (int, str, bool):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Integral):
        return int(value)
    if isinstance(value, Real):
        return float(value) if math.isfinite(value) else None
    return value


def compact_json(value: Any) -> str:
    return json.dumps(value, allow_nan=False, ensure_ascii=False, separators=(",", ":"))


@contextmanager
def atomic_output(path: Path) -> Iterator[Any]:
    """El llamante tiene el bloqueo de escritura. Mismo directorio y volumen."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
    )
    try:
        with handle:
            yield handle
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(handle.name, path)
    finally:
        Path(handle.name).unlink(missing_ok=True)


def save_json(path: Path, payload: Any) -> None:
    with writer_lock(path), atomic_output(path) as handle:
        handle.write(compact_json(json_values(payload)))


def append_jsonl(path: Path, payload: dict[str, Any]) -> None:
    """Dentro del bloqueo común con el CSV. Conserva una cola truncada al aislarla."""
    line = (compact_json(payload) + "\n").encode("utf-8")
    with path.open("a+b") as handle:
        size = os.fstat(handle.fileno()).st_size
        if size and os.pread(handle.fileno(), 1, size - 1) != b"\n":
            line = b"\n" + line
        handle.write(line)
