"""Punto de entrada de la investigación. Solo emite agregados por pantalla."""

from __future__ import annotations

import argparse
import json
from bisect import bisect_right
from datetime import datetime, timezone
from pathlib import Path

from . import forecast, policy
from .series import CAL, CLOSES, NY_TZ, captures, market, timestamp

GATES = {"permiso_explicito": "Permiso explícito verificable", "heredada": "Hipótesis heredada"}
NAMES = {"neutral": "50 %", "frecuencia": "Frecuencia", "cruce": "Cruce 5/50",
         "reversion": "Reversión 3", "regimen": "Régimen", "logistica": "Logística",
         "combinacion": "Combinación", "banda_0_5": "Banda actual >0,5 pp",
         "mantener": "Mantener inicial", "banda_5": "Banda >5 pp",
         "confirmacion": "Confirmar 2 cierres", "spy_pasivo": "SPY pasivo"}


def evaluate(root: Path, cutoff: datetime, online: bool = False) -> dict:
    if cutoff.tzinfo is None or cutoff > datetime.now(timezone.utc) or not CAL.covers(cutoff.astimezone(NY_TZ).date()):
        raise ValueError("El corte debe tener zona, no ser futuro y caer dentro del calendario verificado.")
    path = root / "history" / "decisions.jsonl"
    if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError("Falta history/decisions.jsonl en el directorio de datos indicado.")
    signals, audit = captures(path, cutoff)
    prices, sources = market(root, cutoff, online)
    last_closed = bisect_right(CLOSES, cutoff) - 1
    return {
        "protocolo": 1, "corte_utc": cutoff.astimezone(timezone.utc).isoformat(),
        "modo": "cache_y_extension_publica" if online else "solo_cache",
        "capturas": audit, "fuentes": sources,
        "prediccion": {str(h): forecast.evaluate(prices["SPY"], signals, h, last_closed) for h in (5, 20)},
        "asignacion": {key: policy.evaluate(prices, signals, key) for key in GATES},
    }


def _fmt(number: float | None, decimals: int = 4) -> str:
    return f"{number:.{decimals}f}".replace(".", ",") if number is not None else "n/d"


def _sample(item: dict) -> str:
    return f"{item['n']}/{item['no_solapadas']}"


def _interval(pair: dict) -> str:
    ci = pair["ic95"]
    return f"[{_fmt(ci[0])}; {_fmt(ci[1])}]" if ci else "n/d"


def _reference_table(panel: dict) -> list[str]:
    dev, test = panel["desarrollo"], panel["reserva"]
    lines = [
        f"Primer ajuste: {panel['primer_entrenamiento']}/{panel['primer_entrenamiento_no_solapado']}. "
        f"Desarrollo: {_sample(dev)}. Purga previa a reserva: {panel.get('purgadas_antes_reserva', 0)}. "
        f"Entrenamiento congelado: {panel['entrenamiento_reserva']}/{panel['entrenamiento_reserva_no_solapado']}. "
        f"Reserva: {_sample(test)} desde {panel['primer_origen_reserva'] or 'n/d'}.",
        "",
    ]
    if not test["n"]:
        return lines + ["Sin reserva suficiente. El JSON distingue desarrollo y exclusiones.", ""]
    base = test["modelos"]["frecuencia"]
    lines += [f"Subidas observadas en reserva: {base['subidas']}/{test['n']}. "
              f"Frecuencia pronosticada: {_fmt(next(b['prevista'] for b in base['calibracion'] if b['n']))}.", "",
              "| Referencia | Brier desarrollo | Brier reserva | Log reserva | AUC reserva | "
              "Acierto eq. | Δ Brier no solapado vs frecuencia [IC 95 %] |",
              "|---|---:|---:|---:|---:|---:|---:|"]
    for key, m in test["modelos"].items():
        pair = m["delta_no_solapado"]
        brier = dev["modelos"].get(key, {}).get("brier")
        lines.append(f"| {NAMES[key]} | {_fmt(brier)} | {_fmt(m['brier'])} | {_fmt(m['perdida_log'])} | "
                     f"{_fmt(m['auc'])} | {_fmt(m['acierto_equilibrado'])} | "
                     f"{_fmt(pair['media'])} {_interval(pair)} |")
    lines.append("")
    if all(m["brier"] >= test["modelos"]["neutral"]["brier"] for m in test["modelos"].values()):
        lines += ["En esta reserva ninguna referencia reduce el Brier del 50 % fijo. "
                  "No implica que el 50 % sea una estimación adecuada en otros periodos.", ""]
    return lines


def report(result: dict) -> str:
    audit = result["capturas"]
    lines = ["# NEXUS · Contraste en sombra", "",
             "**No concluyente para sustituir el motor.** Sin cambios ni transacciones. "
             "La reserva de SPY evalúa referencias, no el historial del motor.", "",
             f"Corte UTC: {result['corte_utc']}. Filas hasta el corte: "
             f"{audit['filas'] - audit.get('posteriores', 0)}; sesiones: {audit['sesiones']}. "
             f"Parejas verificables antes/después del modificador: {audit['parejas_verificables']}. "
             f"Filas con permiso afirmativo: {audit['con_permiso_explicito']}; "
             f"sesiones que además superan calidad y vetos: {audit['estados'].get('permiso_explicito', 0)}.",
             "No se deduce el factor a partir del score final. Los recuentos se dan como "
             "**nominal/no solapado**, no como observaciones independientes.", "",
             "| ETF | Cierres locales | Solape | Ampliación | Último cierre |",
             "|---|---:|---:|---:|---|"]
    for ticker, data in result["fuentes"].items():
        extension = data.get("yahoo", {})
        lines.append(f"| {ticker} | {data['locales']} | {extension.get('solape', 'n/d')} | "
                     f"{extension.get('nuevos', extension.get('estado', 'no solicitada'))} | "
                     f"{data['fin'] or 'n/d'} |")
    lines += ["", "Fuente: Close diario de Yahoo Finance en USD, sin ajuste por dividendos. "
              "La ampliación opcional exige al menos 20 solapes por ETF y discrepancia máxima de medio céntimo. "
              "Es una reconstrucción con los precios disponibles hoy, no una copia histórica de cada publicación.",
              "", "## 1. Predicción", "",
              "Cierre de entrada estrictamente posterior, salida exacta. Cada entrenamiento excluye "
              "etiquetas pendientes y deja una sesión de embargo. Menor Brier/log es mejor. "
              "Sin IC con menos de 12 ventanas disjuntas.", ""]
    for horizon, panel in result["prediccion"].items():
        raw = panel["cobertura_sin_filtrar"]
        lines += [f"### {horizon} sesiones", "",
                  f"Antes de filtrar permisos y calidad: {raw['etiquetadas']}/{raw['no_solapadas']} "
                  f"etiquetas entre {raw['sesiones']} sesiones. No son operaciones.", ""]
        for gate, name in GATES.items():
            track = panel[gate]
            score, act = track["score"], track["operativa"]
            common = score["ordinal_comun"]
            line = (f"- {name}: {track['sesiones']} sesiones elegibles. "
                    f"Score {_sample(score['ordinal'])}, AUC {_fmt(score['ordinal']['auc'])}. "
                    f"Acciones direccionales {_sample(act)}, abstenciones {act['abstenciones']}, "
                    f"acierto equilibrado {_fmt(act['acierto_equilibrado'])}.")
            if common["n"]:
                refs = score["referencias_comunes"]["modelos"]
                line += (f" Sobre {_sample(common)} comunes, AUC del score {_fmt(common['auc'])}, "
                         f"frecuencia {_fmt(refs['frecuencia']['auc'])}, logística {_fmt(refs['logistica']['auc'])}.")
            if score["calibracion_oos"]["n"] == 0:
                line += " Sin muestra para calibrar el score."
            else:
                calibrated = score["calibracion_oos"]
                line += (f" Calibración del score sobre {_sample(calibrated)}: "
                         f"Brier {_fmt(calibrated['modelos']['score_calibrado']['brier'])} frente a "
                         f"{_fmt(calibrated['modelos']['frecuencia']['brier'])} de la frecuencia.")
            lines.append(line)
        lines += ["", "**Serie de referencias SPY, distinta de las capturas:**", ""]
        lines.extend(_reference_table(panel["serie_spy"]))
    lines += ["## 2. Asignación simulada", "", "Precios de cierre sin dividendos, sin ejecución garantizada. "
              "Las reglas no usan el panel predictivo. Costes por dólar comprado o vendido, incluida entrada. "
              "Rotación bruta acumulada. Caída máxima como magnitud positiva.", ""]
    for gate, name in GATES.items():
        p = result["asignacion"][gate]
        if "costes_pb" not in p:
            lines += [f"**{name}:** sin simulación ({p['estado'].replace('_', ' ')}).", ""]
            continue
        lines += [f"**{name}:** {p['inicio']} a {p['fin']}, {p['objetivos_en_periodo']} objetivos y "
                  f"{p['intervalos']} intervalos de cierre. No reproduce una cuenta.", "",
                  "| Regla | Retorno 0/10/25 pb (%) | Caída 10 pb (%) | Rotación 10 pb (%) | "
                  "Cambios | Δ log diaria 10 pb vs actual (pb) [IC 95 %] |",
                  "|---|---:|---:|---:|---:|---:|"]
        for rule, stats in p["costes_pb"]["10"].items():
            returns = " / ".join(_fmt(p["costes_pb"][fee][rule]["retorno_neto_pct"], 2)
                                 for fee in ("0", "10", "25"))
            delta = stats["delta_log_diaria_pb"]
            lines.append(f"| {NAMES[rule]} | {returns} | {_fmt(stats['caida_max_pct'], 2)} | "
                         f"{_fmt(stats['rotacion_bruta_pct'], 2)} | {stats['cambios_tras_entrada']} | "
                         f"{_fmt(delta['media'])} {_interval(delta)} |")
        lines.append("")
        intervals = [m["delta_log_diaria_pb"]["ic95"] for k, m in p["costes_pb"]["10"].items()
                     if k != policy.CURRENT]
        if all(ci and ci[0] <= 0 <= ci[1] for ci in intervals):
            lines += ["Todos los intervalos frente a la banda actual incluyen cero. El orden de "
                      "este tramo no demuestra que una política sea superior.", ""]
    return "\n".join(lines + [
        "**Siguiente contraste:** guardar en sombra fechas y calidad mínima por ETF aunque se compacte "
        "el historial, versión, score previo, factor aplicado y resultado emparejado. Repetir con "
        "un tramo nuevo sin retocar parámetros. Ver el protocolo y el JSON para calibración, cobertura "
        "y purgas completas.",
    ])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datos", type=Path, required=True, help="Directorio data de NEXUS (lectura).")
    parser.add_argument("--corte", help="Última captura y cierre elegibles, ISO 8601 con zona (por defecto, ahora).")
    parser.add_argument("--ampliar-yahoo", action="store_true", help="Consultar solo los cinco ETF públicos.")
    parser.add_argument("--json", action="store_true", help="Métricas agregadas completas en lugar de Markdown.")
    args = parser.parse_args()
    cutoff = timestamp(args.corte) if args.corte is not None else datetime.now(timezone.utc)
    if cutoff is None:
        parser.error("Se requiere fecha y hora ISO 8601 con zona.")
    try:
        result = evaluate(args.datos, cutoff, args.ampliar_yahoo)
    except ValueError as exc:
        parser.error(str(exc))
    except OSError:
        parser.error("No se pudo leer el historial; verifica la ruta y los permisos.")
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) if args.json else report(result))


if __name__ == "__main__":
    main()
