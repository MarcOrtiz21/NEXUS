"""Métricas emparejadas y trazabilidad del denominador. Sin supuestos IID diarios."""

from __future__ import annotations

from collections.abc import Iterable

import numpy as np


def nonoverlap(origins: Iterable[int], horizon: int) -> list[int]:
    """La salida de una ventana puede coincidir con la entrada de la siguiente."""
    chosen = []
    for i in sorted(origins):
        if not chosen or i >= chosen[-1] + horizon:
            chosen.append(i)
    return chosen


def paired(values: np.ndarray, block: int, minimum: int) -> dict:
    """IC descriptivo circular. Los remuestreos nunca rompen una pareja."""
    n = len(values)
    result = {"n": n, "media": float(values.mean()) if n else None, "ic95": None}
    if n >= minimum:
        rng = np.random.default_rng(20261214)
        starts = rng.integers(0, n, size=(2_000, (n + block - 1) // block))
        indices = ((starts[:, :, None] + np.arange(block)) % n).reshape(2_000, -1)[:, :n]
        means = values[indices].mean(axis=1)
        result["ic95"] = np.percentile(means, [2.5, 97.5]).tolist()
    return result


def auc(y: np.ndarray, values: np.ndarray) -> float | None:
    """Probabilidad de ordenación correcta, medio acierto en cada empate."""
    falls = np.sort(values[y == 0])
    rises = values[y == 1]
    if not len(falls) or not len(rises):
        return None
    ranks = np.searchsorted(falls, rises, "left") + np.searchsorted(falls, rises, "right")
    return float(ranks.mean() / (2 * len(falls)))


def classification(y: np.ndarray, direction: np.ndarray) -> dict:
    hits = y == direction
    balanced = None
    if np.any(y == 0) and np.any(y == 1):
        balanced = float((hits[y == 0].mean() + hits[y == 1].mean()) / 2)
    return {"n": len(y), "subidas": int(y.sum()), "pronosticos_alcistas": int(direction.sum()),
            "acierto": float(hits.mean()) if len(y) else None,
            "acierto_equilibrado": balanced}


def probabilities(y: np.ndarray, estimate: np.ndarray) -> dict:
    """Las probabilidades extremas se acotan solo para tomar logaritmos."""
    safe = np.clip(estimate, 1e-12, 1 - 1e-12)
    edges = [0, 0.4, 0.5, 0.6, 1]
    bins = []
    for left, right in zip(edges, edges[1:]):
        mask = (estimate >= left) & ((estimate < right) if right < 1 else (estimate <= right))
        bins.append({"desde": left, "hasta": right, "n": int(mask.sum()),
                     "prevista": float(estimate[mask].mean()) if mask.any() else None,
                     "observada": float(y[mask].mean()) if mask.any() else None})
    return {
        **classification(y, estimate >= 0.5), "auc": auc(y, estimate),
        "brier": float(np.mean((estimate - y) ** 2)),
        "perdida_log": float(-np.mean(y * np.log(safe) + (1 - y) * np.log1p(-safe))),
        "calibracion": bins,
    }


def comparison(labels: dict[int, int], forecasts: dict[int, dict[str, float]], horizon: int) -> dict:
    """Todos los candidatos de una tabla comparten exactamente los mismos orígenes."""
    origins = sorted(forecasts.keys() & labels.keys())
    if not origins:
        return {"n": 0, "no_solapadas": 0, "modelos": {}}
    disjoint = nonoverlap(origins, horizon)
    ids = np.searchsorted(origins, disjoint)
    y = np.array([labels[i] for i in origins])
    p0 = np.array([forecasts[i]["frecuencia"] for i in origins])
    models = {}
    for name in forecasts[origins[0]]:
        p = np.array([forecasts[i][name] for i in origins])
        losses = (p - y) ** 2 - (p0 - y) ** 2
        models[name] = {**probabilities(y, p), "delta_brier": float(losses.mean()),
                        "delta_no_solapado": paired(losses[ids], block=3, minimum=12)}
    return {"n": len(y), "no_solapadas": len(disjoint), "modelos": models}
