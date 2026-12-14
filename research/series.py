"""Lectura acotada de capturas y cierres. No importar config ni servicios con efectos."""

from __future__ import annotations

import json
import math
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from market_calendar import DEFAULT_US_EQUITY_CALENDAR as CAL, NY_TZ, parse_observation_date

ASSETS = ("SPY", "QQQ", "TLT", "GLD", "UUP")
CLOSES = tuple(
    close.astimezone(timezone.utc)
    for n in range((CAL.verified_through - CAL.verified_from).days + 1)
    if (close := CAL.session_close(CAL.verified_from + timedelta(days=n)))
)
INDEX = {close.date(): i for i, close in enumerate(CLOSES)}
Prices = dict[int, float]


def timestamp(value: Any) -> datetime | None:
    """Sin zona no hay orden causal verificable."""
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (ValueError, OverflowError):
        return None


def number(value: Any) -> bool:
    return type(value) in (float, int) and abs(value) < 1e100 and math.isfinite(value)


@dataclass(frozen=True)
class Capture:
    when: datetime
    gate: str
    score: float | None
    macro: int | None
    operational: int | None
    target: tuple[float, ...] | None
    paired_score: float | None = None
    version: str | None = None


def _gate(row: dict, when: datetime) -> str:
    if "actionable" in row and row["actionable"] is not True:
        return "sin_permiso"
    if row.get("market_status") not in ("HEALTHY", "CAUTION") or row.get("operational_pause_reason"):
        return "pausa_o_bloqueo"
    if row.get("stale_since"):
        return "caducada"
    quality = row.get("data_quality")
    explicit = "actionable" in row
    if not isinstance(quality, dict):
        return "calidad_sin_verificar"
    for ticker in ASSETS:
        item = quality.get("Assets." + ticker)
        if not isinstance(item, dict) or item.get("status") != "OK":
            return "calidad_sin_verificar"
        captured = timestamp(item.get("captured_at"))
        if not captured or captured > when:
            return "sellos_invalidos"
        if explicit or item.get("as_of") is not None:
            observed = parse_observation_date(item.get("as_of"))
            if observed != CAL.expected_session_date(when) or observed > captured.astimezone(NY_TZ).date():
                return "fecha_sin_verificar"
    return "permiso_explicito" if explicit else "heredada"


def _target(data: Any) -> tuple[float, ...] | None:
    if not isinstance(data, dict) or data.keys() - {*ASSETS, "CASH"}:
        return None
    values = tuple(data.get(asset, 0) for asset in (*ASSETS, "CASH"))
    if not all(number(v) and v >= 0 for v in values) or not math.isclose(sum(values), 100):
        return None
    return tuple(value / 100 for value in values)


def _direction(action: Any) -> int | None:
    if action in ("COMPRAR", "COMPRAR PARCIAL"):
        return 1
    if action in ("ESPERAR", "ESPERAR / NO ABRIR", "REDUCIR RIESGO"):
        return 0
    return None


def _pair(row: dict, when: datetime, score: float | None) -> float | None:
    """Solo acepta el valor previo registrado, nunca lo infiere del resultado."""
    before, factor = row.get("score_before_history"), row.get("history_buy_scale")
    stamp = timestamp(row.get("history_as_of"))
    if (not isinstance(row.get("model_version"), str) or not row["model_version"].strip()
            or not stamp or stamp > when
            or type(before) is not int or not number(factor) or factor not in (1, 0.85, 0.7)):
        return None
    after = 50 + round((before - 50) * factor) if before > 50 and factor < 1 else before
    return max(0, min(100, before)) if score == max(0, min(100, after)) else None


def captures(path: Path, cutoff: datetime) -> tuple[dict[int, Capture], dict]:
    """La última lectura manda, aunque sea un veto o una fila sin objetivo válido."""
    latest: dict[int, Capture] = {}
    counts = Counter(filas=0, invalidas=0, posteriores=0, con_permiso_explicito=0,
                     con_score_previo=0, con_factor=0)
    with path.open("rb") as source:
        for line in source:
            counts["filas"] += 1
            try:
                row = json.loads(line)
            except (ValueError, UnicodeDecodeError):
                counts["invalidas"] += 1
                continue
            when = timestamp(row.get("captured_at")) if isinstance(row, dict) else None
            if not when:
                counts["invalidas"] += 1
                continue
            if when > cutoff:
                counts["posteriores"] += 1
                continue
            i = bisect_right(CLOSES, when)
            if not CAL.covers(when.astimezone(NY_TZ).date()) or i == len(CLOSES):
                counts["fuera_calendario"] += 1
                continue
            counts["con_permiso_explicito"] += row.get("actionable") is True
            counts["con_score_previo"] += number(row.get("score_before_history"))
            counts["con_factor"] += number(row.get("history_buy_scale"))
            if i in latest and latest[i].when > when:
                continue
            score = row.get("score")
            score = score if number(score) and 0 <= score <= 100 else None
            version = row.get("model_version")
            latest[i] = Capture(
                when, _gate(row, when), score, _direction(row.get("macro_action")),
                _direction(row.get("operational_action", row.get("action"))),
                _target(row.get("allocation")), _pair(row, when, score),
                version.strip() if isinstance(version, str) else None,
            )
    return dict(sorted(latest.items())), {
        **counts, "sesiones": len(latest), "estados": dict(Counter(c.gate for c in latest.values())),
        "parejas_verificables": sum(c.paired_score is not None for c in latest.values()),
    }


def _local(root: Path, ticker: str, now: datetime) -> tuple[Prices, dict]:
    prices: Prices = {}
    conflicts = set()
    counts = Counter()
    folder = root / "cache" / "chart_series" / ticker.lower() / "1d"
    expected = {"ticker": ticker, "yf_ticker": ticker, "interval": "1d", "timezone": NY_TZ.key,
                "session": "regular", "adjustment": "unadjusted"}
    for path in sorted(folder.glob("*.json")):
        try:
            if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
                raise ValueError
            series = json.loads(path.read_bytes())
            if (not isinstance(series, dict) or series.get("adjusted") is not False
                    or any(series.get(k) != v for k, v in expected.items())
                    or not isinstance(series.get("points"), list)):
                raise ValueError
            fetched = timestamp(series.get("fetched_at"))
            if not fetched or fetched > now:
                raise ValueError
        except (ValueError, OSError):
            counts["archivos_rechazados"] += 1
            continue
        for point in series["points"]:
            if not isinstance(point, dict):
                continue
            day = parse_observation_date(point.get("date"))
            i, price = INDEX.get(day), point.get("close")
            if i is None or point.get("date") != day.isoformat():
                continue
            if CLOSES[i] > fetched or not number(price) or price <= 0:
                counts["parciales_o_invalidos"] += 1
            elif i in prices and prices[i] != price:
                conflicts.add(i)
            else:
                prices[i] = float(price)
    for i in conflicts:
        del prices[i]
    return prices, {**counts, "conflictos": len(conflicts), "locales": len(prices)}


def _extend(local: Prices, public: Prices) -> dict:
    """Garantiza el mismo producto por solapamiento *antes* de anexar el tramo nuevo."""
    overlap = local.keys() & public.keys()
    delta = max((abs(local[i] - public[i]) for i in overlap), default=None)
    audit = {"solape": len(overlap), "desvio_max_usd": delta}
    if len(overlap) < 20 or delta > 0.005:
        return {**audit, "estado": "solape_insuficiente_o_incompatible"}
    start, stop = max(local) + 1, max(public)
    if any(i not in public for i in range(start, stop + 1)):
        return {**audit, "estado": "extension_incompleta"}
    local.update({i: public[i] for i in range(start, stop + 1)})
    return {**audit, "estado": "verificada", "nuevos": max(0, stop - start + 1)}


def _public(ticker: str, local: Prices, provider: Any) -> dict:
    """Consulta voluntaria; ni fechas personales, ni activos fuera del universo fijo."""
    asset = provider.Ticker(ticker)
    table = asset.history(period="2y", interval="1d", auto_adjust=False, back_adjust=False,
                          actions=True, prepost=False, repair=False, timeout=12)
    fetched = datetime.now(timezone.utc)
    expected = {"symbol": ticker, "currency": "USD", "exchangeTimezoneName": NY_TZ.key,
                "instrumentType": "ETF", "dataGranularity": "1d"}
    if (table.empty or str(table.index.tz) != NY_TZ.key or not table.index.is_unique
            or any(asset.history_metadata.get(k) != v for k, v in expected.items())
            or not {"Close", "Dividends", "Stock Splits"} <= set(table.columns)
            or (table["Stock Splits"] != 0).any()):
        return {"estado": "metadatos_o_splits_no_validos"}
    public = {}
    for ts, value in table["Close"].items():
        i = INDEX.get(ts.date())
        if i is not None and CLOSES[i] <= fetched and math.isfinite(value) and value > 0:
            public[i] = float(value)
    return {**_extend(local, public), "splits": 0, "dividendos_excluidos": int((table["Dividends"] > 0).sum())}


def market(root: Path, cutoff: datetime, online: bool = False) -> tuple[dict[str, Prices], dict]:
    """No acceder a la red por defecto; no escribir series, cookies ni credenciales en NEXUS."""
    prices, audit = {}, {}
    now = datetime.now(timezone.utc)
    for ticker in ASSETS:
        prices[ticker], audit[ticker] = _local(root, ticker, now)
    if online:
        import tempfile
        import yfinance as yf
        with tempfile.TemporaryDirectory(prefix="nexus-investigacion-") as tmp:
            yf.set_tz_cache_location(tmp)
            for ticker in ASSETS:
                try:
                    if audit[ticker]["conflictos"]:
                        result = {"estado": "conflicto_local"}
                    else:
                        result = _public(ticker, prices[ticker], yf)
                except Exception:
                    result = {"estado": "proveedor_no_disponible"}
                audit[ticker]["yahoo"] = {**result, "version_yfinance": yf.__version__}
    for ticker in ASSETS:
        px = prices[ticker] = {i: p for i, p in prices[ticker].items() if CLOSES[i] <= cutoff}
        audit[ticker].update(cierres=len(px),
                             inicio=CLOSES[min(px)].date().isoformat() if px else None,
                             fin=CLOSES[max(px)].date().isoformat() if px else None)
    return prices, audit
