"""Orígenes móviles, embargo y reserva congelada para SPY; el motor nunca se ejecuta."""

from __future__ import annotations

import math
from bisect import bisect_left
from collections import Counter
from collections.abc import Callable
from typing import Any

import numpy as np

from .metrics import auc, classification, comparison, nonoverlap
from .series import CLOSES, Capture, Prices

TRAIN, HOLDOUT = 126, 63


def features(prices: Prices, origin: int) -> np.ndarray | None:
    """No se conoce aún el cierre de entrada. Una laguna invalida toda la ventana."""
    try:
        prior = np.array([prices[i] for i in range(origin - 50, origin)], dtype=float)
    except KeyError:
        return None
    logs = np.log(prior)
    return np.array([prior[-5:].mean() / prior.mean() - 1, logs[-1] - logs[-4],
                     np.diff(logs[-21:]).std()])


def _sigmoid(z):
    return 1 / (1 + np.exp(-np.clip(z, -35, 35)))


def _logit_fit(x: np.ndarray, y: np.ndarray) -> Callable[[np.ndarray], float]:
    """Newton para log-loss total + 5 ||pendientes||², con constante libre."""
    center, sd = x.mean(axis=0), x.std(axis=0)
    scale = np.where(sd > 1e-12, sd, 1)
    design = np.column_stack((np.ones(len(x)), (x - center) / scale))
    beta = np.zeros(design.shape[1])
    penalty = np.diag([0.0] + [10.0] * x.shape[1])
    for _ in range(50):
        p = _sigmoid(design @ beta)
        gradient = design.T @ (p - y) + penalty @ beta
        curvature = design.T @ ((p * (1 - p))[:, None] * design) + penalty
        step = np.linalg.solve(curvature, gradient)
        beta -= step
        if np.max(np.abs(step)) < 1e-9:
            break
    else:
        raise ArithmeticError("El ajuste logístico no ha convergido.")
    return lambda v: float(_sigmoid(beta[0] + ((v - center) / scale) @ beta[1:]))


def fit(x: np.ndarray, y: np.ndarray) -> Callable[[np.ndarray], dict[str, float]]:
    """Los umbrales y parámetros solo se calculan sobre la matriz recibida."""
    p = float((1 + y.sum()) / (2 + len(y)))
    intercept = math.log(p / (1 - p))
    median = np.median(x[:, 2])
    logistic = _logit_fit(x, y)

    def predict(v: np.ndarray) -> dict[str, float]:
        cross, short, vol = v
        momentum = float(_sigmoid(intercept + 0.2 * np.sign(cross)))
        reversal = float(_sigmoid(intercept - 0.2 * math.tanh(short / max(1e-12, math.sqrt(3) * vol))))
        regime = ((x[:, 0] > 0) == (cross > 0)) & ((x[:, 2] > median) == (vol > median))
        conditional = float((y[regime].sum() + 20 * p) / (regime.sum() + 20))
        logit = logistic(v)
        return {"neutral": 0.5, "frecuencia": p, "cruce": momentum, "reversion": reversal,
                "regimen": conditional, "logistica": logit,
                "combinacion": p / 2 + (momentum + reversal + conditional + logit) / 8}

    return predict


def _past(origins: list[int], i: int, horizon: int) -> list[int]:
    """Salida j+h < i−1. Excluye también el último cierre de información."""
    return origins[:bisect_left(origins, i - horizon - 1)]


def walk(prices: Prices, horizon: int) -> tuple[dict, dict, int | None, dict]:
    labels = {i: int(prices[i + horizon] > prices[i]) for i in sorted(prices) if i + horizon in prices}
    x = {i: v for i in labels if (v := features(prices, i)) is not None}
    origins = sorted(x)
    boundary = max(prices, default=0) - horizon - HOLDOUT + 1
    base = _past(origins, boundary, horizon)
    reserve = (boundary if len(prices) >= 252 and len(base) >= TRAIN
               and len({labels[i] for i in base}) == 2 else None)
    audit = Counter({"etiquetas": len(labels), "sin_variables": len(labels) - len(origins)})
    forecasts = {}
    frozen = None
    fitted, first = [], []
    for i in origins:
        tail = reserve is not None and i >= reserve
        if reserve is not None and not tail and i + horizon >= reserve - 1:
            audit["purgadas_antes_reserva"] += 1
            continue
        train = base if tail else _past(origins, i, horizon)
        if len(train) < TRAIN or len({labels[j] for j in train}) < 2:
            audit["sin_entrenamiento"] += 1
            continue
        if not first:
            first = train
        model = frozen
        if model is None:
            model = fit(np.asarray([x[j] for j in train]), np.array([labels[j] for j in train]))
            fitted.append(bisect_left(origins, reserve if tail else i) - len(train))
            if tail:
                frozen = model
        forecasts[i] = model(x[i])
    return labels, forecasts, reserve, {
        **audit, "ajustes": len(fitted), "purga_por_ajuste_min": min(fitted, default=None),
        "purga_por_ajuste_max": max(fitted, default=None), "primer_entrenamiento": len(first),
        "primer_entrenamiento_no_solapado": len(nonoverlap(first, horizon)),
        "entrenamiento_reserva": len(base) if reserve is not None else 0,
        "entrenamiento_reserva_no_solapado": len(nonoverlap(base, horizon)) if reserve is not None else 0,
        "primer_origen_reserva": CLOSES[reserve].date().isoformat() if reserve is not None else None,
    }


def _actions(panel: dict[int, Capture], labels: dict[int, int], forecasts: dict,
             field: str, horizon: int) -> dict:
    usable = [i for i in panel if i in labels and getattr(panel[i], field) is not None]
    y = np.array([labels[i] for i in usable])
    direction = np.array([getattr(panel[i], field) for i in usable])
    common = [i for i in usable if i in forecasts]
    matched = np.array([labels[i] for i in common])
    predictions = np.array([getattr(panel[i], field) for i in common])
    balanced = {k: classification(matched, np.array([forecasts[i][k] >= 0.5 for i in common]))
                for k in (forecasts[common[0]] if common else {})}
    return {**classification(y, direction), "no_solapadas": len(nonoverlap(usable, horizon)),
            "mismo_soporte": {"accion": classification(matched, predictions), "referencias": balanced,
                              "no_solapadas": len(nonoverlap(common, horizon))},
            "compras": int(direction.sum()), "abstenciones": len(panel.keys() & labels.keys()) - len(y)}


def _score(panel: dict[int, Capture], labels: dict[int, int], forecasts: dict, horizon: int,
           reserve: int | None) -> dict:
    """No llamar probabilidad a un score ordinal. Contrastar sobre las mismas filas."""
    scored = sorted(i for i, c in panel.items() if i in labels and c.score is not None)
    ids = [i for i in scored if i in forecasts]
    pairs = [i for i in ids if panel[i].paired_score is not None]
    calibrated = {}
    for i in ids:
        if not panel[i].version:
            continue
        train = _past(scored, min(i, reserve) if reserve is not None else i, horizon)
        train = [j for j in train if panel[j].version == panel[i].version]
        if len(nonoverlap(train, horizon)) < 30 or len({labels[j] for j in train}) < 2:
            continue
        model = _logit_fit(np.array([[panel[j].score] for j in train]), np.array([labels[j] for j in train]))
        calibrated[i] = {**forecasts[i], "score_calibrado": model(np.array([panel[i].score]))}

    def ordinal(indices: list[int], field: str = "score") -> dict:
        y = np.array([labels[i] for i in indices])
        values = np.array([getattr(panel[i], field) for i in indices])
        return {"n": len(indices), "no_solapadas": len(nonoverlap(indices, horizon)),
                "subidas": int(y.sum()), "auc": auc(y, values)}

    return {
        "ordinal": ordinal(scored), "ordinal_comun": ordinal(ids),
        "sin_version": sum(not panel[i].version for i in scored),
        "referencias_comunes": comparison(labels, {i: forecasts[i] for i in ids}, horizon),
        "sin_factor": ordinal(pairs, "paired_score"), "con_factor": ordinal(pairs),
        "calibracion_oos": comparison(labels, calibrated, horizon),
    }


def evaluate(prices: Prices, signals: dict[int, Capture], horizon: int, last_closed: int) -> dict[str, Any]:
    """Separar la serie de referencias de las observaciones atribuibles al motor."""
    labels, forecasts, reserve, audit = walk(prices, horizon)
    dev = {i: f for i, f in forecasts.items() if reserve is None or i < reserve}
    tail = {i: f for i, f in forecasts.items() if reserve is not None and i >= reserve}

    def coverage(indices: dict) -> dict:
        counts = Counter()
        for i in indices:
            if i + horizon >= len(CLOSES):
                counts["fuera_calendario"] += 1
            elif i + horizon > last_closed:
                counts["inmaduras"] += 1
            elif i not in prices:
                counts["sin_entrada"] += 1
            elif i + horizon not in prices:
                counts["sin_salida"] += 1
        usable = labels.keys() & indices.keys()
        return {"sesiones": len(indices), "etiquetadas": len(usable),
                "no_solapadas": len(nonoverlap(usable, horizon)), "exclusiones": dict(counts)}

    result = {"serie_spy": {**audit, "desarrollo": comparison(labels, dev, horizon),
                            "reserva": comparison(labels, tail, horizon)},
              "cobertura_sin_filtrar": coverage(signals)}
    for gate in ("permiso_explicito", "heredada"):
        panel = {i: c for i, c in signals.items() if c.gate == gate}
        result[gate] = {**coverage(panel), "score": _score(panel, labels, forecasts, horizon, reserve),
                        "macro": _actions(panel, labels, forecasts, "macro", horizon),
                        "operativa": _actions(panel, labels, forecasts, "operational", horizon)}
    return result
