"""Simula la compactación sin cambiar fechas, retención, duplicados ni CSV.

Uso: python scripts/compact_history.py --path ruta/decisions.jsonl
Solo --apply crea una copia íntegra al lado del original y lo sustituye.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from contextlib import nullcontext
from pathlib import Path
from typing import TextIO

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import DECISIONS_HISTORY_JSONL
from history_view import compact_history_row
from storage_io import atomic_output, compact_json, writer_lock


def _scan(path: Path, output: TextIO | None = None) -> tuple[int, int]:
    rows = size = 0
    with path.open("rb") as handle:
        for index, raw in enumerate(handle, start=1):
            if not raw.strip():
                continue
            try:
                row = json.loads(raw)
                if not isinstance(row, dict) or not isinstance(row.get("captured_at"), str):
                    raise ValueError("fila no válida")
                line = compact_json(compact_history_row(row)) + "\n"
            except (ValueError, UnicodeError, TypeError) as error:
                raise ValueError(f"Línea {index} ilegible; no se reemplazó el historial.") from error
            rows += 1
            size += len(line.encode("utf-8"))
            if output is not None:
                output.write(line)
    return rows, size


def compact_history(path: Path, *, apply: bool = False) -> dict:
    path = Path(path)
    if path.suffix.lower() != ".jsonl" or not path.is_file() or path.is_symlink():
        raise ValueError("Indica un archivo JSONL normal, no un enlace.")
    # En simulación no se crea ni siquiera el archivo de bloqueo.
    with (writer_lock(path) if apply else nullcontext()):
        original_size = path.stat().st_size
        rows, size = _scan(path)
        report = dict(dry_run=not apply, rows=rows, original_bytes=original_size,
                      projected_bytes=size, backup=None)
        if not apply or not rows:
            return report
        with path.open("rb") as source, tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=f"{path.stem}.backup-", suffix=".jsonl", delete=False
        ) as copy:
            shutil.copyfileobj(source, copy)
            copy.flush()
            os.fsync(copy.fileno())
            backup = Path(copy.name)
        if backup.stat().st_size != original_size:
            raise OSError("Copia incompleta; se conserva el historial original.")
        with atomic_output(path) as output:
            if _scan(backup, output) != (rows, size):
                raise OSError("No coincide la verificación de la copia.")
        report["backup"] = str(backup)
        return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--path", type=Path, default=DECISIONS_HISTORY_JSONL)
    parser.add_argument("--apply", action="store_true", help="Crear copia y sustituir el JSONL")
    args = parser.parse_args()
    print(json.dumps(compact_history(args.path, apply=args.apply), ensure_ascii=False))


if __name__ == "__main__":
    main()
