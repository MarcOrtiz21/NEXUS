"""
Dashboard web local para NEXUS (FastAPI).
"""

from __future__ import annotations

import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from itertools import chain
from pathlib import Path
from typing import Callable
from uuid import UUID

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response

import background_refresh
import engine_status
from gold_backtest import load_gold_backtest_report
from snapshot_transport import NativeSnapshotGZip
from source_quality_report import status_report
from chart_series import ChartSeriesUnavailable, chart_series_service
from config import WEB_DASHBOARD_HOST, WEB_DASHBOARD_PORT
from history_view import summarize_history
from paper_trading import summarize_paper_trading
from signal_track_record import evaluate_session_track_record
from snapshot_service import SnapshotBusyError, shadow_recording, snapshot_service
from user_settings import (
    NATIVE_SETTINGS_KEYS,
    native_settings_payload,
    normalize_watchlist,
    save_user_settings,
)

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    with engine_status.engine_log():
        yield


app = FastAPI(title="NEXUS Dashboard", version="1.18", lifespan=_lifespan)
app.add_middleware(NativeSnapshotGZip)

_STARTED_AT = time.time()
_STARTED_AT_UTC = datetime.fromtimestamp(_STARTED_AT, tz=timezone.utc).isoformat()
_CODE_ROOT = Path(__file__).resolve().parent


def code_changed_since_start(root: Path = _CODE_ROOT, started_at: float = _STARTED_AT) -> bool:
    """Indica si algún módulo Python cambió después de arrancar el motor."""
    for path in chain(root.glob("*.py"), (root / "risk_filters").glob("*.py"), (root / "research").glob("*.py")):
        try:
            if path.stat().st_mtime > started_at:
                return True
        except OSError:
            continue
    return False


def _build_live_snapshot() -> dict:
    snapshot = snapshot_service.get()
    market = snapshot.get("market") or {}
    calendar = snapshot.get("calendar") or {}
    news = snapshot.get("news") or {}
    return {
        "status": snapshot.get("status"),
        "alerts": (snapshot.get("alerts") or [])[:12],
        "decision": snapshot.get("decision") or {},
        "rotation": snapshot.get("rotation") or {},
        "calendar": {
            "should_block": calendar.get("should_block"),
            "block_hours": calendar.get("block_hours"),
            "next_event": calendar.get("next_event"),
        },
        "market": market,
        "global_markets": snapshot.get("global_markets") or {},
        "news_count": news.get("count", 0),
        "news_items": (news.get("items") or [])[:24],
        "news_sources": news.get("sources") or [],
    }


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    return """
<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8" />
  <title>NEXUS Dashboard</title>
  <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
  <style>
    body { font-family: Menlo, monospace; background:#05070B; color:#D7DEE9; margin:0; padding:24px; }
    .grid { display:grid; grid-template-columns: repeat(auto-fit,minmax(280px,1fr)); gap:16px; }
    .card { background:#0B0F17; border:1px solid #293245; border-radius:10px; padding:16px; }
    h1 { color:#3ED6FF; margin-bottom:8px; }
    h2 { color:#8D9BB0; font-size:14px; margin-top:0; }
    .metric { font-size:28px; color:#36C26A; }
    .sub { color:#8D9BB0; font-size:12px; margin-top:6px; }
    canvas { background:#101625; border-radius:8px; padding:8px; width:100% !important; }
    .charts { display:grid; grid-template-columns: repeat(auto-fit,minmax(420px,1fr)); gap:16px; margin-top:16px; }
  </style>
</head>
<body>
  <h1>NEXUS Dashboard</h1>
  <p id="refreshNotice" class="sub" role="status"></p>
  <div class="grid">
    <div class="card"><h2>Estado motor</h2><div id="status" class="metric">—</div><div id="calendar" class="sub"></div></div>
    <div class="card"><h2>Diagnóstico macro</h2><div id="macroAction" class="metric">—</div><div id="score" class="sub"></div></div>
    <div class="card"><h2>Señal operativa</h2><div id="opsAction" class="metric">—</div><div id="confidence" class="sub"></div></div>
    <div class="card"><h2>Paper vs SPY</h2><div id="paper"></div></div>
  </div>
  <div class="charts">
    <div class="card"><h2>Evolución del score</h2><canvas id="scoreChart" height="110"></canvas></div>
    <div class="card"><h2>VIX vs MA20</h2><canvas id="vixChart" height="110"></canvas></div>
    <div class="card"><h2>Curva 2Y-10Y (pp)</h2><canvas id="curveChart" height="110"></canvas></div>
    <div class="card"><h2>Rotación sectorial 1M</h2><canvas id="rotationChart" height="110"></canvas></div>
    <div class="card"><h2>Cambios de señal</h2><canvas id="signalChart" height="110"></canvas></div>
    <div class="card"><h2>Track record (macro COMPRAR)</h2><div id="trackRecord" class="sub"></div></div>
  </div>
  <script>
    let scoreChart, vixChart, curveChart, rotationChart, signalChart;
    let refreshing = false;
    const vixHistory = [];
    const curveHistory = [];

    function pushHistory(arr, value, max=30) {
      if (value === null || value === undefined) return;
      arr.push(Number(value));
      if (arr.length > max) arr.shift();
    }

    async function fetchDashboardJSON(path) {
      const response = await fetch(path);
      if (response.ok) return response.json();
      if (path === '/api/live' && response.status === 503) {
        const payload = await response.json().catch(() => null);
        if (payload?.error === 'snapshot_busy') {
          throw Object.assign(new Error('Motor ocupado'), { code: 'snapshot_busy' });
        }
      }
      throw new Error(`HTTP ${response.status}`);
    }

    async function refresh() {
      if (refreshing) return;
      refreshing = true;
      const notice = document.getElementById('refreshNotice');
      try {
        const [live, history, paper, track] = await Promise.all([
          fetchDashboardJSON('/api/live'),
          fetchDashboardJSON('/api/history'),
          fetchDashboardJSON('/api/paper'),
          fetchDashboardJSON('/api/track-record'),
        ]);
        renderDashboard(live, history, paper, track);
        notice.textContent = '';
      } catch (error) {
        notice.textContent = error?.code === 'snapshot_busy'
          ? 'Motor ocupado. Esta consulta no actualizó los datos.'
          : 'No se pudo actualizar el panel.';
      } finally {
        refreshing = false;
      }
    }

    function renderDashboard(live, history, paper, track) {
      document.getElementById('status').textContent = live.status;
      document.getElementById('calendar').textContent = live.calendar.should_block
        ? `Calendario: bloqueo ${live.calendar.block_hours}h`
        : (live.calendar.next_event ? 'Próximo evento macro registrado' : 'Sin bloqueo calendario');
      document.getElementById('macroAction').textContent = live.decision.macro_action || live.decision.action;
      document.getElementById('score').textContent = `Score ${live.decision.score}/100`;
      document.getElementById('opsAction').textContent = live.decision.operational_action || live.decision.action;
      document.getElementById('confidence').textContent = `Confianza: ${live.decision.confidence}`;

      document.getElementById('paper').innerHTML = [
        `NEXUS: ${paper.total_return_pct}%`,
        `SPY B&H: ${paper.benchmark_return_pct}%`,
        `Alpha: ${paper.alpha_vs_spy_pct}%`,
        `Valor: $${Number(paper.portfolio.current_value).toLocaleString()}`,
      ].map(x => `<div>${x}</div>`).join('');

      pushHistory(vixHistory, live.market.VIX);
      pushHistory(curveHistory, live.market.Yield_Curve_Spread);

      const labels = history.score_timeline.map(p => (p.captured_at || '').slice(0, 16));
      const scores = history.score_timeline.map(p => p.score);
      const macroActions = history.score_timeline.map(p => p.macro_action || p.action);
      const opsActions = history.score_timeline.map(p => p.operational_action || p.action);
      const divergences = macroActions.map((m, i) => m !== opsActions[i] ? 1 : 0);

      if (!scoreChart) {
        scoreChart = new Chart(document.getElementById('scoreChart'), {
          type: 'line',
          data: { labels, datasets: [{ label: 'Score', data: scores, borderColor:'#3ED6FF', tension:0.2 }] },
          options: { scales: { y: { min: 0, max: 100 } } }
        });
      } else {
        scoreChart.data.labels = labels; scoreChart.data.datasets[0].data = scores; scoreChart.update();
      }

      const vixLabels = vixHistory.map((_, i) => i + 1);
      if (!vixChart) {
        vixChart = new Chart(document.getElementById('vixChart'), {
          type: 'line',
          data: { labels: vixLabels, datasets: [
            { label: 'VIX', data: vixHistory, borderColor:'#EF4F68', tension:0.2 },
            { label: 'MA20 ref', data: vixHistory.map(() => live.market.VIX_MA20), borderColor:'#8D9BB0', borderDash:[4,4], tension:0.2 },
          ]},
          options: { scales: { y: { beginAtZero: false } } }
        });
      } else {
        vixChart.data.labels = vixLabels;
        vixChart.data.datasets[0].data = vixHistory;
        vixChart.data.datasets[1].data = vixHistory.map(() => live.market.VIX_MA20);
        vixChart.update();
      }

      if (!curveChart) {
        curveChart = new Chart(document.getElementById('curveChart'), {
          type: 'bar',
          data: { labels: curveHistory.map((_, i) => i + 1), datasets: [{ label: '2Y-10Y', data: curveHistory, backgroundColor:'#F7C948' }] },
          options: { scales: { y: { beginAtZero: false } } }
        });
      } else {
        curveChart.data.labels = curveHistory.map((_, i) => i + 1);
        curveChart.data.datasets[0].data = curveHistory;
        curveChart.update();
      }

      const rotLabels = ['Leaders', 'Receivers'];
      const rotValues = [live.rotation.leaders_avg_1m || 0, live.rotation.receivers_avg_1m || 0];
      if (!rotationChart) {
        rotationChart = new Chart(document.getElementById('rotationChart'), {
          type: 'bar',
          data: { labels: rotLabels, datasets: [{ label: '1M %', data: rotValues, backgroundColor:['#36C26A','#3ED6FF'] }] },
        });
      } else {
        rotationChart.data.datasets[0].data = rotValues;
        rotationChart.update();
      }

      if (!signalChart) {
        signalChart = new Chart(document.getElementById('signalChart'), {
          type: 'bar',
          data: { labels, datasets: [{ label: 'Macro≠Ops', data: divergences, backgroundColor:'#EF4F68' }] },
          options: { scales: { y: { min: 0, max: 1, ticks: { stepSize: 1 } } } }
        });
      } else {
        signalChart.data.labels = labels;
        signalChart.data.datasets[0].data = divergences;
        signalChart.update();
      }

      const tr = Object.values(track.forward_horizons ?? {}).map(h =>
        `${h.forward_sessions} sesiones: ${h.macro_buy_hit_rate_pct == null ? '—' : h.macro_buy_hit_rate_pct + '%'} · `
        + `${h.sample_size} evaluadas, ${h.independent_sample_size} no solapadas, ${h.pending_count} pendientes`
      ).join(' | ') || track.message;
      document.getElementById('trackRecord').textContent = tr;
    }
    refresh();
    setInterval(refresh, 60000);
  </script>
</body>
</html>
"""


def _snapshot_busy_response(exc: SnapshotBusyError) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={
            "error": "snapshot_busy",
            "retry_after_seconds": exc.retry_after_seconds,
            "detail": str(exc),
        },
        headers={"Retry-After": str(exc.retry_after_seconds)},
    )


def _snapshot_response(build: Callable[[], dict]) -> JSONResponse:
    try:
        snapshot = build()
    except SnapshotBusyError as exc:
        return _snapshot_busy_response(exc)
    except TimeoutError:
        # El cálculo llegó a ejecutarse y agotó su plazo: no es contención.
        return JSONResponse(
            status_code=504,
            content={"error": "snapshot_timeout", "detail": "El cálculo del motor agotó su tiempo de espera."},
        )
    return JSONResponse(snapshot)


@app.get("/api/live")
def api_live() -> JSONResponse:
    return _snapshot_response(_build_live_snapshot)


@app.get("/api/native")
def api_native(cached_only: bool = False) -> Response:
    """El modo de seguimiento no recalcula aunque haya vencido el TTL."""
    if cached_only:
        current = snapshot_service.peek_current()
        response = JSONResponse(current) if current is not None else Response(status_code=204)
        response.headers["Cache-Control"] = "no-store"
        return response
    return _snapshot_response(snapshot_service.get)


@app.get("/api/native/version")
def api_native_version() -> JSONResponse:
    return JSONResponse(snapshot_service.version(), headers={"Cache-Control": "no-store"})


@app.get("/api/native/gold/backtest")
def api_native_gold_backtest() -> JSONResponse:
    """Informe detallado bajo demanda; nunca vuelve a ejecutar el backtest."""
    return JSONResponse(load_gold_backtest_report())


@app.get("/api/native/chart/{ticker}")
def api_native_chart(
    ticker: str,
    refresh: bool = False,
    interval: str = "1d",
    range: str = "1y",
) -> JSONResponse:
    """Serie OHLCV bajo demanda; intervalo y rango son independientes."""
    try:
        return JSONResponse(
            chart_series_service.get(
                ticker,
                interval=interval,
                range_name=range,
                force=refresh,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ChartSeriesUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.post("/api/native/watchlist")
def api_watchlist(payload: dict) -> JSONResponse:
    tickers = normalize_watchlist((payload or {}).get("tickers"))
    saved = save_user_settings({"watchlist": tickers})
    return JSONResponse({"watchlist": saved.get("watchlist") or tickers})


@app.post("/api/native/settings")
def api_native_settings(payload: dict) -> JSONResponse:
    updates = {key: payload[key] for key in NATIVE_SETTINGS_KEYS if key in (payload or {})}
    saved = save_user_settings(updates)
    snapshot_service.invalidate()
    return JSONResponse({"settings": native_settings_payload(saved)})


@app.get("/api/native/refresh")
@app.post("/api/native/refresh")
def api_native_refresh(attempt_id: UUID | None = None, automatic: bool = False) -> JSONResponse:
    """Igual que /api/native pero persistiendo snapshot en historial."""
    return _snapshot_response(
        lambda: snapshot_service.get(force=True, export=True, attempt_id=attempt_id, automatic=automatic)
    )


@app.get("/api/native/refresh/latest")
def api_native_refresh_latest(attempt_id: UUID | None = None) -> Response:
    """Consulta una captura en memoria. Un 204 no certifica que no se haya escrito en disco."""
    try:
        snapshot = snapshot_service.peek_exported(attempt_id=attempt_id)
    except SnapshotBusyError as exc:
        response = _snapshot_busy_response(exc)
    else:
        response = Response(status_code=204) if snapshot is None else JSONResponse(snapshot)
    response.headers["Cache-Control"] = "no-store"
    if attempt_id is not None:
        response.headers["X-Nexus-Refresh-Id"] = str(attempt_id)
    return response


@app.get("/api/history")
def api_history() -> JSONResponse:
    return JSONResponse(summarize_history(limit=100))


@app.get("/api/paper")
def api_paper() -> JSONResponse:
    return JSONResponse(summarize_paper_trading(limit=50))


@app.get("/api/track-record")
def api_track_record() -> JSONResponse:
    return JSONResponse(evaluate_session_track_record(include_samples=True))


@app.get("/api/status")
def api_status() -> JSONResponse:
    return JSONResponse({
        **snapshot_service.progress.snapshot(),
        **status_report(snapshot_service.peek_current()),
        "sources": engine_status.source_status(),
        "scheduled_refresh": engine_status.last_scheduled(background_refresh.LOCK_FILE),
        "shadow_recording": shadow_recording.status(),
    }, headers={"Cache-Control": "no-store"})


@app.get("/api/health")
def api_health() -> JSONResponse:
    return JSONResponse({
        "ok": True,
        "service": "nexus",
        "version": "1.18",
        "pid": os.getpid(),
        "project_root": str(_CODE_ROOT),
        "started_at_utc": _STARTED_AT_UTC,
        "code_stale": code_changed_since_start(),
        "capabilities": {
            "rotation_companies": True,
            "gold_outlook": True,
            "gold_history": True,
            "gold_backtest_point_in_time": True,
            "gold_cftc_positioning": True,
            "gold_official_demand": True,
            "gold_etf_market_proxy": True,
            "gold_etf_holdings_gld": True,
            "gold_temporal_audit": True,
            "gold_live_calibration": True,
            "gold_revision_diagnostics": True,
            "gold_backtest_uncertainty": True,
            "gold_prospective_experiment": True,
            "native_settings": True,
            "shared_snapshot_cache": True,
        },
    })


def main() -> None:
    import uvicorn
    uvicorn.run("web_dashboard:app", host=WEB_DASHBOARD_HOST, port=WEB_DASHBOARD_PORT, reload=False)


if __name__ == "__main__":
    main()
