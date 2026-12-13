import asyncio
import json
import shutil
import subprocess
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from uuid import uuid4

import web_dashboard
from snapshot_service import MAX_RECOVERABLE_REFRESHES, SnapshotService


def _asgi_request(app, method: str, path: str) -> tuple[int, dict[str, str], dict]:
    """Ejecuta una petición HTTP contra la app ASGI sin depender de httpx ni sockets."""
    path, _, query = path.partition("?")

    async def _run():
        sent = False
        status = 0
        headers: dict[str, str] = {}
        chunks: list[bytes] = []

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": b"", "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                for key, value in message.get("headers", []):
                    headers[key.decode("latin1").lower()] = value.decode("latin1")
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("ascii"),
            "query_string": query.encode("ascii"),
            "headers": [],
            "client": ("127.0.0.1", 0),
            "server": ("127.0.0.1", 8765),
        }
        await app(scope, receive, send)
        body = b"".join(chunks)
        payload = json.loads(body) if body else {}
        return status, headers, payload

    return asyncio.run(_run())


class NativeVersionTests(unittest.TestCase):
    def test_version_and_cached_only_never_rebuild_even_when_ttl_expires(self):
        calls = []
        def builder(**kwargs):
            calls.append(kwargs)
            return {"captured_at_utc": str(len(calls)), "audit": {"snapshot_hash": "A" if len(calls) < 3 else "B"}}

        service = SnapshotService(builder=builder, ttl_seconds=0)
        with mock.patch.object(web_dashboard, "snapshot_service", service):
            def version():
                code, headers, payload = _asgi_request(web_dashboard.app, "GET", "/api/native/version")
                self.assertEqual(code, 200)
                self.assertEqual(headers["cache-control"], "no-store")
                return payload
            self.assertIsNone(version()["snapshot_hash"])
            self.assertEqual(_asgi_request(web_dashboard.app, "GET", "/api/native?cached_only=true")[0], 204)
            self.assertFalse(calls)
            service.get(force=True)
            self.assertEqual(version()["snapshot_hash"], "A")
            service.get(force=True)
            self.assertEqual(version()["snapshot_hash"], "A")
            self.assertEqual(version()["captured_at_utc"], "2")
            with mock.patch("snapshot_service.emit_event") as event:
                service.get(force=True, export=True, automatic=True)
                event.assert_called_once_with("ready")
            self.assertEqual(version()["snapshot_hash"], "B")
            cached = _asgi_request(web_dashboard.app, "GET", "/api/native?cached_only=true")[2]
            self.assertEqual(cached["captured_at_utc"], "3")
            self.assertEqual(len(calls), 3)
            service.invalidate()
            self.assertIsNone(version()["snapshot_hash"])

    def test_version_is_nonblocking_during_a_build_and_no_ready_on_failure(self):
        from engine_status import enter_phase
        def builder(**kwargs):
            enter_phase("companies")
            _, _, version = _asgi_request(web_dashboard.app, "GET", "/api/native/version")
            self.assertTrue(version["building"])
            self.assertEqual(version["phase"], "companies")
            raise TimeoutError()
        service = SnapshotService(builder=builder)
        with mock.patch.object(web_dashboard, "snapshot_service", service), \
             mock.patch("snapshot_service.emit_event") as event:
            self.assertEqual(_asgi_request(web_dashboard.app, "POST", "/api/native/refresh?automatic=true")[0], 504)
            self.assertFalse(_asgi_request(web_dashboard.app, "GET", "/api/native/version")[2]["building"])
            event.assert_not_called()

    def test_content_hash_ignores_reconstruction_but_not_price_quality_or_settings(self):
        from native_api import native_content_hash
        snapshot = {"captured_at_utc": "a", "audit": {"exported": False},
                    "assets": {"SPY": {"price": 120}}, "settings": {"refresh_interval_seconds": 300},
                    "freshness": {"layers": [{"id":"market", "status":"OK", "age_seconds":10}]}}
        initial = native_content_hash(snapshot)
        snapshot["captured_at_utc"] = "b"
        snapshot["freshness"]["layers"][0]["age_seconds"] = 15
        self.assertEqual(initial, native_content_hash(snapshot))
        for row, key, value in [(snapshot["assets"]["SPY"], "price", 121),
                                (snapshot["settings"], "refresh_interval_seconds", 60),
                                (snapshot["freshness"]["layers"][0], "status", "STALE")]:
            with mock.patch.dict(row, {key: value}):
                self.assertNotEqual(initial, native_content_hash(snapshot))


class TrackRecordEndpointTests(unittest.TestCase):
    def test_details_show_exact_targets_and_pending_without_extra_snapshots(self):
        rows = [{"captured_at": "2026-11-23T12:00:00+00:00", "action": "COMPRAR"}]
        prices = {"fetched_at": "2026-12-02T22:00:00Z",
                  "points": [{"date": "2026-11-23", "close": 100}, {"date": "2026-12-01", "close": 102}]}
        with mock.patch("signal_track_record.iter_history_jsonl", return_value=rows), \
                mock.patch("signal_track_record.to_utc", return_value=datetime.fromisoformat(prices["fetched_at"])), \
                mock.patch("chart_series.chart_series_service.daily_for_report", return_value=prices):
            status, _, data = _asgi_request(web_dashboard.app, "GET", "/api/track-record")
        self.assertEqual(status, 200)
        self.assertEqual(data["samples"][0]["target_session"], "2026-12-01")
        self.assertEqual(data["samples"][0]["spy_forward_return_pct"], 2)
        self.assertEqual(data["forward_horizons"]["20"]["pending_samples"][0]["reason"], "not_mature")


class WebDashboardBusyTests(unittest.TestCase):
    def test_busy_without_cache_returns_503_with_retry_after_and_no_second_build(self):
        started = threading.Event()
        release = threading.Event()
        calls: list[bool] = []

        def blocked_builder(*, export=False):
            calls.append(export)
            started.set()
            release.wait(2)
            return {
                "captured_at_utc": "2026-11-23T21:00:00+00:00",
                "status": "HEALTHY",
                "alerts": [],
                "decision": {},
                "rotation": {},
                "calendar": {},
                "market": {},
                "news": {"count": 0, "items": [], "sources": []},
            }

        service = SnapshotService(
            builder=blocked_builder,
            ttl_seconds=60,
            busy_wait_seconds=0.05,
        )
        worker = threading.Thread(target=lambda: service.get(force=True, export=True))
        worker.start()
        self.assertTrue(started.wait(1))

        try:
            with mock.patch.object(web_dashboard, "snapshot_service", service):
                for method, path in (
                    ("GET", "/api/native"),
                    ("GET", "/api/native/refresh"),
                    ("POST", "/api/native/refresh"),
                    ("GET", "/api/live"),
                ):
                    status, headers, payload = _asgi_request(web_dashboard.app, method, path)
                    self.assertEqual(status, 503, f"{method} {path}")
                    self.assertEqual(headers.get("retry-after"), "10", f"{method} {path}")
                    self.assertEqual(payload.get("error"), "snapshot_busy", f"{method} {path}")
                    self.assertEqual(payload.get("retry_after_seconds"), 10, f"{method} {path}")
        finally:
            release.set()
            worker.join(timeout=2)

        self.assertFalse(worker.is_alive())
        self.assertEqual(calls, [True])

    def test_busy_with_cache_serves_reads_but_rejects_second_refresh_with_503(self):
        started = threading.Event()
        release = threading.Event()
        calls: list[bool] = []

        def builder(*, export=False):
            calls.append(export)
            if len(calls) == 1:
                return {"captured_at_utc": "2026-11-23T20:00:00+00:00", "sequence": 1}
            started.set()
            release.wait(2)
            return {"captured_at_utc": "2026-11-23T21:00:00+00:00", "sequence": 2}

        service = SnapshotService(
            builder=builder,
            ttl_seconds=0,
            cached_wait_seconds=0.05,
            busy_wait_seconds=0.05,
        )
        initial = service.get()
        self.assertEqual(initial["sequence"], 1)

        worker_result: dict = {}

        def run_refresh():
            worker_result["snapshot"] = service.get(force=True, export=True)

        worker = threading.Thread(target=run_refresh)
        worker.start()
        self.assertTrue(started.wait(1))

        try:
            with mock.patch.object(web_dashboard, "snapshot_service", service):
                read_status, _, read_payload = _asgi_request(web_dashboard.app, "GET", "/api/native")
                self.assertEqual(read_status, 200)
                self.assertEqual(read_payload["sequence"], 1)

                for method in ("GET", "POST"):
                    status, headers, payload = _asgi_request(
                        web_dashboard.app, method, "/api/native/refresh"
                    )
                    self.assertEqual(status, 503, f"{method} /api/native/refresh")
                    self.assertEqual(headers.get("retry-after"), "10")
                    self.assertEqual(payload.get("error"), "snapshot_busy")
                    self.assertEqual(payload.get("retry_after_seconds"), 10)
        finally:
            release.set()
            worker.join(timeout=2)

        self.assertFalse(worker.is_alive())
        self.assertEqual(worker_result["snapshot"]["sequence"], 2)
        self.assertEqual(calls, [False, True])

    def test_builder_timeout_is_not_reported_as_contention(self):
        calls = []

        def builder(*, export=False):
            calls.append(export)
            raise TimeoutError("detalle interno de la fuente")

        service = SnapshotService(builder=builder)
        with mock.patch.object(web_dashboard, "snapshot_service", service):
            for method, path in (
                ("GET", "/api/native"),
                ("GET", "/api/native/refresh"),
                ("POST", "/api/native/refresh"),
                ("GET", "/api/live"),
            ):
                with self.subTest(method=method, path=path):
                    status, headers, payload = _asgi_request(web_dashboard.app, method, path)
                    self.assertEqual(status, 504)
                    self.assertNotIn("retry-after", headers)
                    self.assertEqual(payload.get("error"), "snapshot_timeout")
                    self.assertNotIn("detalle interno", payload.get("detail", ""))
        self.assertEqual(calls, [False, True, True, False])

    @unittest.skipUnless(shutil.which("node"), "Node ejecuta el script del panel sin navegador")
    def test_dashboard_preserves_reading_after_busy_and_recovers(self):
        script = Path(__file__).with_name("web_dashboard_check.cjs")
        result = subprocess.run(
            ["node", str(script)],
            input=web_dashboard.home(),
            encoding="utf-8",
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_refresh_latest_checks_completed_export_without_starting_new_build(self):
        started = threading.Event()
        release = threading.Event()
        calls: list[bool] = []

        def builder(*, export=False):
            calls.append(export)
            if not export:
                return {
                    "captured_at_utc": "2026-11-24T10:05:00+00:00",
                    "audit": {"exported": False},
                    "sequence": len(calls),
                }
            started.set()
            release.wait(2)
            return {
                "captured_at_utc": "2026-11-24T10:06:00+00:00",
                "audit": {"exported": True},
                "sequence": len(calls),
            }

        service = SnapshotService(builder=builder, ttl_seconds=0)
        with mock.patch.object(web_dashboard, "snapshot_service", service):
            # Antes de cualquier refresco: 204 y 0 ejecuciones del constructor.
            status, _, payload = _asgi_request(web_dashboard.app, "GET", "/api/native/refresh/latest")
            self.assertEqual(status, 204)
            self.assertEqual(payload, {})
            self.assertEqual(calls, [])

            # Una lectura ordinaria construye snapshot no persistido, pero /refresh/latest sigue en 204.
            read_status, _, read_payload = _asgi_request(web_dashboard.app, "GET", "/api/native")
            self.assertEqual(read_status, 200)
            self.assertEqual(read_payload["sequence"], 1)
            status, _, _ = _asgi_request(web_dashboard.app, "GET", "/api/native/refresh/latest")
            self.assertEqual(status, 204)
            self.assertEqual(calls, [False])

            # Mientras corre un refresco completo: 503 snapshot_busy con Retry-After y sin nuevo cálculo.
            worker = threading.Thread(target=lambda: service.get(force=True, export=True))
            worker.start()
            self.assertTrue(started.wait(1))
            try:
                status, headers, payload = _asgi_request(
                    web_dashboard.app, "GET", "/api/native/refresh/latest"
                )
                self.assertEqual(status, 503)
                self.assertEqual(headers.get("retry-after"), "10")
                self.assertEqual(payload.get("error"), "snapshot_busy")
                self.assertEqual(payload.get("retry_after_seconds"), 10)
            finally:
                release.set()
                worker.join(timeout=2)

            # Tras terminar el refresco: devuelve 200 con esa captura persistida sin llamar de nuevo al builder,
            # incluso si otra lectura ordinaria se ejecuta después.
            read_again, _, _ = _asgi_request(web_dashboard.app, "GET", "/api/native")
            self.assertEqual(read_again, 200)
            status, _, payload = _asgi_request(web_dashboard.app, "GET", "/api/native/refresh/latest")
            self.assertEqual(status, 200)
            self.assertEqual(payload["captured_at_utc"], "2026-11-24T10:06:00+00:00")
            self.assertTrue(payload["audit"]["exported"])
            self.assertEqual(payload["sequence"], 2)
            self.assertEqual(calls, [False, True, False])

    def test_refresh_lookup_matches_attempt_despite_other_refreshes(self):
        attempt, other, replacement = uuid4(), uuid4(), uuid4()
        calls = []
        started, release = threading.Event(), threading.Event()

        def builder(*, export=False):
            calls.append(export)
            if len(calls) == 2:
                started.set()
                if not release.wait(3):
                    raise TimeoutError()
            return {"sequence": len(calls), "audit": {"exported": export}}

        def lookup(identifier):
            return _asgi_request(web_dashboard.app, "GET", f"/api/native/refresh/latest?attempt_id={identifier}")

        def start(identifier):
            return _asgi_request(web_dashboard.app, "POST", f"/api/native/refresh?attempt_id={identifier}")

        service = SnapshotService(builder=builder)
        with mock.patch.object(web_dashboard, "snapshot_service", service):
            self.assertEqual(start(other)[2]["sequence"], 1)
            self.assertEqual(lookup(attempt)[0], 204)
            completed = []
            worker = threading.Thread(target=lambda: completed.append(start(attempt)))
            worker.start()
            try:
                self.assertTrue(started.wait(1))
                status, headers, _ = lookup(attempt)
                self.assertEqual(status, 503)
                self.assertEqual(headers["retry-after"], "10")
                self.assertEqual(headers["x-nexus-refresh-id"], str(attempt))
                self.assertEqual(headers["cache-control"], "no-store")
                self.assertEqual(lookup(replacement)[0], 204)
                self.assertEqual(lookup(other)[2]["sequence"], 1)
            finally:
                release.set()
                worker.join(timeout=2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(completed[0][0], 200)
            self.assertEqual(completed[0][2]["sequence"], 2)
            self.assertEqual(start(replacement)[2]["sequence"], 3)
            # Compatibilidad con clientes existentes que no envían identificador.
            self.assertEqual(_asgi_request(web_dashboard.app, "POST", "/api/native/refresh")[2]["sequence"], 4)
            status, headers, payload = lookup(attempt)
            self.assertEqual((status, payload["sequence"]), (200, 2))
            self.assertEqual(headers["x-nexus-refresh-id"], str(attempt))
            self.assertEqual(start(attempt)[2]["sequence"], 2)
            self.assertEqual(calls, [True] * 4)

    def test_refresh_attempt_history_is_bounded_and_invalidated(self):
        def builder(*, export=False):
            return {"audit": {"exported": export}}

        service = SnapshotService(builder=builder)
        keys = [uuid4() for _ in range(MAX_RECOVERABLE_REFRESHES + 1)]
        for key in keys:
            service.get(export=True, attempt_id=key)
        self.assertIsNone(service.peek_exported(attempt_id=keys[0]))
        self.assertIsNotNone(service.peek_exported(attempt_id=keys[-1]))
        with mock.patch.object(web_dashboard, "snapshot_service", service):
            status, headers, _ = _asgi_request(
                web_dashboard.app, "GET", f"/api/native/refresh/latest?attempt_id={keys[0]}"
            )
        # Ese intento sí terminó. El 204 solo refleja que salió de memoria.
        self.assertEqual(status, 204)
        self.assertEqual(headers["x-nexus-refresh-id"], str(keys[0]))
        service.invalidate()
        self.assertIsNone(service.peek_exported(attempt_id=keys[-1]))

    def test_refresh_can_return_504_after_writing_and_204_does_not_undo_it(self):
        attempt = uuid4()
        simulated_history = []

        def builder(*, export=False):
            if export:
                simulated_history.append(attempt)
            raise TimeoutError("fallo al preparar la respuesta después de escribir")

        service = SnapshotService(builder=builder)
        with mock.patch.object(web_dashboard, "snapshot_service", service):
            post_status, _, payload = _asgi_request(
                web_dashboard.app, "POST", f"/api/native/refresh?attempt_id={attempt}"
            )
            self.assertEqual(post_status, 504)
            self.assertEqual(payload["error"], "snapshot_timeout")

            status, headers, _ = _asgi_request(
                web_dashboard.app,
                "GET",
                f"/api/native/refresh/latest?attempt_id={attempt}",
            )
            self.assertEqual(status, 204)
            self.assertEqual(headers.get("x-nexus-refresh-id"), str(attempt))
            self.assertEqual(simulated_history, [attempt])


if __name__ == "__main__":
    unittest.main()
