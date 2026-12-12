"""Calendario de sesiones de bolsa estadounidense (NYSE/NASDAQ) y frescura de mercado.

Separa explícitamente:
1) Cuándo descargó NEXUS el dato (`captured_at` / `age_seconds`).
2) A qué sesión corresponde la cotización (`as_of`).

Este calendario se aplica solo a series de bolsa estadounidense. No se extiende
a divisas, oro ni indicadores macro.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from math import isfinite
from typing import Any, Dict
from zoneinfo import ZoneInfo

NY_TZ = ZoneInfo("America/New_York")
US_EQUITY_CORE_KEYS = ("VIX", "Assets.SPY", "Assets.QQQ")
UNVERIFIED_MARKET_REASON = "unverified_market_data"
UNVERIFIED_MARKET_LABEL = "Vigencia de mercado sin confirmar"
_ISO_DATE_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:$|[T\s])")


def _easter_sunday(year: int) -> date:
    """Domingo de Pascua gregoriano (algoritmo de Meeus/Jones/Butcher)."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _nth_weekday(year: int, month: int, weekday: int, nth: int) -> date:
    """Devuelve el enésimo día de la semana (0=lunes..6=domingo) de un mes."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + (nth - 1) * 7)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    """Devuelve el último día de la semana (0=lunes..6=domingo) de un mes."""
    if month == 12:
        next_month = date(year + 1, 1, 1)
    else:
        next_month = date(year, month + 1, 1)
    last = next_month - timedelta(days=1)
    offset = (last.weekday() - weekday) % 7
    return last - timedelta(days=offset)


def _observed_weekday_holiday(day: date) -> date:
    """Si un festivo cae sábado se observa el viernes; si cae domingo, el lunes."""
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


@lru_cache(maxsize=64)
def nyse_holidays_for_year(year: int) -> frozenset[date]:
    """Festivos oficiales anuales de NYSE/NASDAQ para `year`."""
    holidays: set[date] = set()

    # Año Nuevo: según la regla 7.2 de NYSE, si cae sábado NO se observa el
    # viernes 31 de diciembre del año anterior (cierre contable anual).
    new_year = date(year, 1, 1)
    if new_year.weekday() == 6:
        holidays.add(date(year, 1, 2))
    elif new_year.weekday() < 5:
        holidays.add(new_year)

    holidays.add(_nth_weekday(year, 1, 0, 3))  # Martin Luther King Jr. Day
    holidays.add(_nth_weekday(year, 2, 0, 3))  # Washington's Birthday
    holidays.add(_easter_sunday(year) - timedelta(days=2))  # Good Friday
    holidays.add(_last_weekday(year, 5, 0))  # Memorial Day

    if year >= 2022:
        holidays.add(_observed_weekday_holiday(date(year, 6, 19)))  # Juneteenth

    holidays.add(_observed_weekday_holiday(date(year, 7, 4)))  # Independence Day
    holidays.add(_nth_weekday(year, 9, 0, 1))  # Labor Day
    holidays.add(_nth_weekday(year, 11, 3, 4))  # Thanksgiving Day
    holidays.add(_observed_weekday_holiday(date(year, 12, 25)))  # Christmas Day

    return frozenset(holidays)


@lru_cache(maxsize=64)
def nyse_early_closes_for_year(year: int) -> frozenset[date]:
    """Sesiones NYSE/NASDAQ con cierre anticipado (13:00 ET)."""
    holidays = nyse_holidays_for_year(year)
    candidates: set[date] = set()

    # Viernes posterior a Acción de Gracias (Black Friday)
    thanksgiving = _nth_weekday(year, 11, 3, 4)
    candidates.add(thanksgiving + timedelta(days=1))

    # Víspera del 4 de julio (si es laborable y no festivo observado)
    july_3 = date(year, 7, 3)
    if july_3.weekday() < 5 and july_3 not in holidays:
        candidates.add(july_3)

    # Nochebuena (si es laborable y no festivo observado)
    dec_24 = date(year, 12, 24)
    if dec_24.weekday() < 5 and dec_24 not in holidays:
        candidates.add(dec_24)

    return frozenset(day for day in candidates if day not in holidays and day.weekday() < 5)


def to_eastern(dt: datetime | None = None) -> datetime:
    """Convierte un datetime (naive tratado como UTC) a America/New_York."""
    if dt is None:
        return datetime.now(timezone.utc).astimezone(NY_TZ)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(NY_TZ)


def to_utc(dt: datetime | None = None) -> datetime:
    """Convierte un datetime (naive tratado como UTC) a UTC."""
    if dt is None:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_utc_timestamp(value: Any) -> datetime | None:
    """Parsea un timestamp ISO o datetime a UTC; devuelve None si no es válido."""
    if isinstance(value, datetime):
        return to_utc(value)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return to_utc(parsed)


def parse_observation_date(value: Any) -> date | None:
    """Extrae una fecha de observación YYYY-MM-DD válida; nunca inventa fechas."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if hasattr(value, "to_pydatetime"):
        try:
            py_dt = value.to_pydatetime()
            if isinstance(py_dt, datetime):
                return py_dt.date()
        except Exception:
            return None
    if isinstance(value, str):
        text = value.strip()
        if not _ISO_DATE_PREFIX_RE.match(text):
            return None
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None
    return None


@dataclass(frozen=True)
class USEquityCalendar:
    """Calendario configurable de bolsa estadounidense (NYSE/NASDAQ, ET).

    Si `holidays` o `early_closes` son `None`, se calculan automáticamente con
    las reglas anuales de NYSE. Si se pasan conjuntos explícitos, se usan esos
    directamente (útil para pruebas deterministas con calendario simulado).
    """

    holidays: frozenset[date] | None = None
    early_closes: frozenset[date] | None = None
    extra_holidays: frozenset[date] = frozenset()
    extra_early_closes: frozenset[date] = frozenset()
    open_time: time = time(9, 30)
    regular_close_time: time = time(16, 0)
    early_close_time: time = time(13, 0)
    verified_from: date | None = None
    verified_through: date | None = None

    def covers(self, day: date) -> bool:
        return (self.verified_from is None or day >= self.verified_from) and (
            self.verified_through is None or day <= self.verified_through
        )

    def _holidays_for(self, year: int) -> frozenset[date]:
        base = nyse_holidays_for_year(year) if self.holidays is None else self.holidays
        return base | self.extra_holidays

    def _early_closes_for(self, year: int) -> frozenset[date]:
        holidays = self._holidays_for(year)
        base = nyse_early_closes_for_year(year) if self.early_closes is None else self.early_closes
        return frozenset(day for day in (base | self.extra_early_closes) if day not in holidays)

    def is_holiday(self, day: date) -> bool:
        return day in self._holidays_for(day.year)

    def is_trading_day(self, day: date) -> bool:
        return day.weekday() < 5 and not self.is_holiday(day)

    def is_early_close(self, day: date) -> bool:
        return self.is_trading_day(day) and day in self._early_closes_for(day.year)

    def session_open(self, day: date) -> datetime | None:
        if not self.is_trading_day(day):
            return None
        return datetime.combine(day, self.open_time, tzinfo=NY_TZ)

    def session_close(self, day: date) -> datetime | None:
        if not self.is_trading_day(day):
            return None
        close_t = self.early_close_time if self.is_early_close(day) else self.regular_close_time
        return datetime.combine(day, close_t, tzinfo=NY_TZ)

    def is_market_open(self, now: datetime | None = None) -> bool:
        now_et = to_eastern(now)
        open_dt = self.session_open(now_et.date())
        close_dt = self.session_close(now_et.date())
        return bool(open_dt is not None and close_dt is not None and open_dt <= now_et < close_dt)

    def last_expected_session_close(self, now: datetime | None = None) -> datetime:
        """Último cierre oficial de bolsa estadounidense esperado hasta `now`."""
        now_et = to_eastern(now)
        today = now_et.date()
        today_close = self.session_close(today)
        if today_close is not None and now_et >= today_close:
            return today_close

        cursor = today - timedelta(days=1)
        for _ in range(30):
            close_dt = self.session_close(cursor)
            if close_dt is not None:
                return close_dt
            cursor -= timedelta(days=1)
        raise RuntimeError("No se encontró una sesión bursátil válida en los últimos 30 días.")

    def expected_session_date(self, now: datetime | None = None) -> date:
        """Sesión esperada: hoy si la bolsa está abierta; si no, el último cierre completado."""
        now_et = to_eastern(now)
        if self.is_market_open(now_et):
            return now_et.date()
        return self.last_expected_session_close(now_et).date()


# Calendarios ordinarios publicados: NYSE Holidays & Trading Hours (2026–2028)
# y NYSE Group Announces 2024, 2025 and 2026 Holiday and Early Closings Calendar.
# Excepción: comunicado de ICE/NYSE de 2024-12-30 sobre el cierre de 2025-01-09.
DEFAULT_US_EQUITY_CALENDAR = USEquityCalendar(
    extra_holidays=frozenset({date(2025, 1, 9)}),
    verified_from=date(2025, 1, 1),
    verified_through=date(2028, 12, 31),
)


def is_us_equity_market_open(
    now: datetime | None = None,
    *,
    calendar: USEquityCalendar | None = None,
) -> bool:
    cal = calendar or DEFAULT_US_EQUITY_CALENDAR
    return cal.is_market_open(now)


def last_expected_session_close(
    now: datetime | None = None,
    *,
    calendar: USEquityCalendar | None = None,
) -> datetime:
    cal = calendar or DEFAULT_US_EQUITY_CALENDAR
    return cal.last_expected_session_close(now)


def evaluate_us_equity_freshness(
    *,
    as_of: str | date | None,
    observed_at: datetime | str | None = None,
    captured_at: datetime | str | None = None,
    age_seconds: float | None = None,
    ttl_seconds: int = 360,
    now: datetime | None = None,
    calendar: USEquityCalendar | None = None,
    present: bool = True,
) -> Dict[str, Any]:
    """Evalúa frescura separando edad de descarga y vigencia de la sesión US.

    Reglas:
    - Sin fecha de observación válida, nunca devuelve OK (`UNKNOWN` o `STALE`).
    - Si la sesión observada es anterior a la esperada, devuelve `STALE` aunque
      la descarga acabe de terminar (`age_seconds == 0`).
    - Con bolsa abierta, exige sesión actual y `age_seconds <= ttl_seconds`.
    - Con bolsa cerrada, exige evidencia horaria de la observación, no solo
      la fecha de la vela diaria ni la hora a la que se descargó.
    """
    cal = calendar or DEFAULT_US_EQUITY_CALENDAR
    now_utc = to_utc(now)
    now_et = now_utc.astimezone(NY_TZ)
    market_open = cal.is_market_open(now_et)
    ttl = max(1, int(ttl_seconds))
    try:
        expected_close = cal.last_expected_session_close(now_et) if cal.covers(now_et.date()) else None
    except RuntimeError:
        expected_close = None
    expected_session = now_et.date() if market_open else expected_close.date() if expected_close else None

    if not present:
        return {
            "status": "MISSING",
            "age_seconds": None,
            "ttl_seconds": ttl,
            "as_of": None,
            "expected_session": expected_session.isoformat() if expected_session else None,
            "market_open": market_open,
            "session_complete": False,
            "reason": "sin datos de mercado",
        }

    captured_utc = parse_utc_timestamp(captured_at)
    effective_age: float | None
    if age_seconds is not None:
        effective_age = max(0.0, float(age_seconds))
        if captured_utc is None:
            captured_utc = now_utc - timedelta(seconds=effective_age)
    elif captured_utc is not None:
        effective_age = max(0.0, (now_utc - captured_utc).total_seconds())
    else:
        effective_age = None

    age_int = int(round(effective_age)) if effective_age is not None else None
    as_of_date = parse_observation_date(as_of)

    if expected_close is None or expected_session is None or not cal.covers(expected_session):
        return {
            "status": "UNKNOWN",
            "age_seconds": age_int,
            "ttl_seconds": ttl,
            "as_of": as_of_date.isoformat() if as_of_date else None,
            "expected_session": None,
            "market_open": market_open,
            "session_complete": False,
            "reason": "calendario de la sesión sin cobertura verificada",
        }

    if as_of_date is None:
        if effective_age is not None and effective_age > ttl:
            status = "STALE"
            reason = "sesión sin confirmar y caché caducada"
        else:
            status = "UNKNOWN"
            reason = "fecha de observación de sesión desconocida"
        return {
            "status": status,
            "age_seconds": age_int,
            "ttl_seconds": ttl,
            "as_of": None,
            "expected_session": expected_session.isoformat(),
            "market_open": market_open,
            "session_complete": False,
            "reason": reason,
        }

    as_of_iso = as_of_date.isoformat()

    if as_of_date > now_et.date():
        return {
            "status": "UNKNOWN",
            "age_seconds": age_int,
            "ttl_seconds": ttl,
            "as_of": as_of_iso,
            "expected_session": expected_session.isoformat(),
            "market_open": market_open,
            "session_complete": False,
            "reason": f"fecha de observación futura ({as_of_iso}) sin confirmar",
        }

    if as_of_date < expected_session:
        return {
            "status": "STALE",
            "age_seconds": age_int,
            "ttl_seconds": ttl,
            "as_of": as_of_iso,
            "expected_session": expected_session.isoformat(),
            "market_open": market_open,
            "session_complete": False,
            "reason": f"sesión {as_of_iso} anterior a la esperada {expected_session.isoformat()}",
        }

    if market_open:
        if effective_age is None:
            status = "UNKNOWN"
            reason = "edad de captura desconocida con mercado abierto"
        elif effective_age > ttl:
            status = "STALE"
            reason = f"caché de mercado ({age_int}s) supera el límite ({ttl}s)"
        else:
            status = "OK"
            reason = "sesión en curso dentro del TTL"
        return {
            "status": status,
            "age_seconds": age_int,
            "ttl_seconds": ttl,
            "as_of": as_of_iso,
            "expected_session": expected_session.isoformat(),
            "market_open": True,
            "session_complete": False,
            "reason": reason,
        }

    close_utc = expected_close.astimezone(timezone.utc)
    observation = parse_utc_timestamp(observed_at)
    status = "UNKNOWN"
    reason = "sesión observada, cierre sin confirmar"
    if as_of_date != expected_session:
        reason = "la observación no coincide con la última sesión completada"
    elif observation is not None and (
        observation > now_utc
        or observation.astimezone(NY_TZ).date() != expected_session
        or (captured_utc is not None and observation > captured_utc)
    ):
        reason = "hora de observación incompatible con la sesión o la captura"
    elif (captured_utc is not None and captured_utc < close_utc) or (
        observation is not None and observation < close_utc
    ):
        status = "STALE"
        reason = f"dato anterior al cierre {expected_close.strftime('%Y-%m-%d %H:%M %Z')}"
    elif observation == close_utc:
        status = "OK"
        reason = f"observación del cierre de sesión {expected_session.isoformat()}"

    return {
        "status": status,
        "age_seconds": age_int,
        "ttl_seconds": ttl,
        "as_of": as_of_iso,
        "expected_session": expected_session.isoformat(),
        "market_open": False,
        "session_complete": status == "OK",
        "reason": reason,
    }


def evaluate_ttl_series_freshness(
    *,
    as_of: str | date | None,
    captured_at: datetime | str | None = None,
    age_seconds: float | None = None,
    ttl_seconds: int = 360,
    now: datetime | None = None,
    present: bool = True,
) -> Dict[str, Any]:
    """Evalúa series ajenas a la bolsa estadounidense (divisas, oro, globales).

    No aplica el calendario NYSE/NASDAQ: solo comprueba fecha de observación
    válida y vigencia por TTL de descarga.
    """
    now_utc = to_utc(now)
    ttl = max(1, int(ttl_seconds))
    if not present:
        return {
            "status": "MISSING",
            "age_seconds": None,
            "ttl_seconds": ttl,
            "as_of": None,
            "reason": "sin dato disponible",
        }

    captured_utc = parse_utc_timestamp(captured_at)
    if age_seconds is not None:
        effective_age: float | None = max(0.0, float(age_seconds))
    elif captured_utc is not None:
        effective_age = max(0.0, (now_utc - captured_utc).total_seconds())
    else:
        effective_age = None

    age_int = int(round(effective_age)) if effective_age is not None else None
    as_of_date = parse_observation_date(as_of)

    if as_of_date is None:
        if effective_age is not None and effective_age > ttl:
            return {
                "status": "STALE",
                "age_seconds": age_int,
                "ttl_seconds": ttl,
                "as_of": None,
                "reason": "fecha de observación desconocida y caché caducada",
            }
        return {
            "status": "UNKNOWN",
            "age_seconds": age_int,
            "ttl_seconds": ttl,
            "as_of": None,
            "reason": "fecha de observación desconocida",
        }

    as_of_iso = as_of_date.isoformat()
    if as_of_date > now_utc.date() + timedelta(days=1):
        return {
            "status": "UNKNOWN",
            "age_seconds": age_int,
            "ttl_seconds": ttl,
            "as_of": as_of_iso,
            "reason": f"fecha de observación futura ({as_of_iso}) sin confirmar",
        }

    if effective_age is None:
        return {
            "status": "UNKNOWN",
            "age_seconds": None,
            "ttl_seconds": ttl,
            "as_of": as_of_iso,
            "reason": "edad de captura desconocida",
        }

    if effective_age > ttl:
        return {
            "status": "STALE",
            "age_seconds": age_int,
            "ttl_seconds": ttl,
            "as_of": as_of_iso,
            "reason": f"caché ({age_int}s) supera el límite ({ttl}s)",
        }

    return {
        "status": "OK",
        "age_seconds": age_int,
        "ttl_seconds": ttl,
        "as_of": as_of_iso,
        "reason": "dato dentro del TTL",
    }


def trading_sessions_lag(
    as_of: date,
    expected_session: date,
    *,
    calendar: USEquityCalendar | None = None,
) -> int:
    """Cuenta sesiones bursátiles US transcurridas entre `as_of` y `expected_session`."""
    if as_of >= expected_session:
        return 0
    cal = calendar or DEFAULT_US_EQUITY_CALENDAR
    sessions = 0
    cursor = as_of + timedelta(days=1)
    while cursor <= expected_session:
        if cal.is_trading_day(cursor):
            sessions += 1
        cursor += timedelta(days=1)
    return sessions


def elapsed_trading_sessions_since(
    captured_at: datetime,
    now: datetime,
    *,
    calendar: USEquityCalendar | None = None,
) -> int:
    """Cuenta sesiones posteriores a la sesión que correspondía al capturar."""
    cal = calendar or DEFAULT_US_EQUITY_CALENDAR
    captured_utc = to_utc(captured_at)
    now_utc = to_utc(now)
    if captured_utc >= now_utc:
        return 0

    return trading_sessions_lag(
        cal.expected_session_date(captured_utc), cal.expected_session_date(now_utc), calendar=cal
    )


def assess_market_staleness(
    data: Dict[str, Any] | None,
    *,
    now: datetime | None = None,
    calendar: USEquityCalendar | None = None,
    max_lag_sessions: int = 1,
) -> Dict[str, Any]:
    """Distingue retraso tolerado, caducidad y vigencia no verificable."""
    data = data or {}
    cal = calendar or DEFAULT_US_EQUITY_CALENDAR
    ref_now = to_utc(now) if now is not None else (parse_utc_timestamp(data.get("_as_of")) or to_utc(None))

    freshness = data.get("Freshness") if isinstance(data.get("Freshness"), dict) else {}
    market_fresh = freshness.get("market") if isinstance(freshness.get("market"), dict) else {}

    series_dates = data.get("Series_AsOf") if isinstance(data.get("Series_AsOf"), dict) else {}
    series_captures = data.get("Series_CapturedAt") if isinstance(data.get("Series_CapturedAt"), dict) else {}
    raw_quality = data.get("DataQuality")
    quality = {
        key: raw_quality[key] for key in US_EQUITY_CORE_KEYS
        if isinstance(raw_quality, dict) and isinstance(raw_quality.get(key), dict)
    }
    detailed = any(
        key in series_dates or (quality.get(key) or {}).get("as_of") is not None
        for key in US_EQUITY_CORE_KEYS
    )
    group_date = market_fresh.get("as_of") or data.get("Market_AsOf")
    group_age = market_fresh.get("age_seconds") if market_fresh else data.get("_cache_age_seconds")
    group_capture = parse_utc_timestamp(data.get("Market_CapturedAt"))
    if isinstance(group_age, (int, float)) and isfinite(group_age) and group_age >= 0:
        # Acotar un valor corrupto que no pueda convertirse a datetime.
        if group_age <= (ref_now - datetime.min.replace(tzinfo=timezone.utc)).total_seconds():
            group_capture = ref_now - timedelta(seconds=group_age)

    evidence = bool(market_fresh or detailed or group_date is not None or group_capture is not None)
    if not evidence:
        # Compatibilidad con entradas antiguas que no aportaban metadatos de mercado.
        return {"is_stale": False, "stale_since": None, "lag_sessions": None, "reason": None}

    unverified = str(market_fresh.get("status", "")).upper() in {"UNKNOWN", "MISSING", "ERROR"}
    expected = None
    if cal.covers(to_eastern(ref_now).date()):
        try:
            candidate = cal.expected_session_date(ref_now)
            if cal.covers(candidate):
                expected = candidate
        except RuntimeError:
            pass

    samples = [(group_date, group_capture)]
    if detailed:
        samples = []
        captures = {
            key: parse_utc_timestamp(series_captures.get(key) or quality.get(key, {}).get("captured_at"))
            for key in US_EQUITY_CORE_KEYS
        }
        legacy_capture = group_capture if not any(captures.values()) else None
        for key in US_EQUITY_CORE_KEYS:
            item = quality.get(key) or {}
            obs = series_dates[key] if key in series_dates else item.get("as_of")
            samples.append((obs, captures[key] or legacy_capture))

    lags = []
    if expected is None:
        unverified = True
    else:
        for raw_observation, capture in samples:
            observation = parse_observation_date(raw_observation)
            if (
                observation is not None and cal.covers(observation)
                and observation <= expected and cal.is_trading_day(observation)
            ):
                lags.append((trading_sessions_lag(observation, expected, calendar=cal), observation))
                continue
            unverified = True
            # La captura solo estima el retraso de una serie sin fecha: no
            # sustituye una fecha inválida ni compite con una observación válida.
            if (
                raw_observation is None and capture is not None
                and capture <= ref_now and cal.covers(to_eastern(capture).date())
            ):
                try:
                    anchor = cal.expected_session_date(capture)
                    if cal.covers(anchor):
                        age_lag = elapsed_trading_sessions_since(capture, ref_now, calendar=cal)
                        lags.append((age_lag, to_eastern(capture).date()))
                except RuntimeError:
                    pass

    lag, reference = max(lags, key=lambda item: (item[0], -item[1].toordinal())) if lags else (None, None)
    stale = lag is not None and lag > max_lag_sessions
    return {
        "is_stale": stale,
        "stale_since": reference.isoformat() if stale and reference is not None else None,
        "lag_sessions": lag,
        "reason": "stale_data" if stale else UNVERIFIED_MARKET_REASON if unverified else None,
    }
