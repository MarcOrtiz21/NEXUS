"""Perfil de ingesta en frío sin consultar proveedores ni abrir la caché de la app.

Ejecutar desde la raíz: PYTHONPATH=. .venv/bin/python scripts/benchmark_cold_ingestion.py
Conserva los subprocesos aislados y el cálculo de series y velas de toda la cesta.
"""
from __future__ import annotations

import json
import tempfile
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import data_ingestion as ingestion
from engine_status import BuildProgress

_SYNTHETIC_YAHOO = """
import numpy as np
import pandas as pd
import yfinance as yf
def quotes(tickers, **kwargs):
    dates = pd.bdate_range(end="2026-03-17", periods=504)
    close = pd.DataFrame({t: np.linspace(16, 18, len(dates)) for t in tickers}, index=dates)
    return pd.concat({"Open": close - .2, "Close": close, "High": close + .5,
                      "Low": close - .5, "Volume": close * 1000}, axis=1)
yf.download = quotes
"""


def run() -> dict:
    progress = BuildProgress()
    launch = ingestion._run_isolated

    def isolated(code: str, timeout: int) -> int:
        if "_yf_download_job" not in code:
            raise RuntimeError("El perfil no admite proveedores externos")
        return launch(_SYNTHETIC_YAHOO + code, timeout)

    def fred(series: str, limit: int = 12):
        return [{"date": f"2026-03-{17-i:02d}", "value": str(10 + i)} for i in range(min(limit, 15))]

    with tempfile.TemporaryDirectory(prefix="nexus-cold-") as tmp, ExitStack() as stack:
        for key in ("MARKET_CACHE_FILE", "FAST_MARKET_CACHE_FILE", "ROTATION_MARKET_CACHE_FILE", "SLOW_MACRO_CACHE_FILE"):
            stack.enter_context(patch.object(ingestion, key, Path(tmp) / (key + ".json")))
        stack.enter_context(patch.object(ingestion, "_run_isolated", side_effect=isolated))
        stack.enter_context(patch.object(ingestion, "FRED_API_KEY", "synthetic"))
        stack.enter_context(patch.object(ingestion, "_fetch_fred_series", side_effect=fred))
        stack.enter_context(patch("requests.sessions.Session.request", side_effect=AssertionError("Perfil sin red")))
        for key, value in {
            "_fetch_sp500_pe": {"PE_Forward": 20.0, "PE_Trailing": 21.0},
            "_fetch_siblis_forward_pe": {}, "fetch_gold_cot_history": [],
            "fetch_official_gold_demand": {}, "fetch_gld_holdings": {}, "fetch_gold_revision_diagnostics": {},
        }.items():
            stack.enter_context(patch.object(ingestion, key, return_value=value))
        with progress.measure():
            data = ingestion.fetch_market_data(refresh=True, manual=True,
                                               now=datetime(2026, 3, 17, 20, 30, tzinfo=timezone.utc))
        report = progress.snapshot()
        report["companies"] = len(data.get("RotationCompanies") or {})
        report["series"] = len(data.get("PriceSparklines") or {})
        caches = list(Path(tmp).glob("*.json"))
        report["cache_files"] = len(caches)
        report["cache_bytes"] = sum(p.stat().st_size for p in caches)
        report["market_bytes"] = sum(p.stat().st_size for p in (ingestion.MARKET_CACHE_FILE, ingestion.FAST_MARKET_CACHE_FILE))
        if report["companies"] != len(set(ingestion.ROTATION_COMPANY_TICKERS.values())) or not report["cache_files"]:
            raise RuntimeError("Perfil incompleto: no se recibieron las series sintéticas o no se guardó su caché")
        return report


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False))
