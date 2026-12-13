"""
Módulo de Noticias Financieras (news_feed.py)

Extrae titulares de RSS gratuitos y, opcionalmente, de NewsAPI.
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import Future, ThreadPoolExecutor, wait
from copy import deepcopy
from functools import lru_cache
from threading import Lock
from html import unescape
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from time import monotonic
from typing import List, Dict, Any

try:
    import feedparser
except ImportError:
    feedparser = None

import requests

from config import RSS_FEEDS, NEWSAPI_KEY
from rotation_catalog import ROTATION_COMPANY_TICKERS
from risk_filters.sentiment import enrich_news_items_with_tone

# La telemetría es opcional: este módulo también se usa sin el motor nativo.
try:
    from engine_status import record_source as _record_source
except ModuleNotFoundError as exc:
    if exc.name != "engine_status":
        raise
    _record_source = None

LOW_RELEVANCE_CALENDAR_TERMS = [
    "national day", "holiday", "bank holiday", "constitution day", "independence day",
    "victory day", "labor day", "labour day",
]

HIGH_RELEVANCE_TERMS = [
    "fed", "fomc", "cpi", "inflation", "pce", "gdp", "payroll", "nfp",
    "unemployment", "pmi", "retail sales", "rate decision", "interest rate",
    "jobless claims", "ism", "consumer confidence",
]

EVENT_TOPIC_TERMS = {
    "Fed/tipos": ["fed", "federal reserve", "fomc", "interest rate", "treasury yield"],
    "Inflación": ["inflation", "cpi", "pce"],
    "Recesión/empleo": ["recession", "unemployment", "payroll", "jobless claims", "nfp", "nonfarm"],
}

CONTEXT_TOPIC_TERMS = {
    "Resultados": ["earnings", "revenue", "profit", "guidance"],
    "IA/tecnología": ["artificial intelligence", "semiconductor", "chip"],
    "Geopolítica": ["tariff", "sanction", "geopolitical", "war"],
    "Divisas": ["forex", "currency", "exchange rate"],
    "Asia": ["china", "japan", "korea", "taiwan", "asia", "beijing", "tokyo", "seoul"],
}

LINKED_TOPIC_TERMS = {**EVENT_TOPIC_TERMS, **CONTEXT_TOPIC_TERMS}

LINKED_ASSET_TERMS = {
    "SPY": ["spy", "s&p 500", "s&p500"],
    "QQQ": ["qqq", "nasdaq 100", "nasdaq-100"],
    "TLT": ["tlt", "long-term treasury", "long dated treasury"],
    "GLD": ["gld", "gold", "bullion"],
    "UUP": ["uup", "dollar index", "dxy"],
    "EURUSD": ["eur/usd", "eurusd", "euro-dollar"],
}


FX_GOLD_HEADLINE_ASSETS = ("EURUSD", "GLD", "UUP")
_FX_GOLD_HEADLINE_TERMS = {
    "EURUSD": ("eur/usd", "eurusd", "euro-dollar", "euro", "ecb"),
    "GLD": ("gold", "gld", "bullion"),
    "UUP": ("dollar index", "dxy", "uup", "greenback", "strong dollar", "weak dollar"),
}


def _feed_name(feed_config) -> str:
    return feed_config.get("name", feed_config.get("url", "RSS")) if isinstance(feed_config, dict) else str(feed_config)


def _feed_url(feed_config) -> str:
    return feed_config.get("url", "") if isinstance(feed_config, dict) else str(feed_config)


def _feed_weight(feed_config) -> float:
    if isinstance(feed_config, dict):
        return float(feed_config.get("weight", 1.0))
    return 1.0


def _normalize_title(title: str) -> str:
    return re.sub(r"\s+", " ", title.strip().lower())


def _clean_text(value: Any, max_length: int = 600) -> str | None:
    """Elimina HTML y acota texto editorial para el contrato nativo."""
    if not value:
        return None
    text = re.sub(r"<[^>]+>", " ", unescape(str(value)))
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return None
    return text if len(text) <= max_length else text[:max_length - 1].rstrip() + "…"


@lru_cache(maxsize=2048)
def _term_pattern(terms: tuple[str, ...]) -> re.Pattern[str]:
    alternatives = "|".join(re.escape(term.lower()) for term in terms)
    return re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)")


def _contains_term(text: str, term: str) -> bool:
    return bool(_term_pattern((term,)).search(text.lower()))


def _link_news_context(title: Any, summary: Any = None, description: Any = None) -> Dict[str, Any]:
    """Asocia temas/activos explícitos; describe relación, nunca causalidad.

    Los temas de evento (Fed/CPI/NFP) sirven para el filtro de calendario.
    Resultados o IA/tecnología no se usan para colgar un titular de un cesto.
    """
    text = " ".join(str(value or "") for value in (title, summary, description)).lower()
    event_topics = [
        topic for topic, terms in EVENT_TOPIC_TERMS.items()
        if terms and _term_pattern(tuple(terms)).search(text)
    ]
    context_topics = [
        topic for topic, terms in CONTEXT_TOPIC_TERMS.items()
        if terms and _term_pattern(tuple(terms)).search(text)
    ]
    assets = [
        ticker for ticker, terms in LINKED_ASSET_TERMS.items()
        if terms and _term_pattern(tuple(terms)).search(text)
    ]
    companies = _link_company_names(text)
    return {
        "linked_topics": event_topics + [topic for topic in context_topics if topic not in event_topics],
        "event_topics": event_topics,
        "linked_assets": assets,
        "linked_companies": companies,
        "linkage_method": "explicit_keyword_heuristic",
        "linkage_note": "Coincidencia contextual; no implica causalidad ni impacto.",
    }


@lru_cache(maxsize=4)
def _company_patterns(names: tuple[tuple[str, str], ...]) -> tuple[tuple[str, re.Pattern[str]], ...]:
    patterns = []
    for name, ticker in sorted(names, key=lambda item: len(item[0]), reverse=True):
        terms = tuple(term for term, minimum in ((name, 4), (str(ticker), 3)) if len(term) >= minimum)
        if terms:
            patterns.append((ticker, _term_pattern(terms)))
    return tuple(patterns)


def _link_company_names(text: str) -> list[str]:
    """Tickers cuyo nombre aparece en el titular. No usa temas genéricos."""
    normalized = text.lower()
    hits: list[str] = []
    for ticker, pattern in _company_patterns(tuple(ROTATION_COMPANY_TICKERS.items())):
        if pattern.search(normalized) and ticker not in hits:
            hits.append(ticker)
        if len(hits) >= 8:
            break
    return hits


def _fx_gold_tags(item: Dict[str, Any]) -> list[str]:
    tags = [
        asset for asset in (item.get("linked_assets") or [])
        if asset in FX_GOLD_HEADLINE_ASSETS
    ]
    text = " ".join(str(item.get(key) or "") for key in ("title", "summary", "description"))
    for asset, terms in _FX_GOLD_HEADLINE_TERMS.items():
        if asset in tags:
            continue
        if any(_contains_term(text, term) for term in terms):
            tags.append(asset)
    if "Divisas" in (item.get("linked_topics") or []) and "EURUSD" not in tags:
        tags.append("EURUSD")
    return tags


def fx_gold_headlines(news_items: List[Dict[str, Any]] | None, limit: int = 3) -> List[Dict[str, Any]]:
    """Hasta tres titulares de euro, dólar u oro, sin afirmar causalidad."""
    selected: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for item in news_items or []:
        tags = _fx_gold_tags(item)
        if not tags:
            continue
        title = str(item.get("title") or "").strip()
        key = _normalize_title(title)
        if not key or key in seen:
            continue
        seen.add(key)
        row = dict(item)
        row["linked_assets"] = tags
        selected.append(row)
        if len(selected) >= limit:
            break
    return selected


def _enrich_item_context(item: Dict[str, Any]) -> Dict[str, Any]:
    row = dict(item)
    row["summary"] = _clean_text(row.get("summary"))
    row["description"] = _clean_text(row.get("description"))
    row.update(_link_news_context(row.get("title"), row["summary"], row["description"]))
    return row


def _parse_published(entry) -> str | None:
    raw = entry.get("published") or entry.get("updated")
    if not raw:
        return None
    try:
        return parsedate_to_datetime(raw).astimezone(timezone.utc).isoformat(timespec="seconds")
    except Exception:
        return None


def _is_relevant_item(title: str, source: str) -> bool:
    title_lower = title.lower()
    source_lower = source.lower()
    if "economic calendar" not in source_lower:
        return True
    if any(term in title_lower for term in LOW_RELEVANCE_CALENDAR_TERMS):
        return False
    return any(term in title_lower for term in HIGH_RELEVANCE_TERMS)


def _recency_weight(published_at: str | None) -> float:
    if not published_at:
        return 0.75
    try:
        published = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
        age_hours = max(0.0, (datetime.now(timezone.utc) - published).total_seconds() / 3600)
        if age_hours <= 6:
            return 1.5
        if age_hours <= 24:
            return 1.2
        if age_hours <= 72:
            return 1.0
        return 0.6
    except Exception:
        return 0.75


def _published_sort_key(item: Dict[str, Any]) -> float:
    """Timestamp para ordenar; artículos sin fecha permanecen al final."""
    raw = item.get("published_at") or item.get("captured_at")
    if not raw:
        return 0.0
    try:
        stamp = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return stamp.timestamp()
    except (TypeError, ValueError):
        return 0.0


def _diversify_by_source(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Intercala titulares recientes por fuente antes de que la UI los limite."""
    by_source: Dict[str, List[Dict[str, Any]]] = {}
    for item in sorted(items, key=_published_sort_key, reverse=True):
        by_source.setdefault(str(item.get("source") or "RSS"), []).append(item)

    source_order = sorted(
        by_source,
        key=lambda source: _published_sort_key(by_source[source][0]),
        reverse=True,
    )
    result: List[Dict[str, Any]] = []
    while any(by_source.values()):
        for source in source_order:
            if by_source[source]:
                result.append(by_source[source].pop(0))
    return result


def _fetch_newsapi_items(
    max_items: int = 20, *, timeout: float = 10.0, raise_errors: bool = False,
) -> List[Dict[str, Any]]:
    if not NEWSAPI_KEY:
        return []

    url = "https://newsapi.org/v2/top-headlines"
    params = {
        "category": "business",
        "language": "en",
        "pageSize": max_items,
        "apiKey": NEWSAPI_KEY,
    }
    captured_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    try:
        resp = requests.get(url, params=params, timeout=timeout)
        resp.raise_for_status()
        payload = resp.json()
        items = []
        for article in payload.get("articles", []):
            title = (article.get("title") or "").strip()
            if not title or title.endswith(" - Removed"):
                continue
            published_at = article.get("publishedAt")
            description = _clean_text(article.get("description"))
            items.append(_enrich_item_context({
                "title": title,
                "source": article.get("source", {}).get("name", "NewsAPI"),
                "url": article.get("url", ""),
                "published_at": published_at,
                "captured_at": captured_at,
                "weight": 1.3,
                "provider": "newsapi",
                "summary": description,
                "description": description,
            }))
        logging.info(f"NewsAPI aportó {len(items)} titulares.")
        return items
    except Exception as exc:
        if raise_errors:
            raise
        logging.warning("Error al consultar NewsAPI: %s", type(exc).__name__)
        return []


def _parse_rss_feed(feed_url: str, timeout: float = 4.0):
    """Lee un RSS con tope de tiempo; feedparser.parse(url) no tiene timeout."""
    response = requests.get(
        feed_url,
        timeout=timeout,
        headers={"User-Agent": "NEXUS/1.0"},
    )
    response.raise_for_status()
    return feedparser.parse(response.content)


NEWS_CACHE_TTL_SECONDS = 600
_RSS_POOL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="nexus-rss")
_NEWSAPI_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nexus-newsapi")
_NEWS_CACHE_LOCK = Lock()
# Solo se usa una combinación habitualmente; el límite evita conservar historiales
# completos por cada variante de parámetros.
_NEWS_CACHE: dict[tuple[Any, ...], tuple[float, list[dict[str, Any]]]] = {}
_MAX_CACHE_KEYS = 4


def _with_budget(fetch, deadline: float | None, cap: float, *args, **kwargs):
    started = monotonic()
    timeout = cap if deadline is None else min(cap, deadline - started)
    if timeout <= 0:
        return None, 0.0, "skipped", None
    try:
        value = fetch(*args, timeout=timeout, **kwargs)
        return value, 1000 * (monotonic() - started), "ok", None
    except Exception as exc:
        # No devolver el texto: algunas excepciones incluyen credenciales en su URL.
        return None, 1000 * (monotonic() - started), "error", type(exc).__name__


def _record_news_source(
    name: str, *, status: str, duration_ms: float, items: int,
    error_type: str | None = None, cached_at_utc: str | None = None,
) -> None:
    if _record_source is not None:
        try:
            _record_source(name, status=status, duration_ms=duration_ms, items=items,
                           error_type=error_type, cached_at_utc=cached_at_utc)
        except Exception as exc:
            logging.debug("Diagnóstico de noticias no disponible: %s", type(exc).__name__)


def _record_cached_news(rows: list[dict[str, Any]]) -> None:
    counts: dict[str, tuple[int, str | None]] = {}
    for row in rows:
        name = "newsapi" if row.get("provider") == "newsapi" else f"rss:{row.get('source') or 'RSS'}"
        count, captured = counts.get(name, (0, row.get("captured_at")))
        counts[name] = (count + 1, captured)
    for name, (count, captured) in counts.items():
        _record_news_source(name, status="cached", duration_ms=0, items=count, cached_at_utc=captured)


def _news_from_cache(rows: list[dict[str, Any]]) -> List[Dict[str, Any]]:
    """No cambiar captured_at ni congelar el peso al cruzar el umbral de recencia."""
    result = deepcopy(rows)
    for row in result:
        base_weight = row.pop("_rss_base_weight", None)
        if base_weight is not None:
            row["weight"] = base_weight * _recency_weight(row.get("published_at"))
    return result


def fetch_news_items(
    max_per_feed: int = 10, *, budget_seconds: float | None = 12.0, force_refresh: bool = False,
) -> List[Dict[str, Any]]:
    """Descarga concurrente acotada; las vistas reutilizan noticias hasta diez minutos."""
    started = monotonic()
    deadline = None if budget_seconds is None else started + max(0.5, float(budget_seconds))
    feeds = tuple(
        (url, _feed_name(config), _feed_weight(config))
        for config in RSS_FEEDS if (url := _feed_url(config))
    ) if feedparser is not None else ()
    key = (max_per_feed, feeds, bool(NEWSAPI_KEY))
    with _NEWS_CACHE_LOCK:
        cached = _NEWS_CACHE.get(key)
    if not force_refresh and cached is not None and started - cached[0] < NEWS_CACHE_TTL_SECONDS:
        if _record_source is not None:
            _record_cached_news(cached[1])
        return _news_from_cache(cached[1])

    if feedparser is None:
        logging.warning("feedparser no instalado. Ejecuta: pip install feedparser")

    # Una cola propia reserva capacidad para NewsAPI incluso cuando todos los RSS
    # ocupan su grupo. El tiempo de espera del llamador no depende del de cierre
    # de los workers: solicitudes que siguen en red no se esperan al acabar.
    captured_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    api_future = _NEWSAPI_POOL.submit(_with_budget, _fetch_newsapi_items, deadline, 10.0, raise_errors=True)
    rss_futures = [
        _RSS_POOL.submit(_with_budget, _parse_rss_feed, deadline, 4.0, url)
        for url, _, _ in feeds
    ]
    completed, pending = wait(
        [api_future, *rss_futures],
        timeout=None if deadline is None else max(0.0, deadline - monotonic()),
    )
    for task in pending:
        task.cancel()
    if pending:
        logging.info("Presupuesto de noticias agotado; se omiten fuentes pendientes.")

    def source_result(task: Future, name: str):
        if task not in completed:
            result = None, 1000 * (monotonic() - started), "skipped", "Deadline"
        else:
            result = task.result()
        if result[2] == "error":
            logging.warning("Error al leer %s: %s", name, result[3])
        return result

    rss_items: list[dict[str, Any]] = []
    seen: set[str] = set()
    # El orden editorial y la precedencia de los duplicados no dependen de qué
    # petición termine antes.
    for (_, source, base_weight), task in zip(feeds, rss_futures):
        name = f"rss:{source}"
        feed, duration, status, error = source_result(task, name)
        if feed is None:
            _record_news_source(name, status=status, duration_ms=duration, items=0, error_type=error)
            continue
        previous_count = len(rss_items)
        try:
            for entry in feed.entries[:max_per_feed]:
                title = entry.get("title", "").strip()
                if not title or not _is_relevant_item(title, source):
                    continue
                title_key = _normalize_title(title)
                if title_key in seen:
                    continue
                seen.add(title_key)
                rss_items.append(_enrich_item_context({
                    "title": title,
                    "source": source,
                    "url": entry.get("link", ""),
                    "published_at": _parse_published(entry),
                    "captured_at": captured_at,
                    "_rss_base_weight": base_weight,
                    "provider": "rss",
                    "summary": entry.get("summary"),
                    "description": entry.get("description"),
                }))
        except Exception as exc:
            logging.warning("Error al leer RSS %s: %s", source, type(exc).__name__)
            status, error = "partial" if len(rss_items) > previous_count else "error", type(exc).__name__
        _record_news_source(name, status=status, duration_ms=duration,
                            items=len(rss_items) - previous_count, error_type=error)

    api_rows, duration, status, error = source_result(api_future, "newsapi")
    api_items = api_rows or []
    _record_news_source("newsapi", status=status if NEWSAPI_KEY else "disabled",
                        duration_ms=duration, items=len(api_items), error_type=error)
    merged: list[dict[str, Any]] = []
    seen.clear()
    for item in api_items + rss_items:
        title_key = _normalize_title(item["title"])
        if title_key not in seen:
            seen.add(title_key)
            merged.append(item)
    rows = enrich_news_items_with_tone(_diversify_by_source(merged))
    logging.info("Se obtuvieron %s titulares únicos (%s NewsAPI + %s RSS).", len(rows), len(api_items), len(rss_items))
    if rows:
        with _NEWS_CACHE_LOCK:
            # Una actualización más antigua que termina tarde no pisa otra posterior.
            if started >= _NEWS_CACHE.get(key, (-1.0, []))[0]:
                if key not in _NEWS_CACHE and len(_NEWS_CACHE) >= _MAX_CACHE_KEYS:
                    del _NEWS_CACHE[min(_NEWS_CACHE, key=lambda item: _NEWS_CACHE[item][0])]
                _NEWS_CACHE[key] = (started, rows)
    return _news_from_cache(rows)


def fetch_headlines(max_per_feed: int = 10) -> List[str]:
    return [item["title"] for item in fetch_news_items(max_per_feed=max_per_feed)]


if __name__ == "__main__":
    print("Descargando titulares de noticias financieras...\n")
    for i, item in enumerate(fetch_news_items(), 1):
        print(f"  {i}. [{item['source']}] ({item['weight']:.2f}) {item['title']}")
