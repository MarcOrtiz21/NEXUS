import threading
import unittest

from snapshot_service import SnapshotBusyError, SnapshotService


class SnapshotServiceTests(unittest.TestCase):
    def test_reuses_fresh_snapshot_and_force_rebuilds(self):
        calls = []

        def builder(*, export=False):
            calls.append(export)
            return {"sequence": len(calls), "export": export}

        service = SnapshotService(builder=builder, ttl_seconds=60)

        first = service.get()
        second = service.get()
        refreshed = service.get(force=True, export=True)

        self.assertIs(first, second)
        self.assertEqual(first["sequence"], 1)
        self.assertEqual(refreshed["sequence"], 2)
        self.assertEqual(calls, [False, True])

    def test_invalidate_marks_snapshot_for_rebuild(self):
        calls = []

        def builder(*, export=False):
            calls.append(True)
            return {"sequence": len(calls)}

        service = SnapshotService(builder=builder, ttl_seconds=60)
        first = service.get()
        service.invalidate()
        rebuilt = service.get()

        self.assertEqual(first["sequence"], 1)
        self.assertEqual(rebuilt["sequence"], 2)
        self.assertIsNot(first, rebuilt)
        self.assertEqual(len(calls), 2)

    def test_returns_previous_snapshot_when_rebuild_is_busy(self):
        started = threading.Event()
        release = threading.Event()
        calls = []

        def builder(*, export=False):
            calls.append(export)
            if len(calls) == 1:
                return {"n": 1}
            started.set()
            release.wait(2)
            return {"n": 2}

        service = SnapshotService(builder=builder, ttl_seconds=0)
        first = service.get()
        worker = threading.Thread(target=lambda: service.get(force=True))
        worker.start()
        self.assertTrue(started.wait(1))
        third = service.get()
        self.assertEqual(third["n"], 1)
        self.assertIs(third, first)
        release.set()
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())

    def test_forced_refresh_raises_busy_even_with_cached_snapshot(self):
        started = threading.Event()
        release = threading.Event()
        calls = []

        def builder(*, export=False):
            calls.append(export)
            if len(calls) == 1:
                return {"n": 1}
            started.set()
            release.wait(2)
            return {"n": 2}

        service = SnapshotService(builder=builder, ttl_seconds=60)
        cached = service.get()
        worker_result = {}

        def run_first_refresh():
            worker_result["snapshot"] = service.get(force=True, export=True)

        worker = threading.Thread(target=run_first_refresh)
        worker.start()
        self.assertTrue(started.wait(1))

        # Una lectura normal sigue sirviendo la caché disponible.
        self.assertIs(service.get(), cached)
        # Un segundo refresco completo no devuelve caché ni inicia otro cálculo.
        with self.assertRaises(SnapshotBusyError):
            service.get(force=True, export=True)

        release.set()
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(worker_result["snapshot"]["n"], 2)
        self.assertEqual(calls, [False, True])

    def test_forced_refresh_without_cache_fails_fast_and_does_not_queue_second_build(self):
        started = threading.Event()
        release = threading.Event()
        calls = []

        def builder(*, export=False):
            calls.append(export)
            started.set()
            release.wait(2)
            return {"n": len(calls)}

        service = SnapshotService(builder=builder, ttl_seconds=60)
        worker_result = {}

        def run_first_refresh():
            worker_result["snapshot"] = service.get(force=True, export=True)

        worker = threading.Thread(target=run_first_refresh)
        worker.start()
        self.assertTrue(started.wait(1))

        with self.assertRaises(SnapshotBusyError):
            service.get(force=True, export=True)

        release.set()
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(worker_result["snapshot"]["n"], 1)
        self.assertEqual(calls, [True])

    def test_read_without_cache_times_out_when_builder_is_blocked(self):
        started = threading.Event()
        release = threading.Event()

        def builder(*, export=False):
            started.set()
            release.wait(2)
            return {"n": 1}

        service = SnapshotService(builder=builder, ttl_seconds=60, busy_wait_seconds=0.05)
        worker = threading.Thread(target=lambda: service.get(force=True, export=True))
        worker.start()
        self.assertTrue(started.wait(1))

        with self.assertRaises(SnapshotBusyError):
            service.get()

        release.set()
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())

    def test_read_without_cache_waits_and_reuses_completed_build(self):
        started = threading.Event()
        release = threading.Event()
        calls = []

        def builder(*, export=False):
            calls.append(export)
            started.set()
            release.wait(2)
            return {"n": len(calls)}

        service = SnapshotService(builder=builder, ttl_seconds=60, busy_wait_seconds=2.0)
        worker = threading.Thread(target=lambda: service.get(force=True, export=True))
        worker.start()
        self.assertTrue(started.wait(1))

        reader_result = {}
        reader = threading.Thread(target=lambda: reader_result.setdefault("snapshot", service.get()))
        reader.start()
        release.set()
        worker.join(timeout=2)
        reader.join(timeout=2)

        self.assertFalse(worker.is_alive())
        self.assertFalse(reader.is_alive())
        self.assertEqual(reader_result["snapshot"]["n"], 1)
        self.assertEqual(calls, [True])

    def test_peek_exported_never_starts_build_and_ignores_plain_reads(self):
        calls = []

        def builder(*, export=False):
            calls.append(export)
            return {"sequence": len(calls), "audit": {"exported": export}}

        service = SnapshotService(builder=builder, ttl_seconds=0)
        # Sin capturas previas: devuelve None sin invocar builder.
        self.assertIsNone(service.peek_exported())
        self.assertEqual(calls, [])

        # Una lectura ordinaria no cuenta como captura persistida.
        read = service.get(force=False, export=False)
        self.assertEqual(read["sequence"], 1)
        self.assertIsNone(service.peek_exported())
        self.assertEqual(calls, [False])

        # Un refresco con export=True sí actualiza la captura persistida,
        # y una lectura posterior tras caducar el TTL no la reemplaza.
        exported = service.get(force=True, export=True)
        self.assertEqual(exported["sequence"], 2)
        read_after = service.get(force=False, export=False)
        self.assertEqual(read_after["sequence"], 3)
        self.assertIs(service.peek_exported(), exported)
        self.assertEqual(calls, [False, True, False])

        # invalidate() borra también el resultado persistido para no servir ajustes obsoletos.
        service.invalidate()
        self.assertIsNone(service.peek_exported())
        self.assertEqual(calls, [False, True, False])

    def test_peek_exported_raises_busy_while_refresh_is_running_and_returns_result_after(self):
        started = threading.Event()
        release = threading.Event()
        calls = []

        def builder(*, export=False):
            calls.append(export)
            if len(calls) == 1:
                return {"sequence": 1, "audit": {"exported": export}}
            started.set()
            release.wait(2)
            return {"sequence": 2, "audit": {"exported": export}}

        service = SnapshotService(builder=builder, ttl_seconds=60)
        first = service.get(force=True, export=True)
        self.assertIs(service.peek_exported(), first)

        worker = threading.Thread(target=lambda: service.get(force=True, export=True))
        worker.start()
        self.assertTrue(started.wait(1))

        # Mientras corre el segundo refresco, peek_exported informa ocupación sin devolver la caché vieja.
        with self.assertRaises(TimeoutError):
            service.peek_exported()

        release.set()
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        latest = service.peek_exported()
        self.assertIsNotNone(latest)
        self.assertEqual(latest["sequence"], 2)
        self.assertEqual(calls, [True, True])


if __name__ == "__main__":
    unittest.main()
