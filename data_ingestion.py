"""
Módulo de Ingesta de Datos (data_ingestion.py)

Encargado de las conexiones API para la extracción de datos brutos del mercado.
Extrae VIX, Bonos, Correlación Sectorial, PER del S&P 500,
y opcionalmente M2 (Liquidez) e IPC (Inflación) vía FRED API.
"""

import yfinance as yf
import pandas as pd
import numpy as np
import requests
import logging
import json
import math
import os
import signal
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Any
from itertools import combinations

from engine_status import SourceAttempt, enter_phase, logger as engine_logger
from storage_io import save_json
from config import (
    FRED_API_KEY,
    MARKET_CACHE_FILE,
    MARKET_CACHE_MAX_AGE_SECONDS,
    FAST_MARKET_CACHE_FILE,
    SLOW_MACRO_CACHE_FILE,
    ROTATION_MARKET_CACHE_FILE,
    FAST_MARKET_CACHE_TTL_SECONDS,
    SLOW_MACRO_CACHE_TTL_SECONDS,
    ROTATION_MARKET_CACHE_TTL_SECONDS,
    GLOBAL_MARKET_TICKERS,
    PE_PERCENTILE_HIGH,
    PE_PERCENTILE_LOW,
    YFINANCE_TIMEOUT_SECONDS,
    SANITY_FX_PRODUCT_TOL,
    SANITY_SPY_IVV_PCT,
    SANITY_VIX_MAX,
    SANITY_VIX_MIN,
)
from cftc_positioning import (
    CFTC_SOURCE,
    fetch_gold_cot_history,
    positioning_data_fields,
    summarize_gold_positioning,
)
from gold_demand import fetch_official_gold_demand
from gld_holdings import GLD_SOURCE, fetch_gld_holdings, holdings_data_fields, summarize_gld_holdings
from gold_revisions import fetch_gold_revision_diagnostics
from market_calendar import (
    DEFAULT_US_EQUITY_CALENDAR,
    US_EQUITY_CORE_KEYS,
    USEquityCalendar,
    evaluate_ttl_series_freshness,
    evaluate_us_equity_freshness,
    parse_observation_date,
    parse_utc_timestamp,
    to_eastern,
    to_utc,
)
from rotation_catalog import QUOTE_LISTINGS, ROTATION_COMPANY_TICKERS, WITHDRAWN_PROXIES, provider_symbol, quote_listing

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler(sys.stderr)],
    force=True,
)

# ETFs sectoriales para correlación media (10 pares posibles).
SECTOR_ETFS = ["XLK", "XLF", "XLV", "XLE", "XLP"]

# Activos usados por la capa de decisión final.
DECISION_ASSETS = ["SPY", "QQQ", "TLT", "GLD", "UUP"]

# Proxies usados para detectar rotación sectorial/temática.
ROTATION_ASSETS = [
    "XLK", "SMH", "SOXX", "IGV", "AIQ", "SRVR", "GRID", "VRT",
    "SKYY", "CIBR", "XLV", "XBI", "PJP", "KIE", "KBE", "XLI", "ITA",
    "XLY", "XLU", "XLB", "XLE",
    "EWJ", "FXI", "AAXJ", "EWY", "EWP",
]

# Par principal de divisas para bloque FX.
FOREX_TICKERS = {"EURUSD": "EURUSD=X"}

# Margen adicional sobre el intervalo configurado para cubrir red y procesado (#5).
FAST_MARKET_TTL_GRACE_SECONDS = 90

# Series regidas por el calendario de bolsa estadounidense (NYSE/NASDAQ).
# Quedan excluidas divisas (Forex/UUP), oro (GLD/GC=F), tipos (^TNX), globales y macro.
US_EQUITY_SESSION_ASSETS = frozenset({"SPY", "QQQ", "TLT"})
US_EQUITY_MARKET_TICKERS = frozenset(
    {"^VIX", "IVV"} | set(SECTOR_ETFS) | US_EQUITY_SESSION_ASSETS | set(ROTATION_ASSETS)
)

FAST_CACHE_KEYS = (
    "VIX", "VIX_MA5", "VIX_MA10", "VIX_MA20", "US10Y", "Correlation_Proxy",
    "Assets", "RotationAssets", "Forex", "GlobalMarkets", "PriceSparklines",
    "CrossPrices", "Market_AsOf", "Market_CapturedAt", "Series_AsOf",
    "Series_CapturedAt", "Series_ObservedAt",
)
SPARKLINE_POINTS = 252
ROTATION_SPARKLINE_POINTS = 42

ROTATION_CACHE_KEYS = (
    "RotationCompanies",
    "RotationCompanies_CapturedAt",
    "RotationCompanies_AsOf",
    "failed_tickers",
)
ROTATION_FAILURE_THRESHOLD = 3
ROTATION_FAILURE_COOLDOWN_SECONDS = 24 * 60 * 60
_ROTATION_INTERNAL_KEYS = frozenset(ROTATION_CACHE_KEYS) - {"RotationCompanies"}

# Cambia cuando se modifica el contrato de los bloques cacheados. Así no se
# reutiliza un cache antiguo que, por ejemplo, no contiene nuevos proxies.
CACHE_SCHEMA_VERSION = 15
MIN_USABLE_CACHE_SCHEMA = 6
CACHE_METRIC_GROUPS = {"Assets", "RotationAssets", "RotationCompanies", "Forex", "GlobalMarkets"}

SLOW_VALUE_KEYS = (
    "US2Y", "Yield_Curve_Spread", "M2_Latest", "M2_Previous", "M2_Change_Pct",
    "CPI_Latest", "CPI_MoM_Pct", "CPI_3M_Annualized_Pct", "CPI_YoY_Pct",
    "Core_CPI_Latest", "Core_CPI_MoM_Pct", "Core_CPI_3M_Annualized_Pct", "Core_CPI_YoY_Pct",
    "PCE_Latest", "PCE_MoM_Pct", "PCE_3M_Annualized_Pct", "PCE_YoY_Pct",
    "Core_PCE_Latest", "Core_PCE_MoM_Pct", "Core_PCE_3M_Annualized_Pct", "Core_PCE_YoY_Pct",
    "Energy_CPI_Latest", "Energy_CPI_MoM_Pct", "Energy_CPI_YoY_Pct",
    "Real_Yield_10Y_Pct", "Real_Yield_10Y_1M_Change_Pp",
    "Breakeven_10Y_Pct", "Breakeven_10Y_1M_Change_Pp",
    "WTI_Price", "WTI_1M_Change_Pct",
    "Unemployment_Rate_Pct", "Unemployment_1M_Change_Pp",
    "Payrolls_Level_Thousands", "Payrolls_1M_Change_Thousands",
    "Industrial_Production_MoM_Pct",
    "GoldCFTC", "GoldOfficialDemand", "GoldRevisions",
    "CFTC_MM_Net_Contracts", "CFTC_MM_Net_Pct_OI",
    "CFTC_MM_Weekly_Change_Contracts", "CFTC_MM_4W_Change_Contracts",
    "CFTC_MM_4W_Change_Pct_OI", "CFTC_MM_Percentile_3Y", "CFTC_MM_ZScore_3Y",
    "CFTC_Price_Positioning_Divergence",
    "CFTC_Concentration_4_Long_Pct", "CFTC_Concentration_4_Short_Pct",
    "CFTC_Concentration_8_Long_Pct", "CFTC_Concentration_8_Short_Pct",
    "GoldETFHoldings", "GLD_Holdings_Tonnes", "GLD_Holdings_1D_Change_Tonnes",
    "GLD_Holdings_5D_Change_Tonnes", "GLD_Holdings_21D_Change_Tonnes",
    "GLD_Holdings_5D_Change_Pct", "GLD_Holdings_21D_Change_Pct", "GLD_Holdings_63D_Change_Pct",
    "GLD_Holdings_21D_Change_Percentile_3Y",
    "China_M2_YoY_Pct",
    "PE_Trailing", "PE_Forward", "PE_Forward_Date", "PE_Forward_Source", "PE_Forward_Percentile",
)
SLOW_ASOF_KEYS = (
    "M2_AsOf", "CPI_AsOf", "Core_CPI_AsOf", "PCE_AsOf", "Core_PCE_AsOf",
    "Energy_CPI_AsOf", "Real_Yield_10Y_AsOf", "Breakeven_10Y_AsOf", "WTI_AsOf",
    "Unemployment_AsOf", "Payrolls_AsOf", "Industrial_Production_AsOf",
    "China_M2_AsOf", "US2Y_AsOf", "Yield_Curve_AsOf", "CFTC_AsOf", "CFTC_ReleaseAt",
    "GLD_Holdings_AsOf", "GLD_Holdings_ReleaseAt",
)
SLOW_CACHE_KEYS = SLOW_VALUE_KEYS + SLOW_ASOF_KEYS

# Tope máximo de antigüedad por observación según cadencia de publicación (#4).
CADENCE_MAX_OBSERVATION_AGE_DAYS: Dict[str, int] = {
    "daily": 7,
    "weekly": 21,
    "monthly": 75,
    "quarterly": 150,
}
PE_FORWARD_MAX_AGE_DAYS = 45
PE_FORWARD_FIELDS = ("PE_Forward", "PE_Forward_Date", "PE_Forward_Source", "PE_Forward_Percentile")
YAHOO_FORWARD_PE_SOURCE = "yfinance:SPY/IVV/VOO"
YIELD_CURVE_MAX_DATE_GAP_DAYS = 3

# Grupos de series macro sujetas a caducidad por observación:
# (clave *_AsOf, fuente canónica, tope en días, claves de valor, nota adicional opcional).
# Nota: FRED WM2NS publica fechas semanales en el comunicado mensual H.6 (~3-4 semanas de desfase).
_MACRO_OBSERVATION_GROUPS: tuple[tuple[str, str, int, tuple[str, ...], str], ...] = (
    ("US2Y_AsOf", "FRED:DGS2", CADENCE_MAX_OBSERVATION_AGE_DAYS["daily"], ("US2Y",), ""),
    ("Yield_Curve_AsOf", "FRED:DGS10-DGS2", CADENCE_MAX_OBSERVATION_AGE_DAYS["daily"], ("Yield_Curve_Spread",), ""),
    ("Real_Yield_10Y_AsOf", "FRED:DFII10", CADENCE_MAX_OBSERVATION_AGE_DAYS["daily"], ("Real_Yield_10Y_Pct", "Real_Yield_10Y_1M_Change_Pp"), ""),
    ("Breakeven_10Y_AsOf", "FRED:T10YIE", CADENCE_MAX_OBSERVATION_AGE_DAYS["daily"], ("Breakeven_10Y_Pct", "Breakeven_10Y_1M_Change_Pp"), ""),
    ("WTI_AsOf", "FRED:DCOILWTICO", CADENCE_MAX_OBSERVATION_AGE_DAYS["daily"], ("WTI_Price", "WTI_1M_Change_Pct"), ""),
    (
        "GLD_Holdings_AsOf",
        GLD_SOURCE,
        CADENCE_MAX_OBSERVATION_AGE_DAYS["daily"],
        (
            "GLD_Holdings_Tonnes", "GLD_Holdings_1D_Change_Tonnes", "GLD_Holdings_5D_Change_Tonnes",
            "GLD_Holdings_21D_Change_Tonnes", "GLD_Holdings_5D_Change_Pct", "GLD_Holdings_21D_Change_Pct",
            "GLD_Holdings_63D_Change_Pct", "GLD_Holdings_21D_Change_Percentile_3Y",
        ),
        "",
    ),
    (
        "CFTC_AsOf",
        CFTC_SOURCE,
        CADENCE_MAX_OBSERVATION_AGE_DAYS["weekly"],
        (
            "CFTC_MM_Net_Contracts", "CFTC_MM_Net_Pct_OI",
            "CFTC_MM_Weekly_Change_Contracts", "CFTC_MM_4W_Change_Contracts",
            "CFTC_MM_4W_Change_Pct_OI", "CFTC_MM_Percentile_3Y", "CFTC_MM_ZScore_3Y",
            "CFTC_Price_Positioning_Divergence", "CFTC_Concentration_4_Long_Pct",
            "CFTC_Concentration_4_Short_Pct", "CFTC_Concentration_8_Long_Pct",
            "CFTC_Concentration_8_Short_Pct",
        ),
        "",
    ),
    ("M2_AsOf", "FRED:WM2NS", CADENCE_MAX_OBSERVATION_AGE_DAYS["monthly"], ("M2_Latest", "M2_Previous", "M2_Change_Pct"), ""),
    ("CPI_AsOf", "FRED:CPIAUCSL", CADENCE_MAX_OBSERVATION_AGE_DAYS["monthly"], ("CPI_Latest", "CPI_MoM_Pct", "CPI_3M_Annualized_Pct", "CPI_YoY_Pct"), ""),
    ("Core_CPI_AsOf", "FRED:CPILFESL", CADENCE_MAX_OBSERVATION_AGE_DAYS["monthly"], ("Core_CPI_Latest", "Core_CPI_MoM_Pct", "Core_CPI_3M_Annualized_Pct", "Core_CPI_YoY_Pct"), ""),
    ("PCE_AsOf", "FRED:PCEPI", CADENCE_MAX_OBSERVATION_AGE_DAYS["monthly"], ("PCE_Latest", "PCE_MoM_Pct", "PCE_3M_Annualized_Pct", "PCE_YoY_Pct"), ""),
    ("Core_PCE_AsOf", "FRED:PCEPILFE", CADENCE_MAX_OBSERVATION_AGE_DAYS["monthly"], ("Core_PCE_Latest", "Core_PCE_MoM_Pct", "Core_PCE_3M_Annualized_Pct", "Core_PCE_YoY_Pct"), ""),
    ("Energy_CPI_AsOf", "FRED:CPIENGSL", CADENCE_MAX_OBSERVATION_AGE_DAYS["monthly"], ("Energy_CPI_Latest", "Energy_CPI_MoM_Pct", "Energy_CPI_YoY_Pct"), ""),
    ("Unemployment_AsOf", "FRED:UNRATE", CADENCE_MAX_OBSERVATION_AGE_DAYS["monthly"], ("Unemployment_Rate_Pct", "Unemployment_1M_Change_Pp"), ""),
    ("Payrolls_AsOf", "FRED:PAYEMS", CADENCE_MAX_OBSERVATION_AGE_DAYS["monthly"], ("Payrolls_Level_Thousands", "Payrolls_1M_Change_Thousands"), ""),
    ("Industrial_Production_AsOf", "FRED:INDPRO", CADENCE_MAX_OBSERVATION_AGE_DAYS["monthly"], ("Industrial_Production_MoM_Pct",), ""),
    ("China_M2_AsOf", "FRED:MYAGM2CNM189N", CADENCE_MAX_OBSERVATION_AGE_DAYS["monthly"], ("China_M2_YoY_Pct",), "sin fuente vigente"),
)
MAX_OBSERVATION_AGE_DAYS: Dict[str, int] = {
    value_key: max_age_days
    for _as_of_key, _source, max_age_days, value_keys, _note in _MACRO_OBSERVATION_GROUPS
    for value_key in value_keys
}
_ASOF_MAX_AGE_DAYS: Dict[str, int] = {
    as_of_key: max_age_days
    for as_of_key, _source, max_age_days, _value_keys, _note in _MACRO_OBSERVATION_GROUPS
}
_ASOF_FOR_KEY = {
    "CPI_YoY_Pct": "CPI_AsOf",
    "CPI_MoM_Pct": "CPI_AsOf",
    "CPI_3M_Annualized_Pct": "CPI_AsOf",
    "CPI_Latest": "CPI_AsOf",
    "Core_CPI_YoY_Pct": "Core_CPI_AsOf",
    "Core_CPI_MoM_Pct": "Core_CPI_AsOf",
    "Core_CPI_3M_Annualized_Pct": "Core_CPI_AsOf",
    "Core_CPI_Latest": "Core_CPI_AsOf",
    "PCE_YoY_Pct": "PCE_AsOf",
    "PCE_MoM_Pct": "PCE_AsOf",
    "PCE_3M_Annualized_Pct": "PCE_AsOf",
    "PCE_Latest": "PCE_AsOf",
    "Core_PCE_YoY_Pct": "Core_PCE_AsOf",
    "Core_PCE_MoM_Pct": "Core_PCE_AsOf",
    "Core_PCE_3M_Annualized_Pct": "Core_PCE_AsOf",
    "Core_PCE_Latest": "Core_PCE_AsOf",
    "Energy_CPI_YoY_Pct": "Energy_CPI_AsOf",
    "Energy_CPI_MoM_Pct": "Energy_CPI_AsOf",
    "Energy_CPI_Latest": "Energy_CPI_AsOf",
    "Real_Yield_10Y_Pct": "Real_Yield_10Y_AsOf",
    "Real_Yield_10Y_1M_Change_Pp": "Real_Yield_10Y_AsOf",
    "Breakeven_10Y_Pct": "Breakeven_10Y_AsOf",
    "Breakeven_10Y_1M_Change_Pp": "Breakeven_10Y_AsOf",
    "WTI_Price": "WTI_AsOf",
    "WTI_1M_Change_Pct": "WTI_AsOf",
    "Unemployment_Rate_Pct": "Unemployment_AsOf",
    "Unemployment_1M_Change_Pp": "Unemployment_AsOf",
    "Payrolls_Level_Thousands": "Payrolls_AsOf",
    "Payrolls_1M_Change_Thousands": "Payrolls_AsOf",
    "Industrial_Production_MoM_Pct": "Industrial_Production_AsOf",
    "M2_Change_Pct": "M2_AsOf",
    "M2_Latest": "M2_AsOf",
    "M2_Previous": "M2_AsOf",
    "China_M2_YoY_Pct": "China_M2_AsOf",
    "US2Y": "US2Y_AsOf",
    "Yield_Curve_Spread": "Yield_Curve_AsOf",
    "PE_Forward": "PE_Forward_Date",
    "PE_Forward_Percentile": "PE_Forward_Date",
    "CFTC_MM_Net_Contracts": "CFTC_AsOf",
    "CFTC_MM_Net_Pct_OI": "CFTC_AsOf",
    "CFTC_MM_Weekly_Change_Contracts": "CFTC_AsOf",
    "CFTC_MM_4W_Change_Contracts": "CFTC_AsOf",
    "CFTC_MM_4W_Change_Pct_OI": "CFTC_AsOf",
    "CFTC_MM_Percentile_3Y": "CFTC_AsOf",
    "CFTC_MM_ZScore_3Y": "CFTC_AsOf",
    "CFTC_Price_Positioning_Divergence": "CFTC_AsOf",
    "CFTC_Concentration_4_Long_Pct": "CFTC_AsOf",
    "CFTC_Concentration_4_Short_Pct": "CFTC_AsOf",
    "CFTC_Concentration_8_Long_Pct": "CFTC_AsOf",
    "CFTC_Concentration_8_Short_Pct": "CFTC_AsOf",
    "GLD_Holdings_Tonnes": "GLD_Holdings_AsOf",
    "GLD_Holdings_1D_Change_Tonnes": "GLD_Holdings_AsOf",
    "GLD_Holdings_5D_Change_Tonnes": "GLD_Holdings_AsOf",
    "GLD_Holdings_21D_Change_Tonnes": "GLD_Holdings_AsOf",
    "GLD_Holdings_5D_Change_Pct": "GLD_Holdings_AsOf",
    "GLD_Holdings_21D_Change_Pct": "GLD_Holdings_AsOf",
    "GLD_Holdings_63D_Change_Pct": "GLD_Holdings_AsOf",
    "GLD_Holdings_21D_Change_Percentile_3Y": "GLD_Holdings_AsOf",
}


# ─────────────────────────────────────────────────────────────
# Funciones auxiliares
# ─────────────────────────────────────────────────────────────

def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _quality(
    source: str,
    status: str = "OK",
    captured_at: str | None = None,
    detail: str = "",
    *,
    as_of: str | None = None,
) -> Dict[str, str]:
    payload = {
        "source": source,
        "status": status,
        "captured_at": captured_at or _now_utc_iso(),
        "detail": detail,
    }
    if as_of:
        payload["as_of"] = as_of
    return payload


def _mark_quality(
    data: Dict[str, Any],
    key: str,
    source: str,
    status: str = "OK",
    detail: str = "",
    captured_at: str | None = None,
    as_of: str | None = None,
) -> None:
    data.setdefault("DataQuality", {})[key] = _quality(
        source, status, captured_at=captured_at, detail=detail, as_of=as_of
    )


def _find_obs_near_date(observations: list, target_date: str) -> float | None:
    """Busca la última observación disponible hasta target_date, sin mirar al futuro."""
    if not observations:
        return None
    best = None
    target = datetime.strptime(target_date, "%Y-%m-%d")
    best_date = None
    for obs in observations:
        try:
            obs_date = datetime.strptime(obs["date"], "%Y-%m-%d")
            if obs_date <= target and (best_date is None or obs_date > best_date):
                best_date = obs_date
                best = obs["value"]
        except (TypeError, ValueError, KeyError):
            continue
    return best


def _parse_captured_at(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _payload_age_seconds(
    payload: Dict[str, Any],
    mtime_age: float,
    *,
    now: datetime | None = None,
) -> float:
    """Edad del bloque: captured_at persistido, no el mtime de un rewrite ajeno."""
    captured = _parse_captured_at(payload.get("captured_at"))
    if captured is None:
        return float(mtime_age)
    ref = to_utc(now)
    return max(0.0, ref.timestamp() - captured.timestamp())


def effective_fast_market_ttl_seconds(
    refresh_interval_seconds: int | float | None = None,
) -> int:
    """TTL efectivo de la capa de mercado según el intervalo configurado (#5)."""
    if refresh_interval_seconds is None:
        try:
            from user_settings import get_setting
            refresh_interval_seconds = get_setting("refresh_interval_seconds")
        except Exception:
            refresh_interval_seconds = None
    try:
        interval = int(refresh_interval_seconds) if refresh_interval_seconds is not None else 0
    except (TypeError, ValueError):
        interval = 0
    return max(FAST_MARKET_CACHE_TTL_SECONDS, interval + FAST_MARKET_TTL_GRACE_SECONDS)


def _is_us_equity_quality_key(key: str) -> bool:
    """Indica si una clave de DataQuality pertenece a bolsa estadounidense."""
    if key in {"VIX", "VIX_MA5", "VIX_MA10", "VIX_MA20", "Correlation_Proxy"}:
        return True
    if key.startswith("Assets."):
        return key.split(".", 1)[1] in US_EQUITY_SESSION_ASSETS
    if key.startswith("RotationAssets."):
        return True
    return False


def _sparkline_key_for_quality_key(key: str) -> str | None:
    if key in {"VIX", "VIX_MA5", "VIX_MA10", "VIX_MA20"}:
        return "VIX"
    if key.startswith("Assets."):
        return key.split(".", 1)[1]
    if key.startswith("RotationAssets."):
        return key.split(".", 1)[1]
    if key.startswith("Forex."):
        return key.split(".", 1)[1]
    if key.startswith("GlobalMarkets."):
        region = key.split(".", 1)[1]
        return GLOBAL_MARKET_TICKERS.get(region)
    return None


def _sparkline_last_date(payload: Dict[str, Any] | None, alias: str | None) -> str | None:
    if not payload or not alias:
        return None
    sparks = payload.get("PriceSparklines")
    if not isinstance(sparks, dict):
        return None
    points = sparks.get(alias)
    if not isinstance(points, list) or not points:
        return None
    last = points[-1]
    if not isinstance(last, dict):
        return None
    parsed = parse_observation_date(last.get("date"))
    return parsed.isoformat() if parsed else None


def _series_as_of_from_payload(payload: Dict[str, Any] | None, key: str) -> str | None:
    """Obtiene la fecha de observación (YYYY-MM-DD) de una serie si es verificable."""
    if not isinstance(payload, dict):
        return None
    series_as_of = payload.get("Series_AsOf")
    if isinstance(series_as_of, dict) and key in series_as_of:
        parsed = parse_observation_date(series_as_of.get(key))
        return parsed.isoformat() if parsed else None

    if key in {"VIX_MA5", "VIX_MA10", "VIX_MA20"} and isinstance(series_as_of, dict) and "VIX" in series_as_of:
        parsed = parse_observation_date(series_as_of.get("VIX"))
        return parsed.isoformat() if parsed else None

    return _sparkline_last_date(payload, _sparkline_key_for_quality_key(key))


def _series_observed_at_from_payload(payload: Dict[str, Any], key: str) -> str | None:
    observations = payload.get("Series_ObservedAt")
    if not isinstance(observations, dict):
        return None
    candidate = observations.get(key)
    if key not in observations and key in {"VIX_MA5", "VIX_MA10", "VIX_MA20"}:
        candidate = observations.get("VIX")
    return candidate if isinstance(candidate, str) else None


def _series_captured_at_from_payload(
    payload: Dict[str, Any] | None,
    key: str,
    *,
    is_us_equity: bool,
) -> str | None:
    if not isinstance(payload, dict):
        return None
    series_captured = payload.get("Series_CapturedAt")
    if isinstance(series_captured, dict):
        stamp = series_captured.get(key)
        if isinstance(stamp, str) and stamp:
            return stamp
        if key in {"VIX_MA5", "VIX_MA10", "VIX_MA20"}:
            vix_stamp = series_captured.get("VIX")
            if isinstance(vix_stamp, str) and vix_stamp:
                return vix_stamp
    if is_us_equity:
        market_stamp = payload.get("Market_CapturedAt")
        if isinstance(market_stamp, str) and market_stamp:
            return market_stamp
    stamp = payload.get("captured_at")
    return stamp if isinstance(stamp, str) and stamp else None


def _age_seconds_for_payload(
    payload: Dict[str, Any] | None,
    now: datetime,
    *,
    captured_at: str | None = None,
    fallback_age_seconds: float | None = None,
) -> float | None:
    now_utc = to_utc(now)
    parsed = parse_utc_timestamp(captured_at)
    if parsed is not None:
        return max(0.0, (now_utc - parsed).total_seconds())
    if isinstance(payload, dict):
        parsed = parse_utc_timestamp(payload.get("captured_at"))
        if parsed is not None:
            return max(0.0, (now_utc - parsed).total_seconds())
        raw_age = payload.get("_cache_age_seconds")
        if isinstance(raw_age, (int, float)):
            return max(0.0, float(raw_age))
    if isinstance(fallback_age_seconds, (int, float)):
        return max(0.0, float(fallback_age_seconds))
    return None


def _evaluate_market_cache_state(
    payload: Dict[str, Any] | None,
    *,
    ttl_seconds: int,
    now: datetime | None = None,
    calendar: USEquityCalendar | None = None,
    allow_legacy_cache_age: bool = True,
) -> Dict[str, Any]:
    """VIX, SPY y QQQ deben validar su propia observación y captura."""
    now_utc = to_utc(now)
    payload = payload or {}
    assets = payload.get("Assets") or {}
    states = {}
    for key in US_EQUITY_CORE_KEYS:
        value = payload.get(key) if key == "VIX" else (assets.get(key.split(".", 1)[1]) or {}).get("price")
        captured = _series_captured_at_from_payload(payload, key, is_us_equity=True)
        age_payload = payload if allow_legacy_cache_age else None
        states[key] = evaluate_us_equity_freshness(
            as_of=_series_as_of_from_payload(payload, key),
            observed_at=_series_observed_at_from_payload(payload, key),
            captured_at=captured,
            age_seconds=_age_seconds_for_payload(age_payload, now_utc, captured_at=captured),
            ttl_seconds=ttl_seconds,
            now=now_utc,
            calendar=calendar,
            present=value is not None,
        )
    severity = {"OK": 0, "UNKNOWN": 1, "STALE": 2, "MISSING": 3}
    weakest = max(states.values(), key=lambda state: severity[state["status"]])
    dates = [state["as_of"] for state in states.values()]
    ages = [state["age_seconds"] for state in states.values()]
    return {
        **weakest,
        "as_of": min(dates) if all(day is not None for day in dates) else None,
        "age_seconds": max(ages) if all(age is not None for age in ages) else None,
        "session_complete": all(state["session_complete"] for state in states.values()),
    }


def _current_rotation_cache(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Filtra al leer, incluso en la caché general y en los minigráficos.

    Una cotización previa al cambio de mercado no se puede presentar en la
    moneda nueva. Las cachés antiguas siguen sirviendo para los demás valores.
    """
    if not any(key in payload for key in ("RotationAssets", "RotationCompanies", "PriceSparklines", "failed_tickers")):
        return payload
    active = set(ROTATION_COMPANY_TICKERS.values())
    companies = payload.get("RotationCompanies")
    companies = companies if isinstance(companies, dict) else {}
    instruments = payload.get("_rotation_instruments")
    instruments = instruments if isinstance(instruments, dict) else {}
    current = {
        ticker for ticker in active
        if ticker not in QUOTE_LISTINGS
        or (isinstance(companies.get(ticker, {}), dict)
            and (companies.get(ticker, {}).get("instrument") or instruments.get(ticker)) == provider_symbol(ticker))
    }
    clean = dict(payload)
    if isinstance(payload.get("RotationAssets"), dict):
        clean["RotationAssets"] = {
            k: v for k, v in payload["RotationAssets"].items() if k not in WITHDRAWN_PROXIES
        }
    withdrawn_keys = {f"RotationAssets.{ticker}" for ticker in WITHDRAWN_PROXIES}
    for key in ("Series_AsOf", "Series_CapturedAt", "Series_ObservedAt"):
        if isinstance(payload.get(key), dict):
            clean[key] = {k: v for k, v in payload[key].items() if k not in withdrawn_keys}
    for key in ("RotationCompanies", "RotationCompanies_AsOf", "RotationCompanies_CapturedAt", "failed_tickers", "_rotation_instruments"):
        if isinstance(payload.get(key), dict):
            clean[key] = {ticker: entry for ticker, entry in payload[key].items() if ticker in current}
    if isinstance(payload.get("DataQuality"), dict):
        clean["DataQuality"] = {
            key: value for key, value in payload["DataQuality"].items()
            if key not in withdrawn_keys
            and (not key.startswith("RotationCompanies.") or key.split(".", 1)[1] in current)
        }
    if isinstance(payload.get("PriceSparklines"), dict):
        other = _sparkline_universe()
        allowed = current | other | {_sparkline_alias(ticker) for ticker in other}
        clean["PriceSparklines"] = {
            ticker: points for ticker, points in payload["PriceSparklines"].items() if ticker in allowed
        }
    return clean


def _tag_rotation_listings(data: Dict[str, Any]) -> None:
    """Etiqueta también al servir desde caché; nunca convierte importes entre monedas."""
    for ticker, metrics in (data.get("RotationCompanies") or {}).items():
        listing = quote_listing(ticker)
        if listing and isinstance(metrics, dict):
            metrics.update(listing.metadata())
            quality = _quality_record(data, f"RotationCompanies.{ticker}")
            if quality.get("source") == f"yfinance:{ticker}":
                quality["source"] = f"yfinance:{listing.instrument}"


def _load_market_cache() -> Dict[str, Any] | None:
    if not MARKET_CACHE_FILE.exists():
        return None
    try:
        age = datetime.now(timezone.utc).timestamp() - MARKET_CACHE_FILE.stat().st_mtime
        payload = json.loads(MARKET_CACHE_FILE.read_text(encoding="utf-8"))
        payload["_cache_age_seconds"] = _payload_age_seconds(payload, age)
        return _current_rotation_cache(payload)
    except Exception as e:
        logging.warning(f"No se pudo leer cache de mercado: {e}")
        return None


def _save_market_cache(data: Dict[str, Any]) -> None:
    try:
        save_json(MARKET_CACHE_FILE, data)
    except Exception as e:
        logging.warning(f"No se pudo guardar cache de mercado: {e}")


def _apply_cached_forward_pe(data: Dict[str, Any], cache: Dict[str, Any], *, stale: bool) -> None:
    """Recupera una lectura completa, nunca campos de otra observación."""
    current = _quality_record(data, "PE_Forward")
    if data.get("PE_Forward") is not None or str(current.get("status", "")).upper() in {"INVALID", "DISCONTINUED"}:
        return
    if cache.get("PE_Forward") is None:
        return
    record = _quality_record(cache, "PE_Forward")
    source = str(cache.get("PE_Forward_Source") or record.get("source") or "cache")
    for key in PE_FORWARD_FIELDS:
        data[key] = cache.get(key)
    if data["PE_Forward_Source"] is None and source != "cache":
        data["PE_Forward_Source"] = source

    for key in ("PE_Forward", "PE_Forward_Percentile"):
        if data.get(key) is None:
            continue
        item = _quality_record(cache, key)
        status = str(item.get("status") or ("STALE" if stale else "OK")).upper()
        _mark_quality(
            data, key, str(item.get("source") or source), status, "desde caché local",
            captured_at=item.get("captured_at") or cache.get("captured_at"),
            as_of=item.get("as_of") or data["PE_Forward_Date"],
        )


def _quality_record(data: Dict[str, Any], key: str) -> Dict[str, Any]:
    quality = data.get("DataQuality")
    item = quality.get(key) if isinstance(quality, dict) else None
    return item if isinstance(item, dict) else {}


def _apply_cache_fallback(data: Dict[str, Any], cache: Dict[str, Any] | None) -> Dict[str, Any]:
    if not cache:
        return data

    cache = _current_rotation_cache(cache)
    cache_age = cache.get("_cache_age_seconds")
    stale = cache_age is None or cache_age > MARKET_CACHE_MAX_AGE_SECONDS
    _apply_cached_forward_pe(data, cache, stale=stale)
    quality = data.get("DataQuality") if isinstance(data.get("DataQuality"), dict) else {}
    for key, value in cache.items():
        if (
            key.startswith("_")
            or key in {"DataQuality", "schema_version"}
            or key in PE_FORWARD_FIELDS
            or key in _ROTATION_INTERNAL_KEYS
        ):
            continue
        existing_q = quality.get(key) if isinstance(quality.get(key), dict) else {}
        existing_status = str(existing_q.get("status") or "").upper()
        # No resucitar valores ya rechazados por caducidad, fecha inválida o curva desalineada.
        if existing_status in {"DISCONTINUED", "INVALID"}:
            continue
        if key in {"Yield_Curve_Spread", "Yield_Curve_AsOf"}:
            curve_q = quality.get("Yield_Curve_Spread") if isinstance(quality.get("Yield_Curve_Spread"), dict) else {}
            if curve_q.get("source") == "FRED:DGS10-DGS2":
                continue
        detail = "fallback desde cache local"
        if key == "PriceSparklines" and isinstance(value, dict) and isinstance(data.get(key), dict) and data[key]:
            # La caché general aún puede contener una serie núcleo que la
            # rápida no tenga. Una serie local de rotación no debe bloquearla.
            data[key] = {**value, **data[key]}
            continue
        if key in CACHE_METRIC_GROUPS:
            group_status = "STALE" if stale else "UNKNOWN"
            fallback_stamp = cache.get("captured_at") if isinstance(cache.get("captured_at"), str) else None
            _merge_metric_group_from_cache(data, key, value, group_status, detail, captured_at=fallback_stamp)
            continue
        should_fallback = data.get(key) in (None, {})
        if should_fallback and value not in (None, {}):
            data[key] = value
            as_of = _series_as_of_from_payload(cache, key)
            if stale:
                status = "STALE"
            elif as_of is None:
                status = "UNKNOWN"
            else:
                status = "OK"
            _mark_quality(data, key, "cache", status, detail, as_of=as_of)

    return data


def _load_tier_cache(path, *, now: datetime | None = None) -> Dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        ref = to_utc(now)
        age = max(0.0, ref.timestamp() - path.stat().st_mtime)
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload["_cache_age_seconds"] = _payload_age_seconds(payload, age, now=ref)
        return _current_rotation_cache(payload)
    except Exception as exc:
        logging.warning(f"No se pudo leer cache {path.name}: {exc}")
        return None


def _save_tier_cache(
    path,
    payload: Dict[str, Any],
    *,
    captured_at: str | None = None,
    source: str | None = None,
) -> bool:
    try:
        clean = {k: v for k, v in payload.items() if not k.startswith("_")}
        # La caché rápida puede contener velas sin el bloque RotationCompanies.
        if "PriceSparklines" in clean or "RotationCompanies" in clean:
            clean["_rotation_instruments"] = {
                ticker: provider_symbol(ticker) for ticker in set(ROTATION_COMPANY_TICKERS.values()) & QUOTE_LISTINGS.keys()
            }
        clean["schema_version"] = CACHE_SCHEMA_VERSION
        clean["captured_at"] = captured_at or payload.get("captured_at") or _now_utc_iso()
        if source or payload.get("source"):
            clean["source"] = source or payload.get("source")
        save_json(path, clean)
        return True
    except Exception as exc:
        logging.warning(f"No se pudo guardar cache {path.name}: {exc}")
        return False


def _cache_is_fresh(cache: Dict[str, Any] | None, ttl_seconds: int) -> bool:
    if not cache:
        return False
    age = cache.get("_cache_age_seconds")
    return age is not None and age <= ttl_seconds


def _apply_tier_cache(data: Dict[str, Any], cache: Dict[str, Any] | None, keys: tuple[str, ...], stale: bool) -> None:
    if not cache:
        return
    cache = _current_rotation_cache(cache)
    if "PE_Forward" in keys:
        _apply_cached_forward_pe(data, cache, stale=stale)
    for key in keys:
        if key in PE_FORWARD_FIELDS:
            continue
        value = cache.get(key)
        if value in (None, {}):
            continue
        status = "STALE" if stale else "OK"
        stamp = cache.get("captured_at") if isinstance(cache.get("captured_at"), str) else None
        source = str(cache.get("source") or "cache")
        detail = f"desde cache ({'stale' if stale else 'fresh'})"
        as_of_key = _ASOF_FOR_KEY.get(key)
        as_of = cache.get(as_of_key) if as_of_key else None
        as_of = as_of if isinstance(as_of, str) else None
        if key in CACHE_METRIC_GROUPS:
            _merge_metric_group_from_cache(data, key, value, status, detail, captured_at=stamp, source=source)
        else:
            data[key] = value
            _mark_quality(data, key, source, status, detail, captured_at=stamp, as_of=as_of)
    cache_age = cache.get("_cache_age_seconds")
    if isinstance(cache_age, (int, float)):
        current_age = data.get("_cache_age_seconds")
        data["_cache_age_seconds"] = max(float(current_age or 0), float(cache_age))


def _merge_metric_group_from_cache(
    data: Dict[str, Any],
    key: str,
    cached_group: Any,
    status: str,
    detail: str,
    captured_at: str | None = None,
    source: str = "cache",
) -> None:
    """Completa solo métricas ausentes; nunca pisa una lectura recién obtenida."""
    current_group = data.get(key)
    if not isinstance(current_group, dict) or not isinstance(cached_group, dict):
        return

    merged = dict(current_group)
    for name, cached_metrics in cached_group.items():
        if not isinstance(cached_metrics, dict):
            continue
        current_metrics = merged.get(name)
        metrics = dict(current_metrics) if isinstance(current_metrics, dict) else {}
        used_cache = False
        for metric, cached_value in cached_metrics.items():
            if metrics.get(metric) is None and cached_value is not None:
                metrics[metric] = cached_value
                used_cache = True
        if used_cache:
            merged[name] = metrics
            _mark_quality(data, f"{key}.{name}", source, status, detail, captured_at=captured_at)
    data[key] = merged


def _extract_tier_payload(data: Dict[str, Any], keys: tuple[str, ...]) -> Dict[str, Any]:
    payload = {key: data.get(key) for key in keys if data.get(key) not in (None, {})}
    if "PE_Forward" in payload:
        # La fecha de escritura de la caché no reemplaza la de captura del PER.
        payload["DataQuality"] = {
            key: _quality_record(data, key)
            for key in ("PE_Forward", "PE_Forward_Percentile")
            if key in payload and _quality_record(data, key)
        }
    return payload


def _cache_schema_ok(cache: Dict[str, Any] | None) -> bool:
    version = (cache or {}).get("schema_version")
    return isinstance(version, int) and version >= MIN_USABLE_CACHE_SCHEMA


def _fast_cache_complete(cache: Dict[str, Any] | None) -> bool:
    """Campos mínimos para pintar la UI, sin exigir frescura."""
    if not _cache_schema_ok(cache):
        return False
    assets = (cache or {}).get("Assets", {})
    forex = (cache or {}).get("Forex", {})
    global_markets = (cache or {}).get("GlobalMarkets", {})
    return (
        cache.get("VIX") is not None
        and assets.get("SPY", {}).get("price") is not None
        and assets.get("GLD", {}).get("price") is not None
        and forex.get("EURUSD", {}).get("price") is not None
        and any(metrics.get("price") is not None for metrics in global_markets.values())
    )


def _rotation_cache_complete(cache: Dict[str, Any] | None) -> bool:
    if not _cache_schema_ok(cache):
        return False
    companies = (cache or {}).get("RotationCompanies", {})
    expected_tickers = set(ROTATION_COMPANY_TICKERS.values())
    expected = len(expected_tickers)
    available = sum(
        1 for ticker in expected_tickers
        if (companies.get(ticker) or {}).get("price") is not None
    )
    # Una caché con una única empresa no debe bloquear la recuperación del resto.
    return expected > 0 and available / expected >= 0.90


def _rotation_cache_present(cache: Dict[str, Any] | None) -> bool:
    """Una caché parcial aún sirve para pintar lo disponible mientras se repara."""
    if not _cache_schema_ok(cache):
        return False
    companies = _current_rotation_cache(cache or {}).get("RotationCompanies", {})
    return any(isinstance(metrics, dict) and metrics.get("price") is not None for metrics in companies.values())


def _slow_cache_complete(cache: Dict[str, Any] | None) -> bool:
    if not _cache_schema_ok(cache):
        return False
    return any((cache or {}).get(key) is not None for key in SLOW_VALUE_KEYS)


def _apply_fast_cache(
    data: Dict[str, Any],
    cache: Dict[str, Any] | None,
    *,
    now: datetime,
    ttl_seconds: int,
    calendar: USEquityCalendar | None = None,
) -> None:
    """Aplica la caché rápida evaluando cada serie según su calendario real."""
    if not cache:
        return
    now_utc = to_utc(now)
    source = str(cache.get("source") or "cache")

    # Metadatos de observación y captura se copian primero para conservar trazabilidad.
    market_as_of = cache.get("Market_AsOf")
    if isinstance(market_as_of, str) and market_as_of:
        data["Market_AsOf"] = market_as_of
    market_captured = cache.get("Market_CapturedAt") or cache.get("captured_at")
    if isinstance(market_captured, str) and market_captured:
        data["Market_CapturedAt"] = market_captured
    if isinstance(cache.get("Series_AsOf"), dict):
        data["Series_AsOf"] = dict(cache["Series_AsOf"])
    if isinstance(cache.get("Series_CapturedAt"), dict):
        data["Series_CapturedAt"] = dict(cache["Series_CapturedAt"])
    if isinstance(cache.get("Series_ObservedAt"), dict):
        data["Series_ObservedAt"] = dict(cache["Series_ObservedAt"])

    def _eval_quality(q_key: str) -> tuple[str, str, str | None, str | None]:
        is_us = _is_us_equity_quality_key(q_key)
        as_of = _series_as_of_from_payload(cache, q_key)
        stamp = _series_captured_at_from_payload(cache, q_key, is_us_equity=is_us)
        age = _age_seconds_for_payload(cache, now_utc, captured_at=stamp)
        # Si una caché antigua solo conserva su edad, anclarla ahora a esta
        # serie. La edad de otra capa no debe sustituir a la del mercado.
        if stamp is None and age is not None:
            stamp = (now_utc - timedelta(seconds=age)).isoformat()
        if stamp and q_key not in data["Series_CapturedAt"]:
            data["Series_CapturedAt"][q_key] = stamp
        if as_of and q_key not in data["Series_AsOf"]:
            data["Series_AsOf"][q_key] = as_of
        if is_us:
            ev = evaluate_us_equity_freshness(
                as_of=as_of,
                observed_at=_series_observed_at_from_payload(cache, q_key),
                captured_at=stamp,
                age_seconds=age,
                ttl_seconds=ttl_seconds,
                now=now_utc,
                calendar=calendar,
                present=True,
            )
        else:
            ev = evaluate_ttl_series_freshness(
                as_of=as_of,
                captured_at=stamp,
                age_seconds=age,
                ttl_seconds=ttl_seconds,
                now=now_utc,
                present=True,
            )
        return ev["status"], f"desde cache ({ev['reason']})", stamp, ev.get("as_of")

    for key in FAST_CACHE_KEYS:
        if key in {"Market_AsOf", "Market_CapturedAt", "Series_AsOf", "Series_CapturedAt", "Series_ObservedAt"}:
            continue
        value = cache.get(key)
        if value in (None, {}):
            continue
        if key in CACHE_METRIC_GROUPS and isinstance(value, dict):
            current_group = data.get(key)
            if not isinstance(current_group, dict):
                continue
            merged = dict(current_group)
            for name, cached_metrics in value.items():
                if not isinstance(cached_metrics, dict):
                    continue
                current_metrics = merged.get(name)
                metrics = dict(current_metrics) if isinstance(current_metrics, dict) else {}
                used_cache = False
                for metric, cached_value in cached_metrics.items():
                    if metrics.get(metric) is None and cached_value is not None:
                        metrics[metric] = cached_value
                        used_cache = True
                if used_cache:
                    merged[name] = metrics
                    q_key = f"{key}.{name}"
                    status, detail, stamp, as_of = _eval_quality(q_key)
                    _mark_quality(data, q_key, source, status, detail, captured_at=stamp, as_of=as_of)
            data[key] = merged
        else:
            data[key] = value
            if key in {"PriceSparklines", "CrossPrices"}:
                stamp = cache.get("captured_at") if isinstance(cache.get("captured_at"), str) else None
                cache_age = _age_seconds_for_payload(cache, now_utc, captured_at=stamp)
                status = "STALE" if (cache_age is None or cache_age > ttl_seconds) else "OK"
                _mark_quality(data, key, source, status, "desde cache", captured_at=stamp)
            else:
                status, detail, stamp, as_of = _eval_quality(key)
                _mark_quality(data, key, source, status, detail, captured_at=stamp, as_of=as_of)

    cache_age = _age_seconds_for_payload(cache, now_utc)
    if isinstance(cache_age, (int, float)):
        current_age = data.get("_cache_age_seconds")
        data["_cache_age_seconds"] = max(float(current_age or 0), float(cache_age))


def _fast_cache_usable(
    cache: Dict[str, Any] | None,
    *,
    now: datetime | None = None,
    ttl_seconds: int | None = None,
    calendar: USEquityCalendar | None = None,
) -> bool:
    if not _fast_cache_complete(cache):
        return False
    ttl = effective_fast_market_ttl_seconds() if ttl_seconds is None else int(ttl_seconds)
    state = _evaluate_market_cache_state(
        cache,
        ttl_seconds=ttl,
        now=now,
        calendar=calendar,
    )
    return state["status"] == "OK"


def _rotation_cache_usable(cache: Dict[str, Any] | None) -> bool:
    """Indica si el detalle de empresas puede servirse sin otra descarga."""
    return _cache_is_fresh(cache, ROTATION_MARKET_CACHE_TTL_SECONDS) and _rotation_cache_present(cache)


def _timestamp_age_seconds(stamp: Any, now: datetime) -> float | None:
    parsed = parse_utc_timestamp(stamp)
    if parsed is None:
        return None
    return max(0.0, to_utc(now).timestamp() - parsed.timestamp())


def _sanitize_failed_tickers(raw: Any) -> Dict[str, Dict[str, Any]]:
    if not isinstance(raw, dict):
        return {}
    clean: Dict[str, Dict[str, Any]] = {}
    for ticker, entry in raw.items():
        if not isinstance(ticker, str) or not ticker or not isinstance(entry, dict):
            continue
        count = entry.get("count")
        last_attempt = entry.get("last_attempt")
        if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
            continue
        if not isinstance(last_attempt, str) or parse_utc_timestamp(last_attempt) is None:
            continue
        clean[ticker] = {"count": count, "last_attempt": last_attempt}
    return clean


def _is_ticker_in_cooldown(
    failed_tickers: Dict[str, Dict[str, Any]],
    ticker: str,
    *,
    now: datetime,
) -> bool:
    """Un símbolo con >= 3 fallos seguidos atribuibles al símbolo espera 24 h antes de reintentar."""
    entry = failed_tickers.get(ticker)
    if not isinstance(entry, dict):
        return False
    count = entry.get("count")
    if isinstance(count, bool) or not isinstance(count, int) or count < ROTATION_FAILURE_THRESHOLD:
        return False
    last_dt = parse_utc_timestamp(entry.get("last_attempt"))
    if last_dt is None:
        return False
    elapsed = (to_utc(now) - last_dt).total_seconds()
    return 0.0 <= elapsed < ROTATION_FAILURE_COOLDOWN_SECONDS


def _company_observation_current(
    ticker: str, as_of: Any, *, now: datetime, calendar: USEquityCalendar | None,
) -> bool:
    """Una descarga de hoy no convierte en vigente una cotización histórica."""
    observed = parse_observation_date(as_of)
    if observed is None:
        return False
    if "." in provider_symbol(ticker):
        # Plazas no estadounidenses: no aplicar NYSE a Tokio o Madrid.
        # Tolerar festivos locales, pero no semanas sin una nueva observación.
        return 0 <= (to_utc(now).date() - observed).days <= 7
    cal = calendar or DEFAULT_US_EQUITY_CALENDAR
    if not cal.covers(to_eastern(now).date()):
        return False
    try:
        return observed == cal.expected_session_date(now)
    except RuntimeError:
        return False


def _apply_rotation_cache(
    data: Dict[str, Any],
    cache: Dict[str, Any] | None,
    *,
    now: datetime,
) -> None:
    """Aplica la caché de empresas conservando la fecha y frescura real de cada símbolo (#1)."""
    if not cache:
        return
    now_utc = to_utc(now)
    source = str(cache.get("source") or "cache")
    top_stamp = cache.get("captured_at") if isinstance(cache.get("captured_at"), str) else None
    top_age = _age_seconds_for_payload(cache, now_utc, captured_at=top_stamp)
    fallback_stamp = top_stamp
    if fallback_stamp is None and isinstance(top_age, (int, float)):
        fallback_stamp = (now_utc - timedelta(seconds=top_age)).isoformat(timespec="seconds")

    raw_captured = cache.get("RotationCompanies_CapturedAt")
    captured_map = {
        str(k): str(v)
        for k, v in (raw_captured.items() if isinstance(raw_captured, dict) else ())
        if isinstance(k, str) and isinstance(v, str) and parse_utc_timestamp(v) is not None
    }
    raw_as_of = cache.get("RotationCompanies_AsOf")
    as_of_map = {
        str(k): str(v)
        for k, v in (raw_as_of.items() if isinstance(raw_as_of, dict) else ())
        if isinstance(k, str) and isinstance(v, str) and parse_observation_date(v) is not None
    }
    data["RotationCompanies_CapturedAt"] = dict(captured_map)
    data["RotationCompanies_AsOf"] = dict(as_of_map)
    data["failed_tickers"] = _sanitize_failed_tickers(cache.get("failed_tickers"))

    cached_companies = cache.get("RotationCompanies")
    if isinstance(cached_companies, dict):
        merged = dict(data.get("RotationCompanies") or {})
        for ticker, cached_metrics in cached_companies.items():
            if not isinstance(cached_metrics, dict):
                continue
            current_metrics = merged.get(ticker)
            metrics = dict(current_metrics) if isinstance(current_metrics, dict) else {}
            for metric, cached_value in cached_metrics.items():
                if metrics.get(metric) is None and cached_value is not None:
                    metrics[metric] = cached_value
            merged[ticker] = metrics

            if metrics.get("price") is None:
                _mark_quality(
                    data,
                    f"RotationCompanies.{ticker}",
                    source,
                    "MISSING",
                    "sin datos en caché",
                )
                continue
            ticker_stamp = captured_map.get(ticker) or fallback_stamp
            if ticker_stamp:
                data["RotationCompanies_CapturedAt"][ticker] = ticker_stamp
            ticker_as_of = as_of_map.get(ticker)
            ticker_age = _timestamp_age_seconds(ticker_stamp, now_utc)
            if ticker_age is None:
                ticker_age = top_age
            is_fresh = ticker_age is not None and ticker_age <= ROTATION_MARKET_CACHE_TTL_SECONDS
            status = "OK" if is_fresh else "STALE"
            detail = "desde cache (fresh)" if is_fresh else "desde cache (último precio)"
            _mark_quality(
                data,
                f"RotationCompanies.{ticker}",
                source,
                status,
                detail,
                captured_at=ticker_stamp,
                as_of=ticker_as_of,
            )
        data["RotationCompanies"] = merged

    dedicated_sparklines = _rotation_only_sparklines(cache)
    if dedicated_sparklines:
        data["PriceSparklines"] = {**(data.get("PriceSparklines") or {}), **dedicated_sparklines}

    if isinstance(top_age, (int, float)):
        current_age = data.get("_cache_age_seconds")
        data["_cache_age_seconds"] = max(float(current_age or 0), float(top_age))


def _slow_cache_usable(cache: Dict[str, Any] | None) -> bool:
    # La capa macro cambia de contrato con más frecuencia que mercado/rotación.
    # Una caché antigua puede contener IPC interanual y, aun así, carecer de
    # IPC mensual, inflación subyacente, energía o tipos reales. No debe
    # considerarse vigente para el motor de oro aunque todavía sirva de fallback.
    return (
        (cache or {}).get("schema_version") == CACHE_SCHEMA_VERSION
        and _cache_is_fresh(cache, SLOW_MACRO_CACHE_TTL_SECONDS)
        and _slow_cache_complete(cache)
    )


def _layer_freshness(
    label: str,
    cache: Dict[str, Any] | None,
    *,
    live: bool,
    present: bool,
    ttl: int,
) -> Dict[str, Any]:
    """Edad de una capa de datos: live=0, caché con TTL, o ausente."""
    if live:
        return {"label": label, "age_seconds": 0, "status": "OK", "ttl_seconds": ttl}
    if not present:
        return {"label": label, "age_seconds": None, "status": "MISSING", "ttl_seconds": ttl}
    age = (cache or {}).get("_cache_age_seconds")
    if not isinstance(age, (int, float)):
        return {"label": label, "age_seconds": None, "status": "UNKNOWN", "ttl_seconds": ttl}
    status = "OK" if age <= ttl else "STALE"
    return {"label": label, "age_seconds": int(round(age)), "status": status, "ttl_seconds": ttl}


def _run_isolated(code: str, timeout: int) -> int:
    """Ejecuta código en un proceso aparte y lo mata si se pasa de tiempo.

    yfinance no respeta timeouts de requests: hay que cortar el proceso.
    subprocess (no multiprocessing) funciona desde el threadpool de FastAPI.
    """
    root = Path(__file__).resolve().parent
    command = [sys.executable, "-B", "-c", code]
    cwd = root
    if sys.flags.isolated:
        # EngineProcess arranca el Python *base* con -I y añade el proyecto
        # y site-packages después de inicializarlo. Un nuevo intérprete no
        # hereda sys.path. Repetir el aislamiento, sin recurrir a PYTHONPATH
        # ni interpolar las rutas en el código del hijo.
        paths = [p for p in sys.path if isinstance(p, str) and os.path.isabs(p)]
        init = "import os, sys\nos.chdir(sys.argv[1])\nsys.path[:] = sys.argv[2:]\n"
        command = [sys.executable, "-I", "-B", "-c", init + code, str(root), *paths]
        cwd = Path(root.anchor)
    proc = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        # No esperar con una tubería sin lector: suficientes avisos de Yahoo
        # bloquearían todo el lote. Nunca registrar texto crudo del proveedor.
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        cwd=str(cwd),
    )
    try:
        proc.wait(timeout=timeout)
        if proc.returncode:
            engine_logger.warning("Proceso de Yahoo fallido; código=%s", proc.returncode)
        return int(proc.returncode or 0)
    except subprocess.TimeoutExpired:
        engine_logger.warning("Proceso de Yahoo sin respuesta tras %s s", timeout)
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            proc.kill()
        try:
            proc.wait(timeout=2)
        except Exception:
            pass
        return -9


def _yf_download_job(
    tickers: list[str],
    period: str,
    output_path: str,
    interval: str = "1d",
) -> None:
    """Proceso aparte para poder matarlo si Yahoo no responde."""
    import pandas as pd
    import yfinance as yf

    frame = yf.download(
        tickers,
        period=period,
        interval=interval,
        progress=False,
        # Un lote de 60 descargas en serie agotaba los 25 s con latencias
        # de apenas 420 ms. Como máximo dos hilos por cada uno de los 3 lotes.
        threads=2 if len(tickers) > 1 else False,
        auto_adjust=False,
    )
    if frame is None or not isinstance(frame, pd.DataFrame) or frame.empty:
        return
    frame.to_pickle(output_path)


def _yf_download(
    tickers: list[str],
    period: str = "2y",
    timeout: int = YFINANCE_TIMEOUT_SECONDS,
    interval: str = "1d",
):
    """Descarga yfinance con tope de tiempo real. Si vence, se mata el proceso."""
    if not tickers:
        return None
    handle = tempfile.NamedTemporaryFile(suffix=".pkl", delete=False)
    output_path = handle.name
    handle.close()
    try:
        rc = _run_isolated(
            "from data_ingestion import _yf_download_job; "
            f"_yf_download_job({list(tickers)!r}, {period!r}, {output_path!r}, {interval!r})",
            timeout,
        )
        if rc != 0 or not Path(output_path).exists() or Path(output_path).stat().st_size == 0:
            if rc == -9:
                logging.warning(f"yfinance superó {timeout}s; se mantiene la caché local si existe.")
            return None
        return pd.read_pickle(output_path)
    except Exception as exc:
        logging.error(f"Fallo en yfinance: {exc}")
        return None
    finally:
        try:
            Path(output_path).unlink(missing_ok=True)
        except Exception:
            pass


def _extract_close_frame(df: pd.DataFrame | None, tickers: list[str] | None = None) -> pd.DataFrame | None:
    if df is None or not isinstance(df, pd.DataFrame) or df.empty or "Close" not in df.columns:
        return None
    close = df["Close"]
    if isinstance(close, pd.Series):
        if tickers and len(tickers) == 1:
            return pd.DataFrame({tickers[0]: close}, index=close.index)
        name = str(close.name) if close.name else None
        return pd.DataFrame({name: close}, index=close.index) if name else None
    return close if isinstance(close, pd.DataFrame) else None


def _normalize_single_ticker_ohlc(frame: pd.DataFrame, ticker: str) -> pd.DataFrame:
    """Convierte un DataFrame OHLC plano de un único ticker a MultiIndex (campo, ticker)."""
    if isinstance(frame.columns, pd.MultiIndex) or "Close" not in frame.columns:
        return frame
    if isinstance(frame["Close"], pd.Series):
        normalized = frame.copy()
        normalized.columns = pd.MultiIndex.from_tuples([(str(col), ticker) for col in frame.columns])
        return normalized
    return frame


def _yf_download_batches(
    tickers: list[str],
    *,
    period: str = "2y",
    batch_size: int = 60,
    timeout: int = 25,
    max_workers: int = 3,
):
    """Descarga universos grandes sin perderlo todo si un lote se atasca."""
    chunks = [tickers[index:index + batch_size] for index in range(0, len(tickers), batch_size)]
    if not chunks:
        return None

    def fetch(chunk: list[str]):
        # A partir de aquí, incluida la atribución de fallos por lote, se trabaja
        # con ID estables. Solo el adaptador de Yahoo usa el símbolo cotizado.
        ids = {provider_symbol(ticker): ticker for ticker in chunk}
        frame = _yf_download(list(ids), period=period, timeout=timeout)
        if isinstance(frame, pd.DataFrame):
            return frame.rename(columns=ids)
        return frame

    with ThreadPoolExecutor(max_workers=min(max_workers, len(chunks))) as executor:
        candidates = list(executor.map(fetch, chunks))

    frames: list[pd.DataFrame] = []
    successful_batch_tickers: set[str] = set()
    failed_batch_tickers: set[str] = set()
    for chunk, raw_frame in zip(chunks, candidates):
        if not isinstance(raw_frame, pd.DataFrame) or raw_frame.empty:
            failed_batch_tickers.update(chunk)
            continue
        frame = _normalize_single_ticker_ohlc(raw_frame, chunk[0]) if len(chunk) == 1 else raw_frame
        close_part = _extract_close_frame(frame, chunk)
        if close_part is not None:
            has_any_valid = any(
                ticker in close_part.columns and not close_part[ticker].dropna().empty
                for ticker in chunk
            )
        else:
            has_any_valid = bool(not frame.dropna(how="all").empty)
        if not has_any_valid:
            failed_batch_tickers.update(chunk)
            continue
        frames.append(frame)
        successful_batch_tickers.update(chunk)

    if not frames:
        return None
    merged = pd.concat(frames, axis=1).sort_index()
    if merged.columns.duplicated().any():
        merged = merged.loc[:, ~merged.columns.duplicated()]
    merged.attrs["successful_batch_tickers"] = successful_batch_tickers
    merged.attrs["failed_batch_tickers"] = failed_batch_tickers
    return merged


def _sparkline_points(series: pd.Series, spy: pd.Series | None = None, points: int = SPARKLINE_POINTS) -> list[dict]:
    closes = series.dropna().tail(points)
    if closes.empty:
        return []
    spy_aligned = spy.dropna().reindex(closes.index).ffill() if spy is not None else None
    base = float(closes.iloc[0])
    spy_base = None
    if spy_aligned is not None and not spy_aligned.empty and pd.notna(spy_aligned.iloc[0]) and float(spy_aligned.iloc[0]):
        spy_base = float(spy_aligned.iloc[0])
    out: list[dict] = []
    for idx, value in closes.items():
        px = float(value)
        rel = None
        if spy_aligned is not None and spy_base and base:
            spy_px = spy_aligned.loc[idx] if idx in spy_aligned.index else None
            if spy_px is not None and pd.notna(spy_px) and float(spy_px):
                rel = round(((px / base) - (float(spy_px) / spy_base)) * 100, 2)
        date = idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx)[:10]
        out.append({"date": date, "value": round(px, 4), "rel_spy": rel})
    return out


def _ohlc_series(df: pd.DataFrame, field: str, ticker: str) -> pd.Series | None:
    if df is None or df.empty or not ticker:
        return None
    try:
        if isinstance(df.columns, pd.MultiIndex):
            if field in df.columns.get_level_values(0):
                chunk = df[field]
                series = _single_ohlc_column(chunk, ticker)
                if series is not None:
                    return series
            if ticker in df.columns.get_level_values(0):
                chunk = df[ticker]
                series = _single_ohlc_column(chunk, field)
                if series is not None:
                    return series
            return None
        if field in df.columns:
            extracted = df[field]
            return extracted if isinstance(extracted, pd.Series) else None
    except Exception:
        return None
    return None


def _single_ohlc_column(chunk: pd.Series | pd.DataFrame, name: str) -> pd.Series | None:
    if isinstance(chunk, pd.Series):
        return chunk
    if not isinstance(chunk, pd.DataFrame) or chunk.empty:
        return None
    if name in chunk.columns:
        extracted = chunk[name]
        return extracted if isinstance(extracted, pd.Series) else None
    return None


def _ohlc_sparkline_points(
    df: pd.DataFrame,
    ticker: str,
    spy: pd.Series | None = None,
    points: int = SPARKLINE_POINTS,
    decimals: int = 4,
) -> list[dict]:
    close = _ohlc_series(df, "Close", ticker)
    if close is None:
        return []
    close = close.dropna()
    if close.empty:
        return []
    open_s = _ohlc_series(df, "Open", ticker)
    high_s = _ohlc_series(df, "High", ticker)
    low_s = _ohlc_series(df, "Low", ticker)
    volume_s = _ohlc_series(df, "Volume", ticker)
    ma20 = close.rolling(20, min_periods=20).mean()
    window = close.tail(points)
    spy_aligned = spy.dropna().reindex(window.index).ffill() if spy is not None else None
    base = float(window.iloc[0])
    spy_base = None
    if spy_aligned is not None and not spy_aligned.empty and pd.notna(spy_aligned.iloc[0]) and float(spy_aligned.iloc[0]):
        spy_base = float(spy_aligned.iloc[0])

    out: list[dict] = []
    for idx, value in window.items():
        px = float(value)

        def _px(series: pd.Series | None) -> float | None:
            if series is None:
                return None
            try:
                raw = series.loc[idx]
            except Exception:
                return None
            if raw is None or pd.isna(raw):
                return None
            return round(float(raw), decimals)

        rel = None
        if spy_aligned is not None and spy_base and base:
            spy_px = spy_aligned.loc[idx] if idx in spy_aligned.index else None
            if spy_px is not None and pd.notna(spy_px) and float(spy_px):
                rel = round(((px / base) - (float(spy_px) / spy_base)) * 100, 2)
        ma = _px(ma20)
        open_px, high_px, low_px = _px(open_s), _px(high_s), _px(low_s)
        volume = _px(volume_s)
        synthetic_ohlc = any(value is None for value in (open_px, high_px, low_px))
        date = idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx)[:10]
        out.append({
            "date": date,
            "value": round(px, decimals),
            "open": open_px if open_px is not None else round(px, decimals),
            "high": high_px if high_px is not None else round(px, decimals),
            "low": low_px if low_px is not None else round(px, decimals),
            "ma20": ma,
            "volume": volume,
            "rel_spy": rel,
            "synthetic_ohlc": synthetic_ohlc,
        })
    return out


def _sparkline_alias(ticker: str) -> str:
    aliases = {"EURUSD=X": "EURUSD", "^VIX": "VIX", "GC=F": "XAUUSD"}
    for pair, yf_ticker in FOREX_TICKERS.items():
        aliases[str(yf_ticker)] = pair
    return aliases.get(ticker, ticker)


def _sparkline_decimals(alias: str) -> int:
    return 5 if alias == "EURUSD" else 2


def _sparkline_universe() -> set[str]:
    return set(
        DECISION_ASSETS
        + ROTATION_ASSETS
        + list(FOREX_TICKERS.values())
        + list(GLOBAL_MARKET_TICKERS.values())
        + ["^VIX", "SPY", "GC=F"]
    )


def _rotation_only_sparklines(payload: Dict[str, Any] | None) -> Dict[str, list]:
    """La rotación almacena sus minigráficos; las otras capas conservan sus velas.

    No se renormaliza rel_spy ni se desecha OHLC: los 42 puntos son los mismos que
    ya mostraba el cliente. Los cruces entre catálogos, GLD y XAUUSD permanecen
    en el mercado y no pierden su ventana de 252 sesiones.
    """
    points = (payload or {}).get("PriceSparklines")
    if not isinstance(points, dict):
        return {}
    core = {_sparkline_alias(ticker) for ticker in _sparkline_universe()}
    rotation = set(ROTATION_COMPANY_TICKERS.values()) - core
    return {
        ticker: rows[-ROTATION_SPARKLINE_POINTS:]
        for ticker, rows in points.items()
        if ticker in rotation and isinstance(rows, list) and rows
    }


def _save_rotation_preview(
    data: Dict[str, Any], *, captured_at: str, now: datetime,
) -> Dict[str, Any] | None:
    """Solo se puede quitar un respaldo si la copia nueva es realmente legible."""
    payload = _extract_tier_payload(data, ROTATION_CACHE_KEYS)
    if not payload:
        return None
    previews = _rotation_only_sparklines(data)
    if previews:
        payload["PriceSparklines"] = previews
    written = _save_tier_cache(
        ROTATION_MARKET_CACHE_FILE, payload, captured_at=captured_at, source="yfinance:companies",
    )
    if written is not True or not previews:
        return None
    saved = _load_tier_cache(ROTATION_MARKET_CACHE_FILE, now=now)
    return saved if _rotation_cache_present(saved) else None


def _market_cache_projection(
    payload: Dict[str, Any], rotation_cache: Dict[str, Any] | None,
) -> Dict[str, Any]:
    """Mientras el archivo de rotación no tenga la serie idéntica, deja respaldo.

    El cache de rotación se lee antes de decidir qué descartar. No se presupone
    que una escritura fallida (o pendiente justo ahora) se haya guardado.
    """
    points = payload.get("PriceSparklines")
    if not isinstance(points, dict):
        return payload
    preview = _rotation_only_sparklines(payload)
    if not preview:
        return payload
    dedicated = _rotation_only_sparklines(rotation_cache)
    return {
        **payload,
        "PriceSparklines": {
            ticker: preview.get(ticker, rows)
            for ticker, rows in points.items()
            if ticker not in preview or preview[ticker] != dedicated.get(ticker)
        },
    }


def _build_ohlc_sparklines(
    df: pd.DataFrame,
    df_close: pd.DataFrame | None = None,
    tickers: list[str] | None = None,
) -> Dict[str, list]:
    spy = None
    if df_close is not None and "SPY" in df_close.columns:
        spy = df_close["SPY"].dropna()
    result: Dict[str, list] = {}
    for yf_ticker in tickers or _sparkline_universe():
        alias = _sparkline_alias(str(yf_ticker))
        points = _ohlc_sparkline_points(
            df,
            str(yf_ticker),
            spy=spy if alias != "SPY" else None,
            decimals=_sparkline_decimals(alias),
        )
        if points:
            result[alias] = points
    return result


def _build_sparklines(df_close: pd.DataFrame, tickers: list[str] | None = None) -> Dict[str, list]:
    spy = df_close["SPY"].dropna() if "SPY" in df_close.columns else None
    wanted = list(tickers) if tickers is not None else list(_sparkline_universe())
    result: Dict[str, list] = {}
    for ticker in wanted:
        if ticker not in df_close.columns:
            continue
        alias = _sparkline_alias(ticker)
        points = _sparkline_points(df_close[ticker], spy if alias != "SPY" else None)
        if points:
            result[alias] = points
    return result


def _calculate_sector_correlation(df_close: pd.DataFrame, etfs: list, window: int = 20) -> float | None:
    """Correlación media de retornos diarios entre todos los pares de ETFs sectoriales."""
    available = [e for e in etfs if e in df_close.columns]
    if len(available) < 2:
        return None

    returns = df_close[available].pct_change().dropna().tail(window)
    if len(returns) < 10:
        return None

    correlations = []
    for a, b in combinations(available, 2):
        c = returns[a].corr(returns[b])
        if not np.isnan(c):
            correlations.append(c)

    return float(np.mean(correlations)) if correlations else None


def _calculate_asset_metrics(df_close: pd.DataFrame, ticker: str) -> Dict[str, float | None]:
    """Calcula métricas simples de tendencia, momentum y volatilidad para un ETF."""
    metrics = {
        "price": None,
        "ma20": None,
        "ma50": None,
        "ma200": None,
        "momentum_1m": None,
        "momentum_3m": None,
        "volatility_20d": None,
    }

    if ticker not in df_close.columns:
        return metrics

    series = df_close[ticker].dropna()
    if series.empty:
        return metrics

    last_price = _finite_float(series.iloc[-1])
    if last_price is None or last_price <= 0:
        return metrics
    metrics["price"] = last_price
    if len(series) >= 20:
        metrics["ma20"] = float(series.tail(20).mean())
        returns = series.pct_change().dropna().tail(20)
        if not returns.empty:
            metrics["volatility_20d"] = float(returns.std() * np.sqrt(252) * 100)
    if len(series) >= 50:
        metrics["ma50"] = float(series.tail(50).mean())
    if len(series) >= 200:
        metrics["ma200"] = float(series.tail(200).mean())
    if len(series) >= 22:
        base = series.iloc[-22]
        if base > 0:
            metrics["momentum_1m"] = float(((series.iloc[-1] - base) / base) * 100)
    if len(series) >= 64:
        base = series.iloc[-64]
        if base > 0:
            metrics["momentum_3m"] = float(((series.iloc[-1] - base) / base) * 100)

    return metrics


def _close_last(df_close: pd.DataFrame, ticker: str) -> float | None:
    if df_close is None or ticker not in df_close.columns:
        return None
    series = df_close[ticker].dropna()
    if series.empty:
        return None
    return float(series.iloc[-1])


def _series_last_date(df_close: pd.DataFrame, ticker: str) -> str | None:
    """Fecha YYYY-MM-DD de la última observación no nula del ticker, o None."""
    if df_close is None or ticker not in df_close.columns:
        return None
    series = df_close[ticker].dropna()
    if series.empty:
        return None
    parsed = parse_observation_date(series.index[-1])
    return parsed.isoformat() if parsed else None


def _series_last_observed_at(df_close: pd.DataFrame, ticker: str) -> str | None:
    """Solo acepta marcas horarias explícitas; un índice diario no prueba el cierre."""
    if ticker not in df_close.columns:
        return None
    series = df_close[ticker].dropna()
    if series.empty:
        return None
    stamp = series.index[-1]
    if not isinstance(stamp, datetime) or stamp.utcoffset() is None:
        return None
    if stamp.hour == stamp.minute == stamp.second == stamp.microsecond == 0:
        return None
    return stamp.isoformat()


def _correlation_last_date(df_close: pd.DataFrame, etfs: list[str]) -> str | None:
    """Sesión conservadora (más antigua) entre los ETFs sectoriales usados."""
    if df_close is None:
        return None
    available = [etf for etf in etfs if etf in df_close.columns]
    if len(available) < 2:
        return None
    dates: list[str] = []
    for etf in available:
        obs = _series_last_date(df_close, etf)
        if obs is None:
            return None
        dates.append(obs)
    return min(dates)


def _apply_cross_sanity(data: Dict[str, Any]) -> list[str]:
    """Cruza fuentes hermanas. Si divergen, marca MISSING y no deja puntuar el print raro."""
    rejected: list[str] = []
    vix = data.get("VIX")
    if isinstance(vix, (int, float)) and not (SANITY_VIX_MIN <= float(vix) <= SANITY_VIX_MAX):
        data["VIX"] = None
        for key in ("VIX_MA5", "VIX_MA10", "VIX_MA20"):
            data[key] = None
        _mark_quality(
            data, "VIX", "sanity:^VIX", "MISSING",
            f"saneamiento cruzado: VIX {vix:.1f} fuera de rango {SANITY_VIX_MIN:.0f}–{SANITY_VIX_MAX:.0f}",
        )
        rejected.append("VIX")

    cross = data.get("CrossPrices") if isinstance(data.get("CrossPrices"), dict) else {}
    spy = (data.get("Assets") or {}).get("SPY") or {}
    spy_px = spy.get("price")
    ivv_px = cross.get("IVV")
    if (
        isinstance(spy_px, (int, float)) and spy_px > 0
        and isinstance(ivv_px, (int, float)) and ivv_px > 0
    ):
        gap = abs(spy_px / ivv_px - 1.0) * 100
        if gap > SANITY_SPY_IVV_PCT:
            spy = dict(spy)
            spy["price"] = None
            data.setdefault("Assets", {})["SPY"] = spy
            _mark_quality(
                data, "Assets.SPY", "sanity:SPY/IVV", "MISSING",
                f"saneamiento cruzado: SPY vs IVV diverge {gap:.1f}%",
            )
            rejected.append("SPY")

    fx = (data.get("Forex") or {}).get("EURUSD") or {}
    eur = fx.get("price")
    usd = cross.get("USDEUR")
    if isinstance(eur, (int, float)) and eur > 0 and isinstance(usd, (int, float)) and usd > 0:
        product = eur * usd
        if abs(product - 1.0) > SANITY_FX_PRODUCT_TOL:
            fx = dict(fx)
            fx["price"] = None
            data.setdefault("Forex", {})["EURUSD"] = fx
            _mark_quality(
                data, "Forex.EURUSD", "sanity:EURUSD", "MISSING",
                f"saneamiento cruzado: EURUSD×USDEUR={product:.4f}, no ~1",
            )
            rejected.append("EURUSD")
    return rejected


def _restamp_observation_quality(data: Dict[str, Any]) -> None:
    """as_of = fecha de la observación FRED, no la hora de captura NEXUS."""
    mapping = (
        ("CPI_YoY_Pct", "CPI_AsOf", "FRED:CPIAUCSL"),
        ("CPI_MoM_Pct", "CPI_AsOf", "FRED:CPIAUCSL"),
        ("CPI_3M_Annualized_Pct", "CPI_AsOf", "FRED:CPIAUCSL"),
        ("CPI_Latest", "CPI_AsOf", "FRED:CPIAUCSL"),
        ("Core_CPI_MoM_Pct", "Core_CPI_AsOf", "FRED:CPILFESL"),
        ("Core_CPI_3M_Annualized_Pct", "Core_CPI_AsOf", "FRED:CPILFESL"),
        ("Core_CPI_YoY_Pct", "Core_CPI_AsOf", "FRED:CPILFESL"),
        ("PCE_MoM_Pct", "PCE_AsOf", "FRED:PCEPI"),
        ("PCE_3M_Annualized_Pct", "PCE_AsOf", "FRED:PCEPI"),
        ("PCE_YoY_Pct", "PCE_AsOf", "FRED:PCEPI"),
        ("Core_PCE_MoM_Pct", "Core_PCE_AsOf", "FRED:PCEPILFE"),
        ("Core_PCE_3M_Annualized_Pct", "Core_PCE_AsOf", "FRED:PCEPILFE"),
        ("Core_PCE_YoY_Pct", "Core_PCE_AsOf", "FRED:PCEPILFE"),
        ("Energy_CPI_MoM_Pct", "Energy_CPI_AsOf", "FRED:CPIENGSL"),
        ("Energy_CPI_YoY_Pct", "Energy_CPI_AsOf", "FRED:CPIENGSL"),
        ("Real_Yield_10Y_Pct", "Real_Yield_10Y_AsOf", "FRED:DFII10"),
        ("Real_Yield_10Y_1M_Change_Pp", "Real_Yield_10Y_AsOf", "FRED:DFII10"),
        ("Breakeven_10Y_Pct", "Breakeven_10Y_AsOf", "FRED:T10YIE"),
        ("WTI_1M_Change_Pct", "WTI_AsOf", "FRED:DCOILWTICO"),
        ("Unemployment_1M_Change_Pp", "Unemployment_AsOf", "FRED:UNRATE"),
        ("Payrolls_1M_Change_Thousands", "Payrolls_AsOf", "FRED:PAYEMS"),
        ("Industrial_Production_MoM_Pct", "Industrial_Production_AsOf", "FRED:INDPRO"),
        ("M2_Change_Pct", "M2_AsOf", "FRED:WM2NS"),
        ("M2_Latest", "M2_AsOf", "FRED:WM2NS"),
        ("China_M2_YoY_Pct", "China_M2_AsOf", "FRED:MYAGM2CNM189N"),
        ("US2Y", "US2Y_AsOf", "FRED:DGS2"),
        ("Yield_Curve_Spread", "Yield_Curve_AsOf", "FRED:DGS10-DGS2"),
        ("CFTC_MM_Net_Contracts", "CFTC_AsOf", CFTC_SOURCE),
        ("CFTC_MM_Net_Pct_OI", "CFTC_AsOf", CFTC_SOURCE),
        ("CFTC_MM_Weekly_Change_Contracts", "CFTC_AsOf", CFTC_SOURCE),
        ("CFTC_MM_4W_Change_Contracts", "CFTC_AsOf", CFTC_SOURCE),
        ("CFTC_MM_4W_Change_Pct_OI", "CFTC_AsOf", CFTC_SOURCE),
        ("CFTC_MM_Percentile_3Y", "CFTC_AsOf", CFTC_SOURCE),
        ("CFTC_MM_ZScore_3Y", "CFTC_AsOf", CFTC_SOURCE),
        ("CFTC_Price_Positioning_Divergence", "CFTC_AsOf", CFTC_SOURCE),
        ("CFTC_Concentration_4_Long_Pct", "CFTC_AsOf", CFTC_SOURCE),
        ("CFTC_Concentration_4_Short_Pct", "CFTC_AsOf", CFTC_SOURCE),
        ("CFTC_Concentration_8_Long_Pct", "CFTC_AsOf", CFTC_SOURCE),
        ("CFTC_Concentration_8_Short_Pct", "CFTC_AsOf", CFTC_SOURCE),
    )
    quality = data.setdefault("DataQuality", {})
    for key, as_of_key, source in mapping:
        as_of = data.get(as_of_key)
        item = quality.get(key)
        if not as_of or not isinstance(item, dict):
            continue
        item["source"] = source
        item["as_of"] = as_of
        detail = str(item.get("detail") or "")
        note = f"observación {as_of}"
        if note not in detail:
            item["detail"] = f"{detail}; {note}".strip("; ") if detail else note


def _finite_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return num if math.isfinite(num) else None


def _observation_age_exceeds_limit(
    obs_date_value: Any,
    max_age_days: int,
    *,
    today: date | None = None,
) -> bool:
    """Devuelve True si la fecha de observación no es válida o supera max_age_days."""
    obs_date = parse_observation_date(obs_date_value)
    if obs_date is None:
        return True
    ref_today = today if today is not None else datetime.now(timezone.utc).date()
    return (ref_today - obs_date).days > int(max_age_days)


def _sanitize_fred_observations(
    observations: Any,
    *,
    today: date | None = None,
) -> tuple[list[Dict[str, Any]], int]:
    """Valida fechas/valores de observaciones FRED, descarta fechas futuras y ordena descendente."""
    if not isinstance(observations, list):
        return [], 0
    ref_today = today if today is not None else datetime.now(timezone.utc).date()
    by_date: Dict[date, float] = {}
    rejected = 0
    for item in observations:
        if not isinstance(item, dict):
            rejected += 1
            continue
        obs_date = parse_observation_date(item.get("date"))
        val = _finite_float(item.get("value"))
        if obs_date is None or obs_date > ref_today or val is None:
            rejected += 1
            continue
        if obs_date not in by_date:
            by_date[obs_date] = val
    ordered = sorted(by_date.items(), key=lambda pair: pair[0], reverse=True)
    return [{"date": day.isoformat(), "value": value} for day, value in ordered], rejected


def _parse_siblis_forward_pe_rows(
    rows: Any,
    *,
    today: date | None = None,
) -> Dict[str, Any]:
    """Ordena por fecha parseada, descarta fechas futuras/inválidas y evalúa caducidad (#22)."""
    empty: Dict[str, Any] = {
        "PE_Forward": None,
        "PE_Forward_Date": None,
        "PE_Forward_Source": None,
        "PE_Forward_Percentile": None,
        "age_days": None,
        "status": "MISSING",
        "detail": "sin observaciones en Siblis",
    }
    if not isinstance(rows, list) or not rows:
        return empty

    ref_today = today if today is not None else datetime.now(timezone.utc).date()
    by_date: Dict[date, float] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_date = row.get("trading_day (EOD)")
        if raw_date is None:
            raw_date = row.get("date")
        obs_date = parse_observation_date(raw_date)
        val = _finite_float(row.get("value"))
        if obs_date is None or obs_date > ref_today or val is None or val <= 0:
            continue
        by_date[obs_date] = val

    if not by_date:
        return {
            **empty,
            "status": "INVALID",
            "detail": "sin observaciones válidas en Siblis (descartadas fechas futuras o valores inválidos)",
        }

    ordered = sorted(by_date.items(), key=lambda pair: pair[0])
    latest_date, current = ordered[-1]
    values = [value for _, value in ordered]
    rank = sum(1 for value in values if value <= current)
    percentile = round((rank / len(values)) * 100, 1)
    age_days = (ref_today - latest_date).days
    is_stale = age_days > PE_FORWARD_MAX_AGE_DAYS
    status = "STALE" if is_stale else "OK"
    detail = (
        f"Proxy U.S. Large Cap; observación {latest_date.isoformat()} ({age_days} d, supera {PE_FORWARD_MAX_AGE_DAYS} d)"
        if is_stale
        else f"Proxy U.S. Large Cap; observación {latest_date.isoformat()} ({age_days} d)"
    )
    return {
        "PE_Forward": current,
        "PE_Forward_Date": latest_date.isoformat(),
        "PE_Forward_Source": "Siblis USA Large Cap proxy",
        "PE_Forward_Percentile": percentile,
        "age_days": age_days,
        "status": status,
        "detail": detail,
    }


def _compute_yield_curve_spread(
    us10y_obs: Any,
    us2y_obs: Any,
    *,
    today: date | None = None,
    max_age_days: int = CADENCE_MAX_OBSERVATION_AGE_DAYS["daily"],
    max_gap_days: int = YIELD_CURVE_MAX_DATE_GAP_DAYS,
) -> Dict[str, Any]:
    """Calcula el diferencial 10Y-2Y exclusivamente con FRED DGS10 y DGS2 de la misma sesión (#23)."""
    ref_today = today if today is not None else datetime.now(timezone.utc).date()
    clean_10, rejected_10 = _sanitize_fred_observations(us10y_obs, today=ref_today)
    clean_2, rejected_2 = _sanitize_fred_observations(us2y_obs, today=ref_today)

    if not clean_10 or not clean_2:
        had_invalid = (not clean_10 and rejected_10 > 0) or (not clean_2 and rejected_2 > 0)
        return {
            "spread": None,
            "as_of": None,
            "status": "INVALID" if had_invalid else "MISSING",
            "detail": (
                "observaciones futuras o inválidas en DGS10/DGS2"
                if had_invalid
                else "falta DGS10 o DGS2 en FRED"
            ),
        }

    map_10 = {parse_observation_date(obs["date"]): float(obs["value"]) for obs in clean_10}
    map_2 = {parse_observation_date(obs["date"]): float(obs["value"]) for obs in clean_2}
    latest_10 = max(map_10)
    latest_2 = max(map_2)
    gap_days = abs((latest_10 - latest_2).days)
    if gap_days > max_gap_days:
        return {
            "spread": None,
            "as_of": None,
            "status": "MISSING",
            "detail": (
                f"fechas desalineadas ({gap_days} d > {max_gap_days} d): "
                f"DGS10 {latest_10.isoformat()} vs DGS2 {latest_2.isoformat()}"
            ),
        }

    common_dates = set(map_10) & set(map_2)
    if not common_dates:
        return {
            "spread": None,
            "as_of": None,
            "status": "MISSING",
            "detail": (
                f"fechas desalineadas (sin sesión común): "
                f"DGS10 {latest_10.isoformat()} vs DGS2 {latest_2.isoformat()}"
            ),
        }

    common = max(common_dates)
    if (ref_today - common).days > int(max_age_days):
        return {
            "spread": None,
            "as_of": common.isoformat(),
            "status": "DISCONTINUED",
            "detail": f"última observación {common.isoformat()} (supera el tope de {max_age_days} días)",
        }

    v10 = map_10[common]
    v2 = map_2[common]
    spread = round(v10 - v2, 2)
    return {
        "spread": spread,
        "as_of": common.isoformat(),
        "status": "OK",
        "detail": f"sesión común {common.isoformat()} (DGS10 {v10:.2f}% − DGS2 {v2:.2f}%)",
    }


def _enforce_macro_observation_freshness(
    data: Dict[str, Any],
    *,
    now: datetime | None = None,
) -> Dict[str, Any]:
    """Aplica caducidad por observación a series macro (#4), PER forward (#22) y curva (#23)."""
    now_utc = to_utc(now)
    ref_today = now_utc.date()
    captured_at = now_utc.isoformat(timespec="seconds")
    for as_of_key, source, max_age_days, value_keys, extra_note in _MACRO_OBSERVATION_GROUPS:
        raw_as_of = data.get(as_of_key)
        if raw_as_of in (None, ""):
            if as_of_key == "China_M2_AsOf" and data.get("China_M2_YoY_Pct") is not None:
                data["China_M2_YoY_Pct"] = None
                _mark_quality(
                    data, "China_M2_YoY_Pct", source, "INVALID",
                    "M2 China descartado: la caché no conserva la fecha de observación",
                    captured_at=captured_at,
                )
            if as_of_key == "Yield_Curve_AsOf" and data.get("Yield_Curve_Spread") is not None:
                data["Yield_Curve_Spread"] = None
                _mark_quality(
                    data,
                    "Yield_Curve_Spread",
                    "FRED:DGS10-DGS2",
                    "MISSING",
                    "sin fecha de sesión común verificada (requiere FRED DGS10 y DGS2)",
                    captured_at=captured_at,
                )
            continue

        obs_date = parse_observation_date(raw_as_of)
        if obs_date is None or obs_date > ref_today:
            reason = (
                f"fecha de observación futura ({raw_as_of})"
                if obs_date is not None
                else f"fecha de observación inválida ({raw_as_of})"
            )
            for key in value_keys:
                data[key] = None
                _mark_quality(
                    data,
                    key,
                    source,
                    "INVALID",
                    reason,
                    captured_at=captured_at,
                    as_of=str(raw_as_of),
                )
            continue

        if (ref_today - obs_date).days > max_age_days:
            suffix = f"; {extra_note}" if extra_note else ""
            detail = f"última observación {obs_date.isoformat()} (supera el tope de {max_age_days} días{suffix})"
            for key in value_keys:
                data[key] = None
                _mark_quality(
                    data,
                    key,
                    source,
                    "DISCONTINUED",
                    detail,
                    captured_at=captured_at,
                    as_of=obs_date.isoformat(),
                )
            continue

        for key in value_keys:
            if key in data and data[key] is not None and _finite_float(data[key]) is None:
                data[key] = None
                _mark_quality(
                    data,
                    key,
                    source,
                    "INVALID",
                    "valor numérico inválido",
                    captured_at=captured_at,
                    as_of=obs_date.isoformat(),
                )

    _validate_forward_pe(data, today=ref_today, captured_at=captured_at)

    raw_pe_trail = data.get("PE_Trailing")
    if raw_pe_trail is not None:
        trail_num = _finite_float(raw_pe_trail)
        if trail_num is None or trail_num <= 0:
            data["PE_Trailing"] = None
            _mark_quality(data, "PE_Trailing", "yfinance:SPY/IVV/VOO", "INVALID", "valor de PER trailing inválido", captured_at=captured_at)

    return data


def _validate_forward_pe(data: Dict[str, Any], *, today: date, captured_at: str) -> None:
    pe_q = _quality_record(data, "PE_Forward")
    source = str(data.get("PE_Forward_Source") or pe_q.get("source") or "desconocida")
    stamp = pe_q.get("captured_at") or captured_at
    raw_pe = data.get("PE_Forward")
    if raw_pe is None:
        for key in PE_FORWARD_FIELDS[1:]:
            data[key] = None
        return

    raw_date = data.get("PE_Forward_Date")
    if source.lower().startswith("yfinance") or str(pe_q.get("source", "")).lower().startswith("yfinance"):
        # Yahoo.info no proporciona la sesión del PER: las fechas en cachés
        # antiguas para esta fuente eran fechas de descarga.
        raw_date = None
    obs = parse_observation_date(raw_date)
    pe = _finite_float(raw_pe)
    if pe is None or pe <= 0 or str(pe_q.get("status", "")).upper() in {"INVALID", "DISCONTINUED"} or (
        raw_date not in (None, "") and (obs is None or obs > today)
    ):
        for key in PE_FORWARD_FIELDS:
            data[key] = None
        _mark_quality(data, "PE_Forward", source, "INVALID", "valor o fecha de observación inválidos", captured_at=stamp)
        _mark_quality(data, "PE_Forward_Percentile", source, "INVALID", "lectura de PER inválida", captured_at=stamp)
        return

    data["PE_Forward"] = pe
    data["PE_Forward_Date"] = obs.isoformat() if obs else None
    if obs is None:
        status, detail = "UNKNOWN", "fecha de observación sin confirmar; solo referencia"
    else:
        days = (today - obs).days
        status = "STALE" if days > PE_FORWARD_MAX_AGE_DAYS else "OK"
        detail = f"observación {obs.isoformat()} ({days} d)"
        if status == "STALE":
            detail += f"; supera {PE_FORWARD_MAX_AGE_DAYS} d, solo referencia"
    _mark_quality(data, "PE_Forward", source, status, detail, captured_at=stamp, as_of=data["PE_Forward_Date"])

    raw_percentile = data.get("PE_Forward_Percentile")
    if raw_percentile is None:
        return
    pct = _finite_float(raw_percentile)
    pct_q = _quality_record(data, "PE_Forward_Percentile")
    pct_source = str(pct_q.get("source") or source)
    pct_as_of = pct_q.get("as_of")
    if (
        obs is None or pct is None or not 0 <= pct <= 100
        or not source.lower().startswith("siblis") or not pct_source.lower().startswith("siblis")
        or (pct_as_of is not None and parse_observation_date(pct_as_of) != obs)
        or str(pct_q.get("status", "")).upper() in {"INVALID", "DISCONTINUED"}
    ):
        data["PE_Forward_Percentile"] = None
        _mark_quality(
            data, "PE_Forward_Percentile", pct_source, "INVALID",
            "percentil descartado: valor fuera de rango o lectura sin fuente/fecha común", captured_at=stamp,
        )
    else:
        data["PE_Forward_Percentile"] = pct
        _mark_quality(
            data, "PE_Forward_Percentile", source, status, detail, captured_at=stamp, as_of=obs.isoformat()
        )


def _fetch_fred_series(series_id: str, limit: int = 12) -> list | None:
    """
    Descarga una serie temporal de FRED (Federal Reserve Economic Data).

    Args:
        series_id: Identificador de la serie (ej. "M2SL", "CPIAUCSL").
        limit: Número de observaciones más recientes a devolver.

    Returns:
        Lista de dicts con 'date' y 'value', o None si falla.
    """
    if not FRED_API_KEY:
        return None

    url = "https://api.stlouisfed.org/fred/series/observations"
    params = {
        "series_id": series_id,
        "api_key": FRED_API_KEY,
        "file_type": "json",
        "sort_order": "desc",
        "limit": limit,
    }

    try:
        resp = requests.get(url, params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        observations = data.get("observations", [])
        return [
            {"date": obs["date"], "value": float(obs["value"])}
            for obs in observations
            if obs.get("value") not in (None, ".", "")
        ]
    except Exception as e:
        logging.warning(f"Error al obtener serie FRED '{series_id}': {e}")
        return None


def _fetch_sp500_pe_job(output_path: str) -> None:
    result = {"PE_Trailing": None, "PE_Forward": None}
    for ticker_sym in ["SPY", "IVV", "VOO"]:
        try:
            info = yf.Ticker(ticker_sym).info
            if result["PE_Trailing"] is None and info.get("trailingPE"):
                result["PE_Trailing"] = float(info["trailingPE"])
            if result["PE_Forward"] is None and info.get("forwardPE"):
                result["PE_Forward"] = float(info["forwardPE"])
            if result["PE_Trailing"] is not None and result["PE_Forward"] is not None:
                break
        except Exception as exc:
            logging.warning(f"Error al obtener PER de {ticker_sym}: {exc}")
    Path(output_path).write_text(json.dumps(result), encoding="utf-8")


def _fetch_sp500_pe() -> Dict[str, float | None]:
    """
    Obtiene el PER (trailing y forward) del S&P 500.

    Prueba SPY primero, y si falta algún dato, usa IVV o VOO como fallback
    (todos son ETFs que replican el S&P 500 de diferentes gestoras).
    yfinance.info no tiene timeout: se ejecuta en un proceso matable.
    """
    empty = {"PE_Trailing": None, "PE_Forward": None}
    handle = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
    output_path = handle.name
    handle.close()
    try:
        rc = _run_isolated(
            "from data_ingestion import _fetch_sp500_pe_job; "
            f"_fetch_sp500_pe_job({output_path!r})",
            timeout=12,
        )
        if rc != 0 or not Path(output_path).exists() or Path(output_path).stat().st_size == 0:
            if rc == -9:
                logging.warning("PER de yfinance superó 12s; se mantiene la caché local si existe.")
            return empty
        raw = json.loads(Path(output_path).read_text(encoding="utf-8"))
        pe_trail = _finite_float(raw.get("PE_Trailing"))
        pe_fwd = _finite_float(raw.get("PE_Forward"))
        return {
            "PE_Trailing": pe_trail if pe_trail is not None and pe_trail > 0 else None,
            "PE_Forward": pe_fwd if pe_fwd is not None and pe_fwd > 0 else None,
        }
    except Exception as exc:
        logging.warning(f"Fallo al obtener PER: {exc}")
        return empty
    finally:
        try:
            Path(output_path).unlink(missing_ok=True)
        except Exception:
            pass


def _fetch_siblis_forward_pe(*, today: date | None = None) -> Dict[str, Any]:
    """
    Obtiene PER forward desde Siblis Research Free API y calcula percentil histórico.
    """
    result: Dict[str, Any] = {
        "PE_Forward": None,
        "PE_Forward_Date": None,
        "PE_Forward_Source": None,
        "PE_Forward_Percentile": None,
        "age_days": None,
        "status": "MISSING",
        "detail": "",
    }
    url = "https://siblisresearch.supabase.co/functions/v1/free-data-api/v1/USA/pe-forward"

    try:
        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
        payload = resp.json()
        rows = payload.get("data", []) if isinstance(payload, dict) else []
        return _parse_siblis_forward_pe_rows(rows, today=today)
    except Exception as e:
        logging.warning(f"Error al obtener PER forward desde Siblis: {e}")
        result["status"] = "ERROR"
        result["detail"] = str(e)

    return result


def _fetch_latest_fred_value(series_id: str) -> float | None:
    observations = _fetch_fred_series(series_id, limit=5)
    if not observations:
        return None
    return observations[0]["value"]


def _monthly_level_changes(observations: list | None) -> Dict[str, Any]:
    """Nivel y variaciones MoM/YoY de una serie mensual descendente."""
    if not observations:
        return {"latest": None, "mom_pct": None, "three_month_annualized_pct": None, "yoy_pct": None, "as_of": None}
    latest = observations[0]
    latest_value = latest.get("value")
    if not isinstance(latest_value, (int, float)):
        return {"latest": None, "mom_pct": None, "three_month_annualized_pct": None, "yoy_pct": None, "as_of": latest.get("date")}
    previous = observations[1].get("value") if len(observations) >= 2 else None
    mom = None
    if isinstance(previous, (int, float)) and previous != 0:
        mom = round((latest_value / previous - 1) * 100, 3)
    three_month_annualized = None
    three_months_ago = observations[3].get("value") if len(observations) >= 4 else None
    if isinstance(three_months_ago, (int, float)) and three_months_ago > 0 and latest_value > 0:
        three_month_annualized = round(((latest_value / three_months_ago) ** 4 - 1) * 100, 3)
    yoy = None
    try:
        latest_dt = datetime.strptime(str(latest.get("date")), "%Y-%m-%d")
        target = latest_dt.replace(year=latest_dt.year - 1)
        year_ago = _find_obs_near_date(observations, target.strftime("%Y-%m-%d"))
        if isinstance(year_ago, (int, float)) and year_ago != 0:
            yoy = round((latest_value / year_ago - 1) * 100, 3)
    except (TypeError, ValueError):
        pass
    return {
        "latest": float(latest_value),
        "mom_pct": mom,
        "three_month_annualized_pct": three_month_annualized,
        "yoy_pct": yoy,
        "as_of": latest.get("date"),
    }


def _latest_period_change(observations: list | None, *, days: int = 30) -> Dict[str, Any]:
    """Último nivel y cambio frente a la observación disponible previa al corte."""
    if not observations:
        return {"latest": None, "change": None, "as_of": None}
    latest = observations[0]
    value = latest.get("value")
    if not isinstance(value, (int, float)):
        return {"latest": None, "change": None, "as_of": latest.get("date")}
    prior = None
    try:
        latest_dt = datetime.strptime(str(latest.get("date")), "%Y-%m-%d")
        target = latest_dt - timedelta(days=days)
        prior = _find_obs_near_date(observations, target.strftime("%Y-%m-%d"))
    except (TypeError, ValueError):
        pass
    return {
        "latest": float(value),
        "change": round(float(value) - float(prior), 3) if isinstance(prior, (int, float)) else None,
        "as_of": latest.get("date"),
    }


# ─────────────────────────────────────────────────────────────
# Función principal
# ─────────────────────────────────────────────────────────────

def fetch_market_data(
    *,
    refresh: bool = False,
    manual: bool = False,
    now: datetime | None = None,
    calendar: USEquityCalendar | None = None,
) -> Dict[str, Any]:
    """
    Descarga todos los datos del mercado disponibles.

    Con refresh=False (apertura de la app) se sirve la caché local si está
    completa, aunque esté caducada. Con refresh=True y manual=False (refresco
    automático o programado) se omite la descarga de renta variable EE. UU. si
    el mercado está cerrado y la sesión esperada ya está capturada; divisas y
    oro no heredan el calendario estadounidense. Con manual=True el refresco
    explícito siempre permanece disponible.

    Variables extraídas:
    - VIX: actual + medias móviles (5, 10, 20 días).
    - US10Y: rentabilidad bono a 10 años.
    - Correlación: media de 5 ETFs sectoriales.
    - PER: trailing y forward del S&P 500 (vía SPY).
    - M2: masa monetaria M2 de EE.UU. (vía FRED, opcional).
    - IPC: índice de precios al consumidor (vía FRED, opcional).
    - Assets: tendencia, momentum y volatilidad de SPY, QQQ, TLT, GLD y UUP.
    - Forex: métricas de EUR/USD (spot, tendencia, momentum y volatilidad).
    """
    from fred_reference import daily_reference

    us10y_fred_obs = None
    now_utc = to_utc(now)
    captured_at = now_utc.isoformat(timespec="seconds")
    market_received_at = now_utc
    market_captured_at = captured_at
    enter_phase("market")
    market_ttl = effective_fast_market_ttl_seconds()

    cache = _load_market_cache()
    fast_cache = _load_tier_cache(FAST_MARKET_CACHE_FILE)
    slow_cache = _load_tier_cache(SLOW_MACRO_CACHE_FILE)
    rotation_cache = _load_tier_cache(ROTATION_MARKET_CACHE_FILE)
    have_fast = _fast_cache_complete(fast_cache)
    fast_state = _evaluate_market_cache_state(
        fast_cache,
        ttl_seconds=market_ttl,
        now=now_utc,
        calendar=calendar,
    )
    use_fast_cache = have_fast and fast_state["status"] == "OK"
    us_equity_closed_and_current = (
        have_fast
        and not fast_state["market_open"]
        and fast_state["status"] == "OK"
        and bool(fast_state.get("session_complete"))
    )
    use_slow_cache = _slow_cache_usable(slow_cache)
    use_rotation_cache = _rotation_cache_usable(rotation_cache)
    rotation_cache_updated = False
    data: Dict[str, Any] = {
        "VIX": None,
        "VIX_MA5": None,
        "VIX_MA10": None,
        "VIX_MA20": None,
        "US10Y": None,
        "Correlation_Proxy": None,
        "PE_Trailing": None,
        "PE_Forward": None,
        "PE_Forward_Date": None,
        "PE_Forward_Source": None,
        "PE_Forward_Percentile": None,
        "US2Y": None,
        "Yield_Curve_Spread": None,
        "China_M2_YoY_Pct": None,
        "M2_Latest": None,
        "M2_Previous": None,
        "M2_Change_Pct": None,
        "CPI_Latest": None,
        "CPI_MoM_Pct": None,
        "CPI_3M_Annualized_Pct": None,
        "CPI_YoY_Pct": None,
        "Core_CPI_Latest": None,
        "Core_CPI_MoM_Pct": None,
        "Core_CPI_3M_Annualized_Pct": None,
        "Core_CPI_YoY_Pct": None,
        "PCE_Latest": None,
        "PCE_MoM_Pct": None,
        "PCE_3M_Annualized_Pct": None,
        "PCE_YoY_Pct": None,
        "Core_PCE_Latest": None,
        "Core_PCE_MoM_Pct": None,
        "Core_PCE_3M_Annualized_Pct": None,
        "Core_PCE_YoY_Pct": None,
        "Energy_CPI_Latest": None,
        "Energy_CPI_MoM_Pct": None,
        "Energy_CPI_YoY_Pct": None,
        "Real_Yield_10Y_Pct": None,
        "Real_Yield_10Y_1M_Change_Pp": None,
        "Breakeven_10Y_Pct": None,
        "Breakeven_10Y_1M_Change_Pp": None,
        "WTI_Price": None,
        "WTI_1M_Change_Pct": None,
        "Unemployment_Rate_Pct": None,
        "Unemployment_1M_Change_Pp": None,
        "Payrolls_Level_Thousands": None,
        "Payrolls_1M_Change_Thousands": None,
        "Industrial_Production_MoM_Pct": None,
        "M2_AsOf": None,
        "CPI_AsOf": None,
        "Core_CPI_AsOf": None,
        "PCE_AsOf": None,
        "Core_PCE_AsOf": None,
        "Energy_CPI_AsOf": None,
        "Real_Yield_10Y_AsOf": None,
        "Breakeven_10Y_AsOf": None,
        "WTI_AsOf": None,
        "Unemployment_AsOf": None,
        "Payrolls_AsOf": None,
        "Industrial_Production_AsOf": None,
        "China_M2_AsOf": None,
        "US2Y_AsOf": None,
        "Yield_Curve_AsOf": None,
        "GoldCFTC": {},
        "GoldOfficialDemand": {},
        "GoldETFHoldings": {},
        "GLD_Holdings_AsOf": None,
        "GLD_Holdings_ReleaseAt": None,
        "CFTC_AsOf": None,
        "CFTC_ReleaseAt": None,
        "CFTC_MM_Net_Contracts": None,
        "CFTC_MM_Net_Pct_OI": None,
        "CFTC_MM_Weekly_Change_Contracts": None,
        "CFTC_MM_4W_Change_Contracts": None,
        "CFTC_MM_4W_Change_Pct_OI": None,
        "CFTC_MM_Percentile_3Y": None,
        "CFTC_MM_ZScore_3Y": None,
        "CFTC_Price_Positioning_Divergence": None,
        "CFTC_Concentration_4_Long_Pct": None,
        "CFTC_Concentration_4_Short_Pct": None,
        "CFTC_Concentration_8_Long_Pct": None,
        "CFTC_Concentration_8_Short_Pct": None,
        "CrossPrices": {},
        "Market_AsOf": None,
        "Market_CapturedAt": None,
        "Series_AsOf": {},
        "Series_CapturedAt": {},
        "Series_ObservedAt": {},
        "RotationCompanies_CapturedAt": {},
        "RotationCompanies_AsOf": {},
        "failed_tickers": {},
        "DataQuality": {},
        "Assets": {
            ticker: {
                "price": None,
                "ma20": None,
                "ma50": None,
                "ma200": None,
                "momentum_1m": None,
                "momentum_3m": None,
                "volatility_20d": None,
            }
            for ticker in DECISION_ASSETS
        },
        "RotationAssets": {
            ticker: {
                "price": None,
                "ma20": None,
                "ma50": None,
                "ma200": None,
                "momentum_1m": None,
                "momentum_3m": None,
                "volatility_20d": None,
            }
            for ticker in ROTATION_ASSETS
        },
        "RotationCompanies": {
            ticker: {
                "price": None,
                "ma20": None,
                "ma50": None,
                "ma200": None,
                "momentum_1m": None,
                "momentum_3m": None,
                "volatility_20d": None,
            }
            for ticker in sorted(set(ROTATION_COMPANY_TICKERS.values()))
        },
        "Forex": {
            pair: {
                "price": None,
                "ma20": None,
                "ma50": None,
                "ma200": None,
                "momentum_1m": None,
                "momentum_3m": None,
                "volatility_20d": None,
            }
            for pair in FOREX_TICKERS
        },
        "GlobalMarkets": {
            region: {
                "price": None,
                "ma20": None,
                "ma50": None,
                "ma200": None,
                "momentum_1m": None,
                "momentum_3m": None,
                "volatility_20d": None,
            }
            for region in GLOBAL_MARKET_TICKERS
        },
        "PriceSparklines": {},
    }

    global_tickers = list(GLOBAL_MARKET_TICKERS.values())
    have_rotation = _rotation_cache_present(rotation_cache)
    rotation_complete = _rotation_cache_complete(rotation_cache)
    have_slow = _slow_cache_complete(slow_cache)
    us_equity_live = False
    non_us_live = False

    # ─── 1. Datos de yfinance (VIX, US10Y, ETFs, PER) ───
    if have_fast:
        logging.info(
            "Usando cache de mercado (%s)...",
            "fresca" if use_fast_cache else "caducada",
        )
        _apply_fast_cache(
            data,
            fast_cache,
            now=now_utc,
            ttl_seconds=market_ttl,
            calendar=calendar,
        )

    fast_schema_outdated = (
        have_fast and (fast_cache or {}).get("schema_version") != CACHE_SCHEMA_VERSION
    )
    us_equity_tickers = sorted(US_EQUITY_MARKET_TICKERS)
    non_us_tickers = sorted(set(
        ["^TNX", "USDEUR=X", "GC=F"]
        + [ticker for ticker in DECISION_ASSETS if ticker not in US_EQUITY_SESSION_ASSETS]
        + list(FOREX_TICKERS.values())
        + global_tickers
    ))
    if manual or not have_fast or fast_schema_outdated:
        download_us_equities = True
        download_non_us = True
    elif refresh:
        download_us_equities = not us_equity_closed_and_current
        download_non_us = True
    else:
        download_us_equities = False
        download_non_us = False

    requested_tickers: set[str] = set()
    if download_us_equities:
        requested_tickers.update(us_equity_tickers)
    if download_non_us:
        requested_tickers.update(non_us_tickers)

    def _record_live_quality(
        q_key: str,
        source: str,
        *,
        present: bool,
        as_of: str | None,
        observed_at: str | None = None,
    ) -> None:
        data["Series_AsOf"][q_key] = as_of
        data["Series_CapturedAt"][q_key] = market_captured_at
        data["Series_ObservedAt"][q_key] = observed_at
        if not present:
            _mark_quality(data, q_key, source, "MISSING", captured_at=market_captured_at, as_of=as_of)
            return
        if _is_us_equity_quality_key(q_key):
            ev = evaluate_us_equity_freshness(
                as_of=as_of,
                observed_at=observed_at,
                captured_at=market_received_at,
                age_seconds=0.0,
                ttl_seconds=market_ttl,
                now=market_received_at,
                calendar=calendar,
                present=True,
            )
        else:
            ev = evaluate_ttl_series_freshness(
                as_of=as_of,
                captured_at=market_received_at,
                age_seconds=0.0,
                ttl_seconds=market_ttl,
                now=market_received_at,
                present=True,
            )
        detail = "" if ev["status"] == "OK" else ev["reason"]
        _mark_quality(
            data,
            q_key,
            source,
            ev["status"],
            detail,
            captured_at=market_captured_at,
            as_of=ev.get("as_of"),
        )

    market_attempt = SourceAttempt("market")
    live_prices = 0
    if requested_tickers:
        tickers = sorted(requested_tickers)
        logging.info("Descargando datos de mercado (yfinance, 2 años)...")
        df = _yf_download(tickers)
        market_received_at = to_utc(now)
        market_captured_at = market_received_at.isoformat(timespec="seconds")
        if df is not None and not df.empty and "Close" in df.columns:
            df_close = df["Close"]
            live_prices = sum(ticker in df_close and df_close[ticker].notna().any() for ticker in tickers)
            vix_live = False
            spy_live = False
            non_us_fetched = False

            # VIX
            if "^VIX" in requested_tickers and "^VIX" in df_close.columns:
                vix_s = df_close["^VIX"].dropna()
                if not vix_s.empty:
                    vix_live = True
                    vix_as_of = _series_last_date(df_close, "^VIX")
                    vix_observed_at = _series_last_observed_at(df_close, "^VIX")
                    data["VIX"] = float(vix_s.iloc[-1])
                    _record_live_quality("VIX", "yfinance:^VIX", present=True, as_of=vix_as_of, observed_at=vix_observed_at)
                    if len(vix_s) >= 5:
                        data["VIX_MA5"] = float(vix_s.tail(5).mean())
                        _record_live_quality("VIX_MA5", "yfinance:^VIX", present=True, as_of=vix_as_of, observed_at=vix_observed_at)
                    if len(vix_s) >= 10:
                        data["VIX_MA10"] = float(vix_s.tail(10).mean())
                        _record_live_quality("VIX_MA10", "yfinance:^VIX", present=True, as_of=vix_as_of, observed_at=vix_observed_at)
                    if len(vix_s) >= 20:
                        data["VIX_MA20"] = float(vix_s.tail(20).mean())
                        _record_live_quality("VIX_MA20", "yfinance:^VIX", present=True, as_of=vix_as_of, observed_at=vix_observed_at)

            # US10Y
            if "^TNX" in requested_tickers and "^TNX" in df_close.columns:
                tnx_s = df_close["^TNX"].dropna()
                if not tnx_s.empty:
                    non_us_fetched = True
                    tnx_as_of = _series_last_date(df_close, "^TNX")
                    data["US10Y"] = float(tnx_s.iloc[-1])
                    _record_live_quality("US10Y", "yfinance:^TNX", present=True, as_of=tnx_as_of)

            # Correlación sectorial
            if download_us_equities:
                data["Correlation_Proxy"] = _calculate_sector_correlation(df_close, SECTOR_ETFS)
                if data["Correlation_Proxy"] is not None:
                    corr_as_of = _correlation_last_date(df_close, SECTOR_ETFS)
                    _record_live_quality(
                        "Correlation_Proxy",
                        "yfinance:sector_etfs",
                        present=True,
                        as_of=corr_as_of,
                    )

            # Métricas por activo para la decisión final (solo los solicitados)
            for ticker in DECISION_ASSETS:
                if ticker not in requested_tickers:
                    continue
                metrics = _calculate_asset_metrics(df_close, ticker)
                data["Assets"][ticker] = metrics
                has_price = metrics.get("price") is not None
                if ticker == "SPY" and has_price:
                    spy_live = True
                if ticker not in US_EQUITY_SESSION_ASSETS and has_price:
                    non_us_fetched = True
                _record_live_quality(
                    f"Assets.{ticker}",
                    f"yfinance:{ticker}",
                    present=has_price,
                    as_of=_series_last_date(df_close, ticker),
                    observed_at=_series_last_observed_at(df_close, ticker),
                )

            for ticker in ROTATION_ASSETS:
                if ticker not in requested_tickers:
                    continue
                metrics = _calculate_asset_metrics(df_close, ticker)
                data["RotationAssets"][ticker] = metrics
                _record_live_quality(
                    f"RotationAssets.{ticker}",
                    f"yfinance:{ticker}",
                    present=metrics.get("price") is not None,
                    as_of=_series_last_date(df_close, ticker),
                    observed_at=_series_last_observed_at(df_close, ticker),
                )

            for pair, ticker in FOREX_TICKERS.items():
                if ticker not in requested_tickers:
                    continue
                metrics = _calculate_asset_metrics(df_close, ticker)
                data["Forex"][pair] = metrics
                has_price = metrics.get("price") is not None
                if has_price:
                    non_us_fetched = True
                _record_live_quality(
                    f"Forex.{pair}",
                    f"yfinance:{ticker}",
                    present=has_price,
                    as_of=_series_last_date(df_close, ticker),
                )

            for region, ticker in GLOBAL_MARKET_TICKERS.items():
                if ticker not in requested_tickers:
                    continue
                metrics = _calculate_asset_metrics(df_close, ticker)
                data["GlobalMarkets"][region] = metrics
                has_price = metrics.get("price") is not None
                if has_price:
                    non_us_fetched = True
                _record_live_quality(
                    f"GlobalMarkets.{region}",
                    f"yfinance:{ticker}",
                    present=has_price,
                    as_of=_series_last_date(df_close, ticker),
                )

            spark_tickers = sorted(requested_tickers & _sparkline_universe())
            if spark_tickers:
                sparklines = _build_sparklines(df_close, tickers=spark_tickers)
                ohlc_charts = _build_ohlc_sparklines(df, df_close, tickers=spark_tickers)
                if ohlc_charts:
                    sparklines = {**(sparklines or {}), **ohlc_charts}
                if sparklines:
                    data["PriceSparklines"] = {**(data.get("PriceSparklines") or {}), **sparklines}

            cross_updates = dict(data.get("CrossPrices") or {})
            if "IVV" in requested_tickers:
                ivv_px = _close_last(df_close, "IVV")
                if ivv_px is not None:
                    cross_updates["IVV"] = ivv_px
            if "USDEUR=X" in requested_tickers:
                usdeur_px = _close_last(df_close, "USDEUR=X")
                if usdeur_px is not None:
                    cross_updates["USDEUR"] = usdeur_px
            data["CrossPrices"] = cross_updates

            if download_us_equities and vix_live and spy_live:
                us_equity_live = True
                data["Market_CapturedAt"] = market_captured_at
            if download_non_us and non_us_fetched:
                non_us_live = True
            logging.info("Datos de yfinance extraídos.")
        elif not _fast_cache_complete(fast_cache):
            for key in ["VIX", "US10Y", "Correlation_Proxy", "Assets", "Forex"]:
                _mark_quality(data, key, "yfinance", "ERROR", "sin respuesta a tiempo")

    market_live = us_equity_live or non_us_live
    if requested_tickers:
        market_attempt.coverage(int(live_prices), len(requested_tickers))
    else:
        market_attempt.finish("cached" if have_fast else "skipped", len(data.get("Assets") or {}),
                              cached=(fast_cache or {}).get("captured_at"))

    enter_phase("companies")
    # ─── 1b. Detalle de empresas de rotación (caché independiente) ───
    # Estas empresas alimentan la vista detallada, pero no deben bloquear ni
    # encarecer la actualización del snapshot principal.
    company_tickers = sorted(set(ROTATION_COMPANY_TICKERS.values()))
    if have_rotation:
        logging.info(
            "Usando cache de empresas de rotación (%s)...",
            "fresca" if use_rotation_cache else "caducada",
        )
        _apply_rotation_cache(data, rotation_cache, now=now_utc)

    failed_tickers = data.setdefault("failed_tickers", {})
    eligible_company_tickers = [
        ticker for ticker in company_tickers
        if not _is_ticker_in_cooldown(failed_tickers, ticker, now=now_utc)
    ]

    def _company_is_fresh(ticker: str) -> bool:
        if (data["RotationCompanies"].get(ticker) or {}).get("price") is None:
            return False
        stamp = data["RotationCompanies_CapturedAt"].get(ticker)
        age = _timestamp_age_seconds(stamp, now_utc)
        if age is None and rotation_cache:
            raw_age = rotation_cache.get("_cache_age_seconds")
            age = float(raw_age) if isinstance(raw_age, (int, float)) else None
        return age is not None and age <= ROTATION_MARKET_CACHE_TTL_SECONDS

    fresh_eligible_count = sum(1 for ticker in eligible_company_tickers if _company_is_fresh(ticker))
    rotation_eligible_complete = (
        bool(eligible_company_tickers)
        and fresh_eligible_count / len(eligible_company_tickers) >= 0.90
    )
    if not refresh:
        company_download_tickers: list[str] = []
    elif manual or not use_rotation_cache or not rotation_eligible_complete:
        company_download_tickers = list(eligible_company_tickers)
    else:
        company_download_tickers = []

    company_attempt = SourceAttempt("companies")
    company_received_at = now_utc
    company_captured_at = captured_at
    succeeded_tickers: list[str] = []
    if company_download_tickers:
        logging.info(
            "Descargando detalle de %s empresas de rotación (yfinance, 2 años)...",
            len(company_download_tickers),
        )
        company_df = _yf_download_batches(company_download_tickers)
        company_received_at = to_utc(now)
        company_captured_at = company_received_at.isoformat(timespec="seconds")
        company_close = _extract_close_frame(company_df, company_download_tickers)
        if company_close is not None and not company_close.empty:
            fresh_company_metrics = {
                ticker: _calculate_asset_metrics(company_close, ticker)
                for ticker in company_download_tickers
            }
            # No reemplazar un precio más reciente por una respuesta histórica
            # ni heredar la fecha de otra cotización si falta el índice.
            for ticker, metrics in fresh_company_metrics.items():
                if metrics.get("price") is None:
                    continue
                as_of = _series_last_date(company_close, ticker)
                prior = data["RotationCompanies_AsOf"].get(ticker)
                if not as_of or as_of > company_received_at.date().isoformat() or (prior and as_of < prior):
                    metrics["price"] = None
            succeeded_tickers = [
                ticker for ticker, metrics in fresh_company_metrics.items()
                if metrics.get("price") is not None
            ]
            if succeeded_tickers:
                # Solo penalizar fallos en lotes que sí devolvieron algún precio válido;
                # una caída del proveedor o timeout de lote no penaliza a sus símbolos (#1).
                if "successful_batch_tickers" in company_df.attrs:
                    penalizable_tickers = set(company_df.attrs["successful_batch_tickers"])
                else:
                    penalizable_tickers = set(company_download_tickers)

                for ticker in company_download_tickers:
                    metrics = fresh_company_metrics[ticker]
                    if metrics.get("price") is not None:
                        data["RotationCompanies"][ticker] = metrics
                        data["RotationCompanies_CapturedAt"][ticker] = company_captured_at
                        ticker_as_of = _series_last_date(company_close, ticker)
                        if ticker_as_of:
                            data["RotationCompanies_AsOf"][ticker] = ticker_as_of
                        failed_tickers.pop(ticker, None)
                        _mark_quality(
                            data,
                            f"RotationCompanies.{ticker}",
                            f"yfinance:{ticker}",
                            "OK",
                            captured_at=company_captured_at,
                            as_of=ticker_as_of,
                        )
                    else:
                        # Conservar último precio y fecha real: el éxito de otro lote nunca rejuvenece este símbolo.
                        if ticker in penalizable_tickers:
                            prev = failed_tickers.get(ticker) if isinstance(failed_tickers.get(ticker), dict) else {}
                            prev_count = (
                                prev.get("count")
                                if isinstance(prev.get("count"), int) and not isinstance(prev.get("count"), bool)
                                else 0
                            )
                            failed_tickers[ticker] = {
                                "count": prev_count + 1,
                                "last_attempt": company_captured_at,
                            }
                        prev_price = (data["RotationCompanies"].get(ticker) or {}).get("price")
                        if prev_price is not None:
                            real_stamp = data["RotationCompanies_CapturedAt"].get(ticker)
                            real_as_of = data["RotationCompanies_AsOf"].get(ticker)
                            real_age = _timestamp_age_seconds(real_stamp, now_utc)
                            if real_age is None and rotation_cache:
                                raw_age = rotation_cache.get("_cache_age_seconds")
                                real_age = float(raw_age) if isinstance(raw_age, (int, float)) else None
                            real_status = (
                                "OK"
                                if (real_age is not None and real_age <= ROTATION_MARKET_CACHE_TTL_SECONDS)
                                else "STALE"
                            )
                            _mark_quality(
                                data,
                                f"RotationCompanies.{ticker}",
                                f"yfinance:{ticker}",
                                real_status,
                                "último precio conservado tras fallo en descarga",
                                captured_at=real_stamp,
                                as_of=real_as_of,
                            )
                        else:
                            _mark_quality(
                                data,
                                f"RotationCompanies.{ticker}",
                                f"yfinance:{ticker}",
                                "MISSING",
                                "sin respuesta del proveedor",
                            )

                rotation_cache_updated = True
                company_sparks = _build_sparklines(company_close, tickers=succeeded_tickers)
                company_ohlc = _build_ohlc_sparklines(
                    company_df, company_close, tickers=succeeded_tickers
                )
                merged = {**(company_sparks or {}), **(company_ohlc or {})}
                if merged:
                    data["PriceSparklines"] = {**(data.get("PriceSparklines") or {}), **merged}
            elif not _rotation_cache_complete(rotation_cache):
                _mark_quality(data, "RotationCompanies", "yfinance:companies", "MISSING", "sin respuesta a tiempo")
        elif not _rotation_cache_complete(rotation_cache):
            _mark_quality(data, "RotationCompanies", "yfinance:companies", "MISSING", "sin respuesta a tiempo")

    if company_download_tickers:
        company_attempt.coverage(len(succeeded_tickers), len(company_download_tickers))
    else:
        company_attempt.finish("cached" if have_rotation else "skipped", len(data.get("RotationCompanies") or {}),
                               cached=(rotation_cache or {}).get("captured_at"))

    if have_rotation or company_download_tickers:
        for ticker in company_tickers:
            q_key = f"RotationCompanies.{ticker}"
            if (data["RotationCompanies"].get(ticker) or {}).get("price") is None and q_key not in data["DataQuality"]:
                _mark_quality(data, q_key, "yfinance:companies", "MISSING", "sin datos")

    enter_phase("pe")
    # ─── 2. PER del S&P 500 / Large Cap USA ───
    if have_slow:
        logging.info(
            "Usando cache lenta de macro (%s)...",
            "fresca" if use_slow_cache else "caducada",
        )
        _apply_tier_cache(data, slow_cache, SLOW_CACHE_KEYS, stale=not use_slow_cache)

    # PER/FRED no cambian en cada auto-refresh. Si la caché macro sigue vigente,
    # no se vuelve a consultar: yfinance.info se queda colgado minutos.
    slow_schema_outdated = (
        have_slow
        and (slow_cache or {}).get("schema_version") != CACHE_SCHEMA_VERSION
    )
    # Tras una ampliación del contrato macro se hace una migración pública
    # automática una sola vez. La caché antigua continúa disponible como
    # fallback si FRED o una fuente secundaria no responden.
    macro_live = not use_slow_cache and (refresh or not have_slow or slow_schema_outdated)
    if not macro_live:
        for name, keys in (("pe", ("PE_Trailing", "PE_Forward")),
                           ("fred", ("US2Y", "M2_Latest", "CPI_Latest", "China_M2_YoY_Pct")),
                           ("cftc", ("CFTC_MM_Net_Contracts",)), ("gld", ("GLD_Holdings_Tonnes",)),
                           ("reserves", ("GoldOfficialDemand",))):
            count = sum(data.get(key) is not None for key in keys)
            SourceAttempt(name).finish("cached" if count else "skipped", count,
                                       cached=(slow_cache or {}).get("captured_at") if count else None)
    if macro_live:
        pe_attempt = SourceAttempt("pe")
        ref_today = now_utc.date()
        # Reloj fijo en ejecuciones históricas; en vivo, capturar tras la respuesta.
        pe_clock_override = now_utc.isoformat(timespec="seconds") if now is not None else None
        try:
            logging.info("Obteniendo PER del S&P 500 (SPY)...")
            pe_data = _fetch_sp500_pe()
            pe_trail = _finite_float(pe_data.get("PE_Trailing"))
            pe_fwd = _finite_float(pe_data.get("PE_Forward"))
            data["PE_Trailing"] = pe_trail if pe_trail is not None and pe_trail > 0 else None
            _mark_quality(
                data, "PE_Trailing", YAHOO_FORWARD_PE_SOURCE,
                "OK" if data["PE_Trailing"] is not None else "MISSING",
            )
            if pe_fwd is not None and pe_fwd > 0:
                cached_pe_date = parse_observation_date(data.get("PE_Forward_Date"))
                cached_pe_is_dated = (
                    str(data.get("PE_Forward_Source") or "").lower().startswith("siblis")
                    and cached_pe_date is not None
                    and 0 <= (ref_today - cached_pe_date).days <= PE_FORWARD_MAX_AGE_DAYS
                    and (_finite_float(data.get("PE_Forward")) or 0) > 0
                    and str(_quality_record(data, "PE_Forward").get("status", "")).upper()
                    not in {"INVALID", "DISCONTINUED"}
                )
                if not cached_pe_is_dated:
                    data.update(PE_Forward=pe_fwd, PE_Forward_Date=None,
                                PE_Forward_Source=YAHOO_FORWARD_PE_SOURCE, PE_Forward_Percentile=None)
                    _mark_quality(
                        data, "PE_Forward", YAHOO_FORWARD_PE_SOURCE, "UNKNOWN",
                        "Yahoo no publica fecha de observación; solo referencia", captured_at=pe_clock_override,
                    )
                    _mark_quality(data, "PE_Forward_Percentile", YAHOO_FORWARD_PE_SOURCE, "MISSING")
        except Exception as e:
            logging.warning(f"Fallo al obtener PER: {e}")
            _mark_quality(data, "PE_Trailing", YAHOO_FORWARD_PE_SOURCE, "ERROR", str(e))

        try:
            logging.info("Obteniendo PER forward desde Siblis (USA Large Cap proxy)...")
            fwd_data = _fetch_siblis_forward_pe(today=ref_today) or {}
            fwd_status = str(fwd_data.get("status") or "MISSING").upper()
            fwd_detail = str(fwd_data.get("detail") or "")
            siblis_source = "Siblis:USA/pe-forward"
            if fwd_data.get("PE_Forward") is not None and (
                fwd_status == "OK" or data.get("PE_Forward") is None
            ):
                pe_captured_at = pe_clock_override or _now_utc_iso()
                for key in PE_FORWARD_FIELDS:
                    data[key] = fwd_data.get(key)
                data["PE_Forward_Source"] = data["PE_Forward_Source"] or "Siblis USA Large Cap proxy"
                for key in ("PE_Forward", "PE_Forward_Percentile"):
                    _mark_quality(
                        data, key, siblis_source, fwd_status if data[key] is not None else "MISSING", fwd_detail,
                        captured_at=pe_captured_at, as_of=data["PE_Forward_Date"] if data[key] is not None else None,
                    )
            elif data.get("PE_Forward") is None:
                _mark_quality(data, "PE_Forward", siblis_source, fwd_status, fwd_detail)
                _mark_quality(data, "PE_Forward_Percentile", siblis_source, fwd_status, fwd_detail)
        except Exception as e:
            logging.warning(f"Fallo al obtener PER forward alternativo: {e}")
            if data.get("PE_Forward") is None:
                _mark_quality(data, "PE_Forward", "Siblis:USA/pe-forward", "ERROR", str(e))

        pe_attempt.coverage(sum((data["DataQuality"].get(key) or {}).get("status") == "OK"
                                for key in ("PE_Forward", "PE_Trailing")), 2)
        enter_phase("fred")
        fred_attempt = SourceAttempt("fred")
        # ─── 2b. Tipos 2Y y curva de rendimiento (FRED DGS10 − DGS2, misma sesión; ^TNX solo intradía) ───
        if FRED_API_KEY:
            logging.info("Descargando tipos 10Y y 2Y desde FRED para la curva...")
            us10y_fred_obs = _fetch_fred_series("DGS10", limit=10)
            us2y_obs = _fetch_fred_series("DGS2", limit=10)
            us2y_clean, us2y_rejected = _sanitize_fred_observations(us2y_obs, today=ref_today)
            if us2y_clean:
                data["US2Y"] = us2y_clean[0]["value"]
                data["US2Y_AsOf"] = us2y_clean[0]["date"]
                _mark_quality(data, "US2Y", "FRED:DGS2", as_of=data["US2Y_AsOf"])
            elif us2y_rejected > 0:
                data["US2Y"] = None
                data["US2Y_AsOf"] = None
                _mark_quality(data, "US2Y", "FRED:DGS2", "INVALID", "observaciones futuras o inválidas en DGS2")
            else:
                data["US2Y"] = None
                data["US2Y_AsOf"] = None
                _mark_quality(data, "US2Y", "FRED:DGS2", "MISSING")

            curve = _compute_yield_curve_spread(us10y_fred_obs, us2y_obs, today=ref_today)
            data["Yield_Curve_Spread"] = curve["spread"]
            data["Yield_Curve_AsOf"] = curve["as_of"]
            _mark_quality(
                data,
                "Yield_Curve_Spread",
                "FRED:DGS10-DGS2",
                curve["status"],
                curve["detail"],
                as_of=curve["as_of"],
            )
        else:
            _mark_quality(data, "US2Y", "FRED:DGS2", "MISSING", "FRED_API_KEY no configurada")
            _mark_quality(data, "Yield_Curve_Spread", "FRED:DGS10-DGS2", "MISSING", "FRED_API_KEY no configurada")

        # ─── 3. FRED: Masa Monetaria M2 (liquidez) ───
        if FRED_API_KEY:
            logging.info("Descargando M2 (liquidez) desde FRED...")
            m2_raw = _fetch_fred_series("WM2NS", limit=14)
            m2_obs, m2_rejected = _sanitize_fred_observations(m2_raw, today=ref_today)
            if m2_obs and len(m2_obs) >= 2:
                data["M2_Latest"] = m2_obs[0]["value"]
                data["M2_Previous"] = m2_obs[-1]["value"]
                data["M2_AsOf"] = m2_obs[0]["date"]
                _mark_quality(data, "M2_Latest", "FRED:WM2NS", as_of=data["M2_AsOf"])
                _mark_quality(data, "M2_Previous", "FRED:WM2NS", as_of=m2_obs[-1]["date"])
                if data["M2_Previous"] > 0:
                    data["M2_Change_Pct"] = round(
                        ((data["M2_Latest"] - data["M2_Previous"]) / data["M2_Previous"]) * 100, 2
                    )
                    _mark_quality(data, "M2_Change_Pct", "FRED:WM2NS", as_of=data["M2_AsOf"])
            elif not m2_obs and m2_rejected > 0:
                data["M2_Latest"] = None
                data["M2_Previous"] = None
                data["M2_Change_Pct"] = None
                data["M2_AsOf"] = None
                _mark_quality(data, "M2_Change_Pct", "FRED:WM2NS", "INVALID", "observaciones futuras o inválidas en WM2NS")
            else:
                _mark_quality(data, "M2_Change_Pct", "FRED:WM2NS", "MISSING")
        else:
            logging.info("FRED_API_KEY no configurada. M2 desactivado.")
            _mark_quality(data, "M2_Change_Pct", "FRED:WM2NS", "MISSING", "FRED_API_KEY no configurada")

        # ─── 4. FRED: IPC / Inflación ───
        if FRED_API_KEY:
            logging.info("Descargando IPC (inflación) desde FRED...")
            cpi_raw = _fetch_fred_series("CPIAUCSL", limit=24)
            cpi_obs, cpi_rejected = _sanitize_fred_observations(cpi_raw, today=ref_today)
            if cpi_obs and len(cpi_obs) >= 2:
                cpi_changes = _monthly_level_changes(cpi_obs)
                data["CPI_Latest"] = cpi_changes["latest"]
                data["CPI_MoM_Pct"] = cpi_changes["mom_pct"]
                data["CPI_3M_Annualized_Pct"] = cpi_changes["three_month_annualized_pct"]
                data["CPI_AsOf"] = cpi_changes["as_of"]
                _mark_quality(data, "CPI_Latest", "FRED:CPIAUCSL", as_of=data["CPI_AsOf"])
                data["CPI_YoY_Pct"] = cpi_changes["yoy_pct"]
                for key in ("CPI_MoM_Pct", "CPI_3M_Annualized_Pct", "CPI_YoY_Pct"):
                    _mark_quality(
                        data, key, "FRED:CPIAUCSL",
                        "OK" if data.get(key) is not None else "MISSING",
                        as_of=data.get("CPI_AsOf"),
                    )
            elif not cpi_obs and cpi_rejected > 0:
                for key in ("CPI_Latest", "CPI_MoM_Pct", "CPI_3M_Annualized_Pct", "CPI_YoY_Pct", "CPI_AsOf"):
                    data[key] = None
                for key in ("CPI_MoM_Pct", "CPI_3M_Annualized_Pct", "CPI_YoY_Pct"):
                    _mark_quality(data, key, "FRED:CPIAUCSL", "INVALID", "observaciones futuras o inválidas en CPIAUCSL")
            else:
                _mark_quality(data, "CPI_MoM_Pct", "FRED:CPIAUCSL", "MISSING")
                _mark_quality(data, "CPI_3M_Annualized_Pct", "FRED:CPIAUCSL", "MISSING")
                _mark_quality(data, "CPI_YoY_Pct", "FRED:CPIAUCSL", "MISSING")
        else:
            logging.info("FRED_API_KEY no configurada. IPC desactivado.")
            _mark_quality(data, "CPI_MoM_Pct", "FRED:CPIAUCSL", "MISSING", "FRED_API_KEY no configurada")
            _mark_quality(data, "CPI_3M_Annualized_Pct", "FRED:CPIAUCSL", "MISSING", "FRED_API_KEY no configurada")
            _mark_quality(data, "CPI_YoY_Pct", "FRED:CPIAUCSL", "MISSING", "FRED_API_KEY no configurada")

        # ─── 4b. Factores públicos para la perspectiva mensual del oro ───
        if FRED_API_KEY:
            series_limits = {
                "CPILFESL": 24,
                "PCEPI": 24,
                "PCEPILFE": 24,
                "CPIENGSL": 24,
                "UNRATE": 24,
                "PAYEMS": 24,
                "INDPRO": 24,
                "DFII10": 48,
                "T10YIE": 48,
                "DCOILWTICO": 48,
            }
            logging.info("Descargando factores públicos de oro desde FRED...")
            with ThreadPoolExecutor(max_workers=5) as executor:
                futures = {
                    series_id: executor.submit(_fetch_fred_series, series_id, limit)
                    for series_id, limit in series_limits.items()
                }
                gold_series = {
                    series_id: _sanitize_fred_observations(future.result(), today=ref_today)[0]
                    for series_id, future in futures.items()
                }

            monthly_specs = (
                ("CPILFESL", "Core_CPI", "Core_CPI_AsOf"),
                ("PCEPI", "PCE", "PCE_AsOf"),
                ("PCEPILFE", "Core_PCE", "Core_PCE_AsOf"),
                ("CPIENGSL", "Energy_CPI", "Energy_CPI_AsOf"),
            )
            for series_id, prefix, as_of_key in monthly_specs:
                values = _monthly_level_changes(gold_series.get(series_id))
                data[f"{prefix}_Latest"] = values["latest"]
                data[f"{prefix}_MoM_Pct"] = values["mom_pct"]
                if prefix != "Energy_CPI":
                    data[f"{prefix}_3M_Annualized_Pct"] = values["three_month_annualized_pct"]
                data[f"{prefix}_YoY_Pct"] = values["yoy_pct"]
                data[as_of_key] = values["as_of"]
                suffixes = ("Latest", "MoM_Pct", "YoY_Pct") if prefix == "Energy_CPI" else ("Latest", "MoM_Pct", "3M_Annualized_Pct", "YoY_Pct")
                for suffix in suffixes:
                    key = f"{prefix}_{suffix}"
                    _mark_quality(
                        data, key, f"FRED:{series_id}",
                        "OK" if data.get(key) is not None else "MISSING",
                        as_of=values["as_of"],
                    )

            unemployment = _monthly_level_changes(gold_series.get("UNRATE"))
            data["Unemployment_Rate_Pct"] = unemployment["latest"]
            data["Unemployment_1M_Change_Pp"] = unemployment["mom_pct"]
            if len(gold_series.get("UNRATE") or []) >= 2:
                observations = gold_series["UNRATE"]
                data["Unemployment_1M_Change_Pp"] = round(
                    observations[0]["value"] - observations[1]["value"], 3
                )
            data["Unemployment_AsOf"] = unemployment["as_of"]

            payrolls = _monthly_level_changes(gold_series.get("PAYEMS"))
            data["Payrolls_Level_Thousands"] = payrolls["latest"]
            if len(gold_series.get("PAYEMS") or []) >= 2:
                observations = gold_series["PAYEMS"]
                data["Payrolls_1M_Change_Thousands"] = round(
                    observations[0]["value"] - observations[1]["value"], 1
                )
            data["Payrolls_AsOf"] = payrolls["as_of"]

            industrial = _monthly_level_changes(gold_series.get("INDPRO"))
            data["Industrial_Production_MoM_Pct"] = industrial["mom_pct"]
            data["Industrial_Production_AsOf"] = industrial["as_of"]

            real_yield = _latest_period_change(gold_series.get("DFII10"))
            data["Real_Yield_10Y_Pct"] = real_yield["latest"]
            data["Real_Yield_10Y_1M_Change_Pp"] = real_yield["change"]
            data["Real_Yield_10Y_AsOf"] = real_yield["as_of"]

            breakeven = _latest_period_change(gold_series.get("T10YIE"))
            data["Breakeven_10Y_Pct"] = breakeven["latest"]
            data["Breakeven_10Y_1M_Change_Pp"] = breakeven["change"]
            data["Breakeven_10Y_AsOf"] = breakeven["as_of"]

            wti = _latest_period_change(gold_series.get("DCOILWTICO"))
            data["WTI_Price"] = wti["latest"]
            if wti["latest"] is not None and wti["change"] is not None:
                prior_wti = wti["latest"] - wti["change"]
                if prior_wti:
                    data["WTI_1M_Change_Pct"] = round(wti["change"] / prior_wti * 100, 2)
            data["WTI_AsOf"] = wti["as_of"]

            quality_specs = (
                ("Unemployment_Rate_Pct", "UNRATE", "Unemployment_AsOf"),
                ("Unemployment_1M_Change_Pp", "UNRATE", "Unemployment_AsOf"),
                ("Payrolls_Level_Thousands", "PAYEMS", "Payrolls_AsOf"),
                ("Payrolls_1M_Change_Thousands", "PAYEMS", "Payrolls_AsOf"),
                ("Industrial_Production_MoM_Pct", "INDPRO", "Industrial_Production_AsOf"),
                ("Real_Yield_10Y_Pct", "DFII10", "Real_Yield_10Y_AsOf"),
                ("Real_Yield_10Y_1M_Change_Pp", "DFII10", "Real_Yield_10Y_AsOf"),
                ("Breakeven_10Y_Pct", "T10YIE", "Breakeven_10Y_AsOf"),
                ("Breakeven_10Y_1M_Change_Pp", "T10YIE", "Breakeven_10Y_AsOf"),
                ("WTI_Price", "DCOILWTICO", "WTI_AsOf"),
                ("WTI_1M_Change_Pct", "DCOILWTICO", "WTI_AsOf"),
            )
            for key, series_id, as_of_key in quality_specs:
                _mark_quality(
                    data, key, f"FRED:{series_id}",
                    "OK" if data.get(key) is not None else "MISSING",
                    as_of=data.get(as_of_key),
                )
        else:
            for key in (
                "Core_CPI_MoM_Pct", "Core_CPI_3M_Annualized_Pct",
                "PCE_MoM_Pct", "PCE_3M_Annualized_Pct",
                "Core_PCE_MoM_Pct", "Core_PCE_3M_Annualized_Pct",
                "Energy_CPI_MoM_Pct", "Real_Yield_10Y_Pct", "WTI_1M_Change_Pct",
                "Unemployment_1M_Change_Pp", "Payrolls_1M_Change_Thousands",
                "Industrial_Production_MoM_Pct",
            ):
                _mark_quality(data, key, "FRED", "MISSING", "FRED_API_KEY no configurada")

        enter_phase("gold")
        fred_duration = fred_attempt.elapsed_ms()
        # ─── 4c. Posicionamiento semanal CFTC/COMEX del oro ───
        # Esta fuente es pública y no depende de FRED. La fecha del informe no
        # basta: summarize_gold_positioning filtra por release_at para impedir
        # anticipación temporal.
        logging.info("Descargando posicionamiento CFTC/COMEX del oro...")
        cftc_rows = fetch_gold_cot_history(refresh=refresh)
        cftc_summary = summarize_gold_positioning(
            cftc_rows,
            as_of=captured_at,
            gold_momentum_1m=(data.get("Assets", {}).get("GLD", {}) or {}).get("momentum_1m"),
            price_points=(data.get("PriceSparklines") or {}).get("XAUUSD") or [],
        )
        data.update(positioning_data_fields(cftc_summary))
        cftc_status = str(cftc_summary.get("status") or "MISSING")
        cftc_detail = (
            f"informe {cftc_summary.get('as_of')}; publicado {cftc_summary.get('release_at')}"
            if cftc_summary.get("as_of") else "sin informe público disponible"
        )
        for key in (
            "CFTC_MM_Net_Contracts", "CFTC_MM_Net_Pct_OI",
            "CFTC_MM_Weekly_Change_Contracts", "CFTC_MM_4W_Change_Contracts",
            "CFTC_MM_4W_Change_Pct_OI", "CFTC_MM_Percentile_3Y", "CFTC_MM_ZScore_3Y",
            "CFTC_Price_Positioning_Divergence", "CFTC_Concentration_4_Long_Pct",
            "CFTC_Concentration_4_Short_Pct", "CFTC_Concentration_8_Long_Pct",
            "CFTC_Concentration_8_Short_Pct",
        ):
            _mark_quality(
                data, key, CFTC_SOURCE,
                "OK" if data.get(key) is not None and cftc_status == "OK" else cftc_status,
                cftc_detail,
                as_of=cftc_summary.get("as_of"),
            )

        # ─── 4d. Reservas oficiales de oro ───
        # Solo se muestran como contexto: la cobertura BCE + Tesoro de EE. UU. + SAFE
        # no representa el flujo mundial y por ello no altera el score.
        logging.info("Descargando reservas oficiales de oro (BCE/Tesoro EE. UU./SAFE)...")
        data["GoldOfficialDemand"] = fetch_official_gold_demand(refresh=refresh)

        # ─── 4e. Tenencias físicas de GLD ───
        # Datos WGTS de uso personal: se guardan solo en data/ y el dato del
        # día T no se considera conocido hasta T+1 07:00 NYT.
        logging.info("Descargando tenencias físicas de GLD (WGTS)...")
        holdings_summary = summarize_gld_holdings(fetch_gld_holdings(refresh=refresh), as_of=captured_at)
        data["GoldETFHoldings"] = holdings_summary
        data.update(holdings_data_fields(holdings_summary))
        holdings_status = str(holdings_summary.get("status") or "MISSING")
        if holdings_summary.get("source_status") == "STALE" and holdings_status == "OK":
            holdings_status = "STALE"
        holdings_detail = (
            f"sesión {holdings_summary.get('as_of')}; disponible {holdings_summary.get('release_at')}"
            if holdings_summary.get("as_of") else "sin archivo GLD disponible"
        )
        for key in (
            "GLD_Holdings_Tonnes", "GLD_Holdings_1D_Change_Tonnes", "GLD_Holdings_5D_Change_Tonnes",
            "GLD_Holdings_21D_Change_Tonnes", "GLD_Holdings_5D_Change_Pct", "GLD_Holdings_21D_Change_Pct",
            "GLD_Holdings_63D_Change_Pct", "GLD_Holdings_21D_Change_Percentile_3Y",
        ):
            _mark_quality(
                data, key, GLD_SOURCE,
                holdings_status if data.get(key) is not None else "MISSING",
                holdings_detail,
                as_of=holdings_summary.get("as_of"),
            )

        logging.info("Contrastando primeras publicaciones y revisiones ALFRED...")
        data["GoldRevisions"] = fetch_gold_revision_diagnostics(as_of=datetime.fromisoformat(captured_at).date(), refresh=refresh)

        # ─── 5. FRED: Liquidez China (M2 YoY) ───
        enter_phase("fred")
        fred_attempt.resume(fred_duration)
        if FRED_API_KEY:
            logging.info("Descargando M2 China desde FRED...")
            china_raw = _fetch_fred_series("MYAGM2CNM189N", limit=24)
            china_obs, china_rejected = _sanitize_fred_observations(china_raw, today=ref_today)
            if china_obs:
                data["China_M2_AsOf"] = china_obs[0]["date"]
            if china_obs and len(china_obs) >= 13:
                latest = china_obs[0]["value"]
                # Buscar por fecha: ~12 meses atrás en lugar de índice fijo
                try:
                    latest_dt = datetime.strptime(china_obs[0]["date"], "%Y-%m-%d")
                    target_dt = latest_dt.replace(year=latest_dt.year - 1)
                    year_ago = _find_obs_near_date(china_obs, target_dt.strftime("%Y-%m-%d"))
                except (ValueError, KeyError):
                    year_ago = china_obs[12]["value"]
                if year_ago is not None and year_ago > 0:
                    data["China_M2_YoY_Pct"] = round(((latest - year_ago) / year_ago) * 100, 2)
                    _mark_quality(
                        data, "China_M2_YoY_Pct", "FRED:MYAGM2CNM189N", as_of=data["China_M2_AsOf"]
                    )
            elif not china_obs and china_rejected > 0:
                data["China_M2_YoY_Pct"] = None
                data["China_M2_AsOf"] = None
                _mark_quality(data, "China_M2_YoY_Pct", "FRED:MYAGM2CNM189N", "INVALID", "observaciones futuras o inválidas en MYAGM2CNM189N")
            else:
                _mark_quality(data, "China_M2_YoY_Pct", "FRED:MYAGM2CNM189N", "MISSING", as_of=data.get("China_M2_AsOf"))
        else:
            _mark_quality(data, "China_M2_YoY_Pct", "FRED:MYAGM2CNM189N", "MISSING", "FRED_API_KEY no configurada")

        if FRED_API_KEY:
            fred_quality = [item for item in data["DataQuality"].values()
                            if str(item.get("source", "")).startswith("FRED")]
            fred_attempt.coverage(sum(item.get("status") == "OK" for item in fred_quality), len(fred_quality))
        else:
            fred_attempt.finish("disabled", 0)

    enter_phase("cache")
    data = _apply_cache_fallback(data, cache)
    _tag_rotation_listings(data)
    for ticker, detail in WITHDRAWN_PROXIES.items():
        _mark_quality(data, f"RotationAssets.{ticker}", "catalog", "DISCONTINUED", detail)
    for key in [
        "VIX", "US10Y", "US2Y", "Yield_Curve_Spread", "Correlation_Proxy",
        "PE_Trailing", "PE_Forward", "PE_Forward_Percentile",
        "M2_Change_Pct", "CPI_MoM_Pct", "CPI_3M_Annualized_Pct", "CPI_YoY_Pct",
        "Core_CPI_MoM_Pct", "Core_CPI_3M_Annualized_Pct", "Core_CPI_YoY_Pct",
        "PCE_MoM_Pct", "PCE_3M_Annualized_Pct", "PCE_YoY_Pct",
        "Core_PCE_MoM_Pct", "Core_PCE_3M_Annualized_Pct", "Core_PCE_YoY_Pct",
        "Energy_CPI_MoM_Pct", "Real_Yield_10Y_Pct", "Real_Yield_10Y_1M_Change_Pp",
        "WTI_1M_Change_Pct", "Unemployment_1M_Change_Pp",
        "Payrolls_1M_Change_Thousands", "Industrial_Production_MoM_Pct",
        "China_M2_YoY_Pct",
        "CFTC_MM_Net_Contracts", "CFTC_MM_Net_Pct_OI",
        "CFTC_MM_Weekly_Change_Contracts", "CFTC_MM_4W_Change_Contracts",
        "CFTC_MM_Percentile_3Y", "CFTC_MM_ZScore_3Y",
    ]:
        if key not in data["DataQuality"]:
            _mark_quality(data, key, "unknown", "MISSING")
    _restamp_observation_quality(data)
    _enforce_macro_observation_freshness(data, now=now_utc)
    sanity_rejected = _apply_cross_sanity(data)
    data["DataQuality"]["snapshot"] = _quality("NEXUS", "OK", captured_at, "snapshot de ejecución")
    macro_freshness = _layer_freshness(
        "Macro",
        slow_cache,
        live=macro_live,
        present=have_slow or macro_live,
        ttl=SLOW_MACRO_CACHE_TTL_SECONDS,
    )
    valid_macro_dates: list[str] = []
    macro_ref_today = now_utc.date()
    for as_of_key, max_age in _ASOF_MAX_AGE_DAYS.items():
        raw_date = data.get(as_of_key)
        parsed_date = parse_observation_date(raw_date)
        if parsed_date is None or parsed_date > macro_ref_today:
            continue
        if (macro_ref_today - parsed_date).days > max_age:
            continue
        valid_macro_dates.append(parsed_date.isoformat())
    obs_as_of = max(valid_macro_dates, default=None)
    if obs_as_of:
        macro_freshness["as_of"] = obs_as_of
    company_metrics = data.get("RotationCompanies") or {}
    company_total = len(company_tickers)
    company_fresh = 0
    company_stale = 0
    company_ages: list[float] = []
    for ticker in company_tickers:
        if (company_metrics.get(ticker) or {}).get("price") is None:
            continue
        ticker_stamp = (data.get("RotationCompanies_CapturedAt") or {}).get(ticker)
        ticker_age = _timestamp_age_seconds(ticker_stamp, company_received_at)
        if ticker_age is None and rotation_cache:
            raw_age = rotation_cache.get("_cache_age_seconds")
            ticker_age = float(raw_age) if isinstance(raw_age, (int, float)) else None
        if ticker_age is not None:
            company_ages.append(ticker_age)
        observed = data["RotationCompanies_AsOf"].get(ticker)
        if (ticker_age is not None and ticker_age <= ROTATION_MARKET_CACHE_TTL_SECONDS
                and _company_observation_current(ticker, observed, now=company_received_at, calendar=calendar)):
            company_fresh += 1
        else:
            company_stale += 1
            quality = _quality_record(data, f"RotationCompanies.{ticker}")
            if quality.get("status") == "OK":
                quality.update(status="STALE", detail="último precio: sesión no vigente o sin fecha")

    company_available = company_fresh + company_stale
    company_missing = company_total - company_available
    company_cooldown = sum(
        1 for ticker in company_tickers
        if _is_ticker_in_cooldown(data.get("failed_tickers") or {}, ticker, now=now_utc)
    )
    if company_available == 0:
        company_status = "MISSING"
        company_age_seconds = None
    else:
        if rotation_cache_updated:
            company_age_seconds = 0
        elif company_ages:
            company_age_seconds = int(round(min(company_ages)))
        else:
            raw_age = (rotation_cache or {}).get("_cache_age_seconds")
            company_age_seconds = int(round(raw_age)) if isinstance(raw_age, (int, float)) else None
        if company_fresh == 0:
            company_status = "STALE"
        elif company_fresh == company_total:
            company_status = "OK"
        else:
            company_status = "PARTIAL"

    company_as_of_dates = [
        parsed.isoformat()
        for ticker in company_tickers
        for parsed in (parse_observation_date((data.get("RotationCompanies_AsOf") or {}).get(ticker)),)
        if parsed is not None
    ]
    company_freshness: Dict[str, Any] = {
        "label": "Empresas",
        "age_seconds": company_age_seconds,
        "status": company_status,
        "ttl_seconds": ROTATION_MARKET_CACHE_TTL_SECONDS,
        "available": company_available,
        "total": company_total,
        "fresh": company_fresh,
        "stale": company_stale,
        "missing": company_missing,
        "cooldown": company_cooldown,
        "coverage_pct": round(company_available / company_total * 100, 1) if company_total else None,
    }
    if company_as_of_dates:
        company_freshness["as_of"] = max(company_as_of_dates)

    market_eval = _evaluate_market_cache_state(
        data,
        ttl_seconds=market_ttl,
        now=market_received_at,
        calendar=calendar,
        allow_legacy_cache_age=False,
    )
    data["Market_AsOf"] = market_eval["as_of"]
    market_freshness: Dict[str, Any] = {
        "label": "Mercado",
        "age_seconds": market_eval["age_seconds"],
        "status": market_eval["status"],
        "ttl_seconds": market_eval["ttl_seconds"],
    }
    if market_eval.get("as_of"):
        market_freshness["as_of"] = market_eval["as_of"]

    data["Freshness"] = {
        "market": market_freshness,
        "macro": macro_freshness,
        "companies": company_freshness,
    }
    if now is not None:
        data["_as_of"] = now_utc.isoformat(timespec="seconds")

    # La rotación puede guardarse aunque falle macro. En frío se confirma primero:
    # si falla su escritura o lectura conservamos las series en ambas copias.
    confirmed_rotation = rotation_cache if have_rotation else None
    if rotation_cache_updated:
        confirmed_rotation = _save_rotation_preview(data, captured_at=company_captured_at, now=company_received_at)

    core_sane = "VIX" not in sanity_rejected and "SPY" not in sanity_rejected
    if market_live and data.get("VIX") is not None and data.get("US10Y") is not None and core_sane:
        market_payload = _market_cache_projection(data, confirmed_rotation)
        _save_market_cache(market_payload)
        fast_payload = _extract_tier_payload(market_payload, FAST_CACHE_KEYS)
        if fast_payload:
            _save_tier_cache(
                FAST_MARKET_CACHE_FILE, fast_payload,
                captured_at=market_captured_at, source="yfinance",
            )
    if macro_live:
        slow_payload = _extract_tier_payload(data, SLOW_CACHE_KEYS)
        if slow_payload:
            _save_tier_cache(
                SLOW_MACRO_CACHE_FILE, slow_payload,
                captured_at=captured_at, source="FRED",
            )

    treasury_reference = daily_reference(
        "DGS10",
        us10y_fred_obs,
        primary_value=data.get("US10Y"),
        primary_status=_quality_record(data, "US10Y").get("status", "UNKNOWN"),
        as_of=now_utc.date(),
        max_age_days=CADENCE_MAX_OBSERVATION_AGE_DAYS["daily"],
    )
    if treasury_reference is not None:
        data["DailyReferences"] = [treasury_reference]

    logging.info("Ingesta de datos completada.")
    return data


if __name__ == "__main__":
    print("Obteniendo todos los datos macroeconómicos...\n")
    resultados = fetch_market_data()
    for key, value in resultados.items():
        if value is not None:
            print(f"  {key}: {value}")
        else:
            print(f"  {key}: No disponible")
