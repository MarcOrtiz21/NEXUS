"""Audita parejas ya capturadas y etiquetas maduras de SPY. Sólo lectura, sin red ni simulación."""

from __future__ import annotations

import argparse
import json
from bisect import bisect_right
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import pair_journal as journal
from .metrics import auc, nonoverlap
from .series import CAL, CLOSES, NY_TZ, Prices, _gate, _local, timestamp


def _reason(row: dict) -> str:
    if row["kind"] == "rejected":
        return row["reason"]
    if row["calendar_blocked"]:
        return "calendario"
    flags = {**row, "operational_pause_reason": row["paused"], "stale_since": row["stale"]}
    status = _gate(flags, timestamp(row["captured_at"]))
    if status == "permiso_explicito":
        for item in row["data_quality"].values():
            observed = CAL.expected_session_date(timestamp(item["captured_at"]))
            if item["as_of"] != observed.isoformat():
                return "fecha_sin_verificar"
    return status


def _changes(rows: dict[int, dict]) -> dict:
    def changed(field: str) -> int:
        return sum(r["with_history"][field] != r["without_history"][field] for r in rows.values())

    return {"factor_menor_que_uno": sum(r["history_buy_scale"] < 1 for r in rows.values()),
            "factor_aplicado": sum(r["applied_scale"] < 1 for r in rows.values()),
            "cambios_score": changed("score"), "cambios_macro": changed("macro_action"),
            "cambios_accion": changed("operational_action"), "cambios_reparto": changed("allocation")}


def _horizon(eligible: dict[int, dict], prices: Prices, h: int, last: int) -> dict:
    reasons = Counter()
    pairs = {}
    for i, row in sorted(eligible.items()):
        if i + h >= len(CLOSES):
            reasons["fuera_calendario"] += 1
        elif i + h > last:
            reasons["inmaduras"] += 1
        elif i not in prices:
            reasons["sin_entrada"] += 1
        elif i + h not in prices:
            reasons["sin_salida"] += 1
        else:
            pairs[i] = row
    y = np.array([prices[i + h] > prices[i] for i in pairs], dtype=int)
    disjoint = nonoverlap(pairs, h)

    def ordinal(key: str):
        return auc(y, np.array([r[key]["score"] for r in pairs.values()]))

    return {"etiquetadas": len(pairs), "no_solapadas": len(disjoint), "subidas": int(y.sum()),
            "exclusiones": dict(reasons), **_changes(pairs),
            "auc_sin_factor": ordinal("without_history"), "auc_con_factor": ordinal("with_history"),
            "muestra_insuficiente": len(disjoint) < 30 or len(set(y)) < 2}


def audit(root: Path, cutoff: datetime) -> dict:
    now = datetime.now(timezone.utc)
    if cutoff.tzinfo is None or cutoff > now or not CAL.covers(cutoff.astimezone(NY_TZ).date()):
        raise ValueError("Corte fuera de calendario.")
    selected = {}
    counts, rejected = Counter(), Counter()
    for row in journal.read(root):
        when = timestamp(row["captured_at"])
        if when > cutoff:
            counts["posteriores"] += 1
            continue
        counts["intentos_registrados"] += 1
        if row["kind"] == "rejected":
            rejected[row["reason"]] += 1
        else:
            counts["replicas_exactas"] += 1
        i = bisect_right(CLOSES, when)
        if i == len(CLOSES) or not CAL.covers(when.astimezone(NY_TZ).date()):
            counts["fuera_calendario"] += 1
            continue
        # Un descarte posterior no puede hacer reaparecer el plan anterior de la misma sesión.
        if i not in selected or selected[i][0] <= when:
            selected[i] = (when, row)
    statuses = {i: _reason(row) for i, (_, row) in selected.items()}
    eligible = {i: row for i, (_, row) in selected.items() if statuses[i] == "permiso_explicito"}
    local, source = _local(root, "SPY", now)
    last = bisect_right(CLOSES, cutoff) - 1
    prices = {i: p for i, p in local.items() if i <= last}
    return {
        "esquema": 1, "corte_utc": cutoff.astimezone(timezone.utc).isoformat(),
        "modelo": journal.MODEL, "metodo_factor": journal.METHOD,
        "intentos_registrados": counts["intentos_registrados"], "replicas_exactas": counts["replicas_exactas"],
        "descartes": dict(rejected), "posteriores": counts["posteriores"],
        "fuera_calendario": counts["fuera_calendario"], "sesiones": len(selected),
        "estado_ultima_por_sesion": dict(Counter(statuses.values())), "elegibles": len(eligible),
        "diferencias_elegibles": _changes(eligible),
        "spy": {**source, "hasta_corte": len(prices),
                "ultimo": CLOSES[max(prices)].date().isoformat() if prices else None},
        "sesiones_futuras_spy": {str(h): _horizon(eligible, prices, h, last) for h in (5, 20)},
    }


def report(result: dict) -> str:
    lines = ["Contraste de propuestas, no operaciones. No se recalibra el motor.",
             f"Intentos registrados: {result['intentos_registrados']}; réplicas exactas: "
             f"{result['replicas_exactas']}; descartes: {result['descartes'] or 'ninguno'}.",
             "Las escrituras fallidas sólo figuran en los contadores del observador.",
             f"Última por sesión: {result['sesiones']}; elegibles: {result['elegibles']}; "
             f"estados: {result['estado_ultima_por_sesion'] or 'ninguno'}.",
             "Factor heredado: 80 capturas como máximo, días naturales. "
             "Etiquetas siguientes: cierres exactos de SPY en sesiones NYSE."]
    for h, metrics in result["sesiones_futuras_spy"].items():
        lines.append(f"{h} sesiones: {metrics['etiquetadas']} pares, {metrics['no_solapadas']} no solapados; "
                     f"cambio de score en {metrics['cambios_score']}, de acción en {metrics['cambios_accion']} "
                     f"y de reparto en {metrics['cambios_reparto']}. "
                     f"Pendientes o sin cierre: {metrics['exclusiones'] or 'ninguno'}. "
                     + ("Muestra insuficiente." if metrics["muestra_insuficiente"] else "Sólo descriptivo."))
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datos", type=Path, required=True, help="Directorio data del diario y de la caché.")
    parser.add_argument("--corte", help="Última señal y cierre admisibles (ISO 8601 con zona).")
    parser.add_argument("--json", action="store_true", help="Sólo métricas agregadas.")
    args = parser.parse_args()
    cutoff = timestamp(args.corte) if args.corte is not None else datetime.now(timezone.utc)
    if cutoff is None:
        parser.error("Se requiere fecha y hora ISO 8601 con zona.")
    try:
        result = audit(args.datos, cutoff)
    except FileNotFoundError:
        parser.error("No hay diario de parejas. Esta consulta no lo crea.")
    except (ValueError, KeyError, TypeError, RecursionError, OSError):
        parser.error("Diario o corte no verificable. No se publican resultados parciales.")
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) if args.json else report(result))


if __name__ == "__main__":
    main()
