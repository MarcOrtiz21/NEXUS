"""
Paper trading / seguimiento de P&L virtual de señales NEXUS.
"""

from __future__ import annotations

import json
import math
import threading
from collections import deque
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from config import (
    PAPER_PORTFOLIO_JSON, PAPER_REBALANCE_THRESHOLD_PP, PAPER_TRADES_JSONL, PAPER_VALUATIONS_JSONL,
)

_PAPER_IO_LOCK = threading.RLock()


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load_portfolio(path: Path = PAPER_PORTFOLIO_JSON) -> Dict[str, Any]:
    if not path.exists():
        return {
            "cash_pct": 100.0,
            "holdings": {},
            "entry_prices": {},
            "last_action": None,
            "last_score": None,
            "last_update": None,
            "starting_value": 100000.0,
            "current_value": 100000.0,
            "benchmark_spy_entry_price": None,
            "benchmark_start_value": 100000.0,
            "benchmark_current_value": 100000.0,
        }
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else {}
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"No se pudo leer la cartera virtual: {path}") from exc


def _save_portfolio(portfolio: Dict[str, Any], path: Path = PAPER_PORTFOLIO_JSON) -> None:
    with _PAPER_IO_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(portfolio, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)


def _append_record(record: Dict[str, Any], path: Path) -> None:
    with _PAPER_IO_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def _records(path: Path) -> Iterator[Dict[str, Any]]:
    if not path.exists():
        return
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                yield item


def _positive(value: Any) -> bool:
    return isinstance(value, (float, int)) and math.isfinite(value) and value > 0


def _percentages(values: Dict[str, float]) -> Dict[str, float]:
    """Compara pesos relativos, sin que influya la presencia de activos al 0 %."""
    if any(not _positive(value) and value != 0 for value in values.values()):
        raise ValueError("Reparto de cartera inválido.")
    total = sum(values.values())
    if not total:
        return {}
    return {key: round(value * 100 / total, 10) for key, value in values.items() if value}


def _position_values(holdings: Dict[str, float], marks: Dict[str, float]) -> Dict[str, float]:
    return {
        asset: amount if asset == "CASH" else amount * marks[asset]
        for asset, amount in holdings.items() if amount
    }


def _requires_rebalance(target: Dict[str, float], executed: Dict[str, float]) -> bool:
    """La deriva por precios y los cambios de etiqueta no son órdenes."""
    return not executed or any(
        round(abs(target.get(asset, 0) - executed.get(asset, 0)), 10) > PAPER_REBALANCE_THRESHOLD_PP
        for asset in target.keys() | executed.keys()
    )


def update_paper_portfolio(
    decision,
    prices: Dict[str, float | None],
    path: Path | None = None,
    *,
    captured_at: str | None = None,
) -> Dict[str, Any]:
    """Valora cada captura operativa y registra solo cambios de reparto ejecutados."""
    if getattr(decision, "actionable", True) is False:
        return {}
    with _PAPER_IO_LOCK:
        return _mark_and_rebalance(decision, prices, path or PAPER_PORTFOLIO_JSON, captured_at or _now_utc_iso())


def _mark_and_rebalance(decision, prices: Dict[str, float | None], path: Path, captured_at: str) -> Dict[str, Any]:
    portfolio = _load_portfolio(path)
    trades_path = PAPER_TRADES_JSONL if path == PAPER_PORTFOLIO_JSON else path.with_name(PAPER_TRADES_JSONL.name)
    target = _percentages(decision.allocation)
    if not target:
        raise ValueError("Falta el reparto de la cartera virtual.")
    start = float(portfolio.get("starting_value", 100000))
    previous = float(portfolio.get("current_value", start))
    holdings = portfolio.get("holdings") or {}
    entries = portfolio.get("entry_prices") or {}
    marks = {key: price for key, price in entries.items() if _positive(price)}
    executed = portfolio.get("executed_allocation") or {}
    if holdings and "executed_allocation" not in portfolio:
        # Antes se reajustaba en cada captura. Reconstruir una sola vez el punto
        # de comparación con los precios de entonces, nunca con los de hoy.
        recent = deque(_records(trades_path), maxlen=1)
        last = recent[0] if recent else {}
        marks.update({key: price for key, price in (last.get("prices") or {}).items() if _positive(price)})
        executed = _percentages(last.get("allocation") or {})
        if not executed and all(key in marks or key == "CASH" for key in holdings):
            executed = _percentages(_position_values(holdings, marks))

    marks.update(portfolio.get("last_prices") or {})
    quotes = {asset: value for asset, value in prices.items() if _positive(value)}
    required = {key for key, amount in holdings.items() if amount and key != "CASH"} | (target.keys() - {"CASH"})
    marks.update(quotes)
    if any(key not in marks for key, amount in holdings.items() if amount and key != "CASH"):
        raise ValueError("No hay precio de referencia para valorar una posición.")
    value = sum(_position_values(holdings, marks).values()) if holdings else previous
    missing = sorted(required - quotes.keys())
    rebalance = _requires_rebalance(target, executed) and not missing
    if rebalance:
        holdings = {
            key: value * weight / 100 if key == "CASH" else value * weight / 100 / quotes[key]
            for key, weight in target.items()
        }
        executed = target
        entries = {key: quotes[key] for key in holdings if key != "CASH"}
    elif not holdings:
        holdings = {"CASH": value}

    weights = _percentages(_position_values(holdings, marks))
    spy = quotes.get("SPY")
    benchmark_entry = portfolio.get("benchmark_spy_entry_price")
    if not _positive(benchmark_entry) and spy:
        benchmark_entry = portfolio["benchmark_spy_entry_price"] = spy
        portfolio["benchmark_start_value"] = start
    benchmark = portfolio.get("benchmark_current_value", start)
    if _positive(benchmark_entry) and spy:
        benchmark = spy / benchmark_entry * float(portfolio.get("benchmark_start_value", start))

    valuation = {
        "kind": "valuation", "captured_at": captured_at,
        "portfolio_value": round(value, 2), "benchmark_value": round(benchmark, 2),
        "pnl_since_last_pct": round((value / previous - 1) * 100, 3) if previous else 0.0,
    }
    trade = None
    if rebalance:
        trade = {
            **valuation, "kind": "rebalance", "action": decision.action, "score": decision.score,
            "allocation": executed, "prices": {asset: quotes[asset] for asset in required},
            "action_changed": portfolio.get("last_action") != decision.action,
            "pnl_by_asset_pct": {
                key: (quotes[key] / price - 1) * 100 for key, price in (portfolio.get("entry_prices") or {}).items()
                if _positive(price) and key in quotes
            },
        }
    portfolio.update({
        "holdings": holdings, "entry_prices": entries, "executed_allocation": executed,
        "last_prices": {key: marks[key] for key in holdings if key != "CASH" and key in marks},
        "missing_quotes": missing,
        "last_action": decision.action, "last_score": decision.score, "last_update": captured_at,
        "current_value": valuation["portfolio_value"], "benchmark_current_value": valuation["benchmark_value"],
        "cash_pct": round(weights.get("CASH", 0), 1),
    })
    _save_portfolio(portfolio, path)
    _append_record(valuation, path.with_name(PAPER_VALUATIONS_JSONL.name))
    if trade:
        _append_record(trade, trades_path)
    return {"portfolio": portfolio, "trade": trade, "valuation": valuation}


def summarize_paper_trading(limit: int = 20) -> Dict[str, Any]:
    """El límite recorta las series visibles, no el recuento ni la caída histórica."""
    trades: deque = deque(maxlen=limit or None)
    valuations: deque = deque(maxlen=limit or None)
    total_trade_count = valuation_count = legacy_count = 0
    peak = max_drawdown = 0.0
    latest_prices = {}

    def add_valuation(record: Dict[str, Any]) -> None:
        nonlocal valuation_count, peak, max_drawdown
        value = record.get("portfolio_value")
        if _positive(value):
            peak = max(peak, value)
            max_drawdown = min(max_drawdown, (value / peak - 1) * 100)
            valuation_count += 1
            valuations.append(record)

    with _PAPER_IO_LOCK:
        portfolio = _load_portfolio(PAPER_PORTFOLIO_JSON)
        for record in _records(PAPER_TRADES_JSONL):
            if record.get("kind") == "rebalance":
                trades.append(record)
                total_trade_count += 1
            else:
                legacy_count += 1
                latest_prices = record.get("prices") or {}
                add_valuation({
                    "kind": "legacy", "captured_at": record.get("captured_at"),
                    "portfolio_value": record.get("portfolio_value"), "benchmark_value": record.get("benchmark_value"),
                })
        for record in _records(PAPER_PORTFOLIO_JSON.with_name(PAPER_VALUATIONS_JSONL.name)):
            add_valuation(record)

    data_warnings: List[str] = []
    try:
        start = float(portfolio.get("starting_value"))
        current = float(portfolio.get("current_value"))
    except (TypeError, ValueError):
        start = 0.0
        current = 0.0
        data_warnings.append("Faltan valores válidos de inicio o actuales de la cartera.")

    benchmark_valid = True
    benchmark_entry = portfolio.get("benchmark_spy_entry_price")
    benchmark_start_raw = portfolio.get("benchmark_start_value")
    benchmark_current_raw = portfolio.get("benchmark_current_value")
    try:
        benchmark_entry_value = float(benchmark_entry)
        benchmark_start = float(benchmark_start_raw)
        benchmark_current = float(benchmark_current_raw)
        if benchmark_entry_value <= 0 or benchmark_start <= 0 or benchmark_current <= 0:
            raise ValueError
    except (TypeError, ValueError):
        benchmark_valid = False
        benchmark_start = 0.0
        benchmark_current = 0.0
        data_warnings.append("Benchmark SPY incompleto: faltan precios o valores válidos.")

    if benchmark_valid:
        implied_ratio = benchmark_current / benchmark_start
        if not 0.2 <= implied_ratio <= 5.0:
            benchmark_valid = False
            data_warnings.append(
                f"Benchmark SPY inválido: ratio current/entry implícito inverosímil ({implied_ratio:.3f})."
            )

    total_return = ((current / start) - 1) * 100 if start else 0.0
    benchmark_return = ((benchmark_current / benchmark_start) - 1) * 100 if benchmark_valid else None
    alpha = total_return - benchmark_return if benchmark_return is not None else None
    if portfolio.get("missing_quotes"):
        data_warnings.append("Valoración sin cotización actual para: " + ", ".join(portfolio["missing_quotes"]))
    latest_prices = portfolio.get("last_prices") or latest_prices or portfolio.get("entry_prices") or {}
    holdings_value = {}
    for asset, amount in (portfolio.get("holdings") or {}).items():
        if asset == "CASH":
            holdings_value[asset] = float(amount)
        elif latest_prices.get(asset):
            holdings_value[asset] = float(amount) * float(latest_prices[asset])
    total_holdings = sum(holdings_value.values())
    weights = {asset: round(value / total_holdings * 100, 1) for asset, value in holdings_value.items()} if total_holdings else {}
    largest = max(weights.items(), key=lambda item: item[1]) if weights else None
    hhi = sum((weight / 100) ** 2 for weight in weights.values()) * 100 if weights else None
    equity_weight = sum(weight for asset, weight in weights.items() if asset in {"SPY", "QQQ", "IWM", "XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLB", "XLU"})
    bond_weight = sum(weight for asset, weight in weights.items() if asset in {"TLT", "IEF", "SHY"})
    scenarios = [
        {"label": "SPY −5%", "portfolio_pct": round(-0.05 * equity_weight, 2)},
        {"label": "Tipos +50 pb", "portfolio_pct": round(-0.02 * bond_weight - 0.01 * equity_weight, 2)},
        {"label": "Shock de volatilidad", "portfolio_pct": round(-0.01 * (100 - weights.get("CASH", 0)), 2)},
    ]

    return {
        "portfolio": portfolio,
        "trades": list(trades),
        "valuations": list(valuations),
        "valuation_count": valuation_count,
        "legacy_count": legacy_count,
        "total_return_pct": round(total_return, 2),
        "benchmark_return_pct": round(benchmark_return, 2) if benchmark_return is not None else None,
        "alpha_vs_spy_pct": round(alpha, 2) if alpha is not None else None,
        "benchmark_valid": benchmark_valid,
        "data_warnings": data_warnings,
        "trade_count": total_trade_count,
        "returned_trade_count": len(trades),
        "risk_summary": {
            "max_drawdown_pct": round(max_drawdown, 2),
            "largest_exposure": {"asset": largest[0], "weight_pct": largest[1]} if largest else None,
            "position_weights": weights,
            "concentration_hhi": round(hhi, 1) if hhi is not None else None,
            "scenarios": scenarios,
            "note": "Estimación descriptiva de simulación; no incluye comisiones, liquidez ni garantía de ejecución.",
        },
    }


def format_paper_report(limit: int = 10) -> str:
    summary = summarize_paper_trading(limit=limit)
    portfolio = summary["portfolio"]
    lines = [
        "PAPER TRADING NEXUS",
        f"Valor inicial: ${portfolio.get('starting_value', 0):,.2f}",
        f"Valor actual : ${portfolio.get('current_value', 0):,.2f}",
        f"Retorno total: {summary['total_return_pct']:+.2f}%",
        (
            f"Buy&Hold SPY: {summary['benchmark_return_pct']:+.2f}%"
            if summary["benchmark_valid"] else "Buy&Hold SPY: no válido"
        ),
        (
            f"Alpha vs SPY: {summary['alpha_vs_spy_pct']:+.2f}%"
            if summary["alpha_vs_spy_pct"] is not None else "Alpha vs SPY: no disponible"
        ),
        f"Última acción: {portfolio.get('last_action')} (score {portfolio.get('last_score')})",
        "",
        f"Valoraciones: {summary['valuation_count']} · rebalanceos: {summary['trade_count']} · heredadas: {summary['legacy_count']}",
        "POSICIÓN ACTUAL",
    ]
    for asset, amount in sorted(portfolio.get("holdings", {}).items()):
        if asset == "CASH":
            lines.append(f"  {asset:<8} ${amount:,.2f}")
        else:
            lines.append(f"  {asset:<8} {amount:.4f} uds @ {portfolio.get('entry_prices', {}).get(asset, '—')}")

    lines.extend(["", "ÚLTIMAS OPERACIONES"])
    if summary["trades"]:
        for trade in summary["trades"][-limit:]:
            lines.append(
                f"  {trade.get('captured_at')}  {trade.get('action')}  "
                f"valor=${trade.get('portfolio_value'):,.2f}  "
                f"Δ={trade.get('pnl_since_last_pct'):+.3f}%"
            )
    else:
        lines.append("  Sin operaciones registradas todavía.")

    return "\n".join(lines)
