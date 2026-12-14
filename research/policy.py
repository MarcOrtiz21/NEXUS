"""Comparación hipotética de asignaciones, sin cuenta, saldos ni operaciones reales."""

from __future__ import annotations

import math

import numpy as np

from .metrics import paired
from .series import ASSETS, CLOSES, Capture, Prices

# Valores congelados para contrastar la regla de 2c10789; no dependen de preferencias.
CURRENT = "banda_0_5"
RULES = (CURRENT, "mantener", "banda_5", "confirmacion", "spy_pasivo")


def _rebalance(held: np.ndarray, target: np.ndarray, bp: int) -> tuple[np.ndarray, float, float]:
    """Encontrar neto + comisión sobre el nominal real negociado = valor previo."""
    value, rate = held.sum(), bp / 10_000

    def traded(net):
        return np.abs(net * target[:-1] - held[:-1]).sum()

    lo, hi = 0.0, value
    if rate:
        for _ in range(50):
            mid = (lo + hi) / 2
            if mid + rate * traded(mid) > value:
                hi = mid
            else:
                lo = mid
    amount = float(traded(hi))
    return hi * target, amount / value, rate * amount


def _simulate(ratios: np.ndarray, targets: list[tuple | None], rule: str, bp: int) -> tuple[dict, np.ndarray]:
    """La valoración es anterior al cambio de pesos; un día sin señal conserva las posiciones."""
    held = np.zeros(len(ASSETS) + 1)
    held[-1] = 1
    last = previous = None
    peak = 1
    drawdown = turnover = fees = 0.0
    events, logs = 0, []
    for ratio, target in zip(ratios, targets, strict=True):
        before = held.sum()
        held[:-1] *= ratio
        if target is not None:
            desired = np.array(target)
            if rule == "spy_pasivo":
                desired[:] = 0
                desired[0] = 1
            if last is None:
                execute = True
            else:
                delta = round(float(np.max(np.abs(desired - last))) * 100, 10)
                execute = (rule not in ("mantener", "spy_pasivo")
                           and delta > (5 if rule == "banda_5" else 0.5)
                           and (rule != "confirmacion" or previous == target))
            if execute:
                held, fraction, fee = _rebalance(held, desired, bp)
                turnover += fraction
                fees += fee
                events += 1
                last = desired
        previous = target
        current = held.sum()
        logs.append(math.log(current / before))
        peak = max(peak, current)
        drawdown = max(drawdown, 1 - current / peak)
    # La entrada por sí sola no ocupa una sesión de rendimiento. Cargar su gasto
    # al primer intervalo de cierre a cierre sin alterar la trayectoria ni el total.
    logs[1] += logs[0]
    return {
        "retorno_neto_pct": float(100 * (held.sum() - 1)), "caida_max_pct": float(100 * drawdown),
        "rotacion_bruta_pct": float(100 * turnover), "gastos_pct_inicial": float(100 * fees),
        "cambios_tras_entrada": max(0, events - 1),
    }, np.array(logs[1:])


def evaluate(prices: dict[str, Prices], signals: dict[int, Capture], gate: str) -> dict:
    """Intervalo comparable y sin huecos. Una fecha ausente jamás se rellena."""
    candidates = {i: c.target for i, c in signals.items() if c.gate == gate and c.target is not None}
    result = {"objetivos_validos": len(candidates)}
    if not candidates or any(not prices.get(t) for t in ASSETS):
        return {**result, "estado": "sin_objetivos_o_series"}
    first = max(min(prices[t]) for t in ASSETS)
    end = min(max(prices[t]) for t in ASSETS)
    eligible = [i for i in candidates if first <= i <= end]
    result.update(objetivos_en_periodo=len(eligible), fuera_de_periodo=len(candidates) - len(eligible))
    if not eligible or min(eligible) >= end:
        return {**result, "estado": "sin_intervalo_comun"}
    start = min(eligible)
    span = range(start, end + 1)
    if any(i not in prices[t] for t in ASSETS for i in span):
        return {**result, "estado": "faltan_cierres_interiores"}
    cube = np.array([[prices[t][i] for t in ASSETS] for i in span])
    ratios = np.ones_like(cube, dtype=float)
    ratios[1:] = cube[1:] / cube[:-1]
    targets = [candidates.get(i) for i in span]
    cases = {}
    for bp in (0, 10, 25):
        stats, logs = {}, {}
        for rule in RULES:
            stats[rule], logs[rule] = _simulate(ratios, targets, rule, bp)
            difference = (logs[rule] - logs[CURRENT]) * 10_000
            stats[rule]["delta_log_diaria_pb"] = paired(difference, block=5, minimum=60)
        cases[str(bp)] = stats
    return {
        **result, "estado": "solo_simulacion", "inicio": CLOSES[start].date().isoformat(),
        "fin": CLOSES[end].date().isoformat(), "cierres": len(span), "intervalos": end - start,
        "sin_objetivo": len(span) - len(eligible), "costes_pb": cases,
    }
