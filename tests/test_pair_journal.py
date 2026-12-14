"""Pruebas del diario optativo, con capturas inventadas y sin ejecutar servicios."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from decision_engine import DecisionEngine
from history_view import compact_history_row
from logic_engine import MarketStatus
from research import audit_pairs
from research import pair_journal as journal
from research.pair_capture import LocalShadowRecording, PairRecorder, observation
from research.series import ASSETS, CLOSES
from signal_track_record import evaluate_track_record, history_buy_scale
from tests.test_decision_engine import _base_data
from utils import build_snapshot, snapshot_signature

PRIVATE = "NO_GUARDAR_7D271"


def market(i=410):
    stamp = CLOSES[i] - timedelta(hours=1)
    data = _base_data()
    data.update(US10Y=4.7, _as_of=stamp.isoformat(), notes=PRIVATE, watchlist=[PRIVATE])
    for key in ["VIX"] + ["Assets." + k for k in ASSETS]:
        data["DataQuality"][key] = {
            "status": "OK", "captured_at": (stamp - timedelta(minutes=1)).isoformat(),
            "as_of": stamp.date().isoformat(), "detail": PRIVATE, "source": PRIVATE,
        }
    data["DataQuality"]["RotationCompanies." + PRIVATE] = {"status": "INVALID"}
    return stamp, data


def history(stamp, n=35):
    return [{"captured_at": (stamp - timedelta(days=5 * (n - i))).isoformat(),
             "macro_action": "COMPRAR", "operational_action": "COMPRAR",
             "prices": {"SPY": 150 - i}, "rationale": PRIVATE} for i in range(n)]


def inputs(i=410, status=MarketStatus.HEALTHY, *, data=None, rows=None, cal=None, **kw):
    stamp, default = market(i)
    if rows is None:
        rows = history(stamp)
    if cal is None:
        cal = evaluate_track_record(limit=80, rows=rows)
    scale, reason = history_buy_scale(cal)
    engine = DecisionEngine(data or default, status, [PRIVATE], history_scale=scale,
                            history_reason=reason, **kw)
    engine.trace_history = True
    cut = (stamp, tuple(row["captured_at"] for row in rows[-80:]))
    return engine, engine.evaluate(), cal, cut, stamp


def marker(stamp):
    return journal.seal({"captured_at": stamp.isoformat(), "schema": 1, "kind": "rejected",
                         "reason": "replica_discrepante"})


class TemporaryJournal(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "history" / journal.FILENAME


class TestPairCapture(TemporaryJournal):
    def test_exact_engine_pair_and_selected_fields_only(self):
        engine, actual, cal, cut, stamp = inputs()
        saved, state = deepcopy(actual), deepcopy(engine.data)
        row = observation(engine, actual, cal, cut, stamp)
        self.assertEqual(row["kind"], "pair")
        self.assertEqual(row["score_before_history"], 82)
        self.assertEqual(row["score_after_history"], 72)
        self.assertEqual(row["with_history"]["score"], actual.score)
        counter = DecisionEngine(state, MarketStatus.HEALTHY, []).evaluate()
        self.assertEqual(row["without_history"]["allocation"], counter.allocation)
        self.assertNotEqual(row["with_history"]["operational_action"], row["without_history"]["operational_action"])
        self.assertEqual(row["history_effective"]["5d"], {"buys": 34, "hit_pct": 0.0})
        self.assertEqual(row["history_effective"]["20d"], {"buys": 8, "hit_pct": 0.0})
        self.assertEqual(row["history_buy_scale"], 0.7)
        self.assertEqual(row["history_min_samples"], 30)
        self.assertEqual(row["applied_scale"], 0.7)
        self.assertEqual(saved, actual)
        self.assertEqual(state, engine.data)
        self.assertNotIn(PRIVATE, json.dumps(row))
        self.assertEqual(set(row["data_quality"]), {"Assets." + k for k in ASSETS})
        self.assertEqual(set(row["data_quality"]["Assets.SPY"]), {"status", "as_of", "captured_at"})
        self.assertLess(len(json.dumps(row).encode()), journal.MAX_LINE)

    def test_pre_clip_and_non_bullish_bypass_not_inferred_from_final_score(self):
        _, data = market()
        data["US10Y"] = 3.8
        row = observation(*inputs(data=data, sentiment_result={"dominant_sentiment": "BULLISH"}))
        self.assertGreater(row["score_before_history"], 100)
        self.assertEqual(row["without_history"]["score"], 100)
        self.assertLess(row["with_history"]["score"], 100)
        data["VIX"] = 30
        row = observation(*inputs(data=data))
        self.assertEqual(row["history_buy_scale"], 0.7)
        self.assertEqual(row["applied_scale"], 1.0)
        self.assertEqual(row["with_history"], row["without_history"])

    def test_inactive_small_sample_and_twenty_day_floor_agree_with_real_scale(self):
        item = observation(*inputs(rows=[]))
        self.assertEqual(item["history_rows"], 0)
        self.assertEqual(item["history_buy_scale"], 1.0)
        self.assertIsNone(item["history_last_at"])
        for n, hit, expected in ((29, 0, 1.0), (30, 40, 0.85), (30, 30, 0.7), (40, 55, 1.0)):
            cal = {"independent_macro_buy_count": 40, "independent_macro_buy_hit_rate_pct": 60,
                   "independent_macro_buy_count_20d": n, "independent_macro_buy_hit_rate_20d_pct": hit}
            record = observation(*inputs(rows=history(market()[0], 80), cal=cal))
            self.assertEqual(record["history_buy_scale"], expected)

    def test_no_counterfactual_for_mismatch_missing_inputs_or_invalid_history(self):
        engine, actual, cal, cut, stamp = inputs()
        rejected = observation(engine, replace(actual, score=1), cal, cut, stamp)
        self.assertEqual(rejected, marker(stamp))
        self.assertNotIn("without_history", rejected)
        future = ((stamp + timedelta(seconds=1)).isoformat(),)
        self.assertEqual(observation(engine, actual, cal, (stamp, future), stamp)["reason"], "historial_invalido")
        _, data = market()
        data["Assets"]["SPY"]["price"] = None
        self.assertEqual(observation(*inputs(data=data))["reason"], "sin_score")

    def test_trace_is_opt_in_ephemeral_and_checked_before_clipping(self):
        stamp, data = market()
        data["US10Y"] = 3.8
        unobserved = DecisionEngine(data, MarketStatus.HEALTHY, [])
        unobserved.evaluate()
        self.assertIsNone(unobserved.history_trace)
        observed, decision, cal, cut, _ = inputs(data=data, sentiment_result={"dominant_sentiment": "BULLISH"})
        self.assertNotIn("history_trace", decision.to_dict())
        before, after = observed.history_trace
        observed.history_trace = (before + 1, after)
        self.assertEqual(observation(observed, decision, cal, cut, stamp), marker(stamp))
        data["VIX"] = None
        observed.evaluate()
        self.assertIsNone(observed.history_trace)

    def test_legacy_or_compacted_quality_never_reconstructed_as_ok(self):
        _, data = market()
        compact = compact_history_row({"data_quality": data["DataQuality"]})
        self.assertNotIn("Assets.SPY", compact["data_quality"])
        data["DataQuality"] = compact["data_quality"]
        result = observation(*inputs(data=data))
        self.assertEqual(result["data_quality"]["Assets.SPY"]["status"], "UNKNOWN")
        self.assertNotEqual(audit_pairs._reason(result), "permiso_explicito")
        _, data = market()
        data["Series_AsOf"] = {"Assets.TLT": CLOSES[409].date().isoformat()}
        result = observation(*inputs(data=data))
        self.assertEqual(result["data_quality"]["Assets.TLT"]["status"], "CONFLICT")
        self.assertNotEqual(audit_pairs._reason(result), "permiso_explicito")

    def test_gates_not_overridden_by_counterfactual(self):
        for state in (MarketStatus.BLOCKED, MarketStatus.PANIC):
            pair = observation(*inputs(status=state))
            self.assertTrue(pair["paused"])
            self.assertEqual(pair["without_history"]["allocation"], pair["with_history"]["allocation"])
            self.assertNotEqual(audit_pairs._reason(pair), "permiso_explicito")
        pair = observation(*inputs(calendar={"should_block_signals": True}))
        self.assertEqual(audit_pairs._reason(pair), "calendario")

    def _snapshot_setup(self):
        stamp, data = market()
        self.enterContext(patch("engine_status.enter_phase"))
        self.enterContext(patch("data_ingestion.fetch_market_data", return_value=data))
        self.enterContext(patch("utils.now_utc_iso", return_value=stamp.isoformat()))
        self.enterContext(patch("signal_track_record.evaluate_session_track_record", return_value={}))
        self.enterContext(patch("rotation_engine.RotationEngine"))
        logic = self.enterContext(patch("logic_engine.LogicEngine")).return_value
        logic.evaluate.return_value = (MarketStatus.HEALTHY, [PRIVATE])
        logic.sentiment_result, logic.calendar_result = {}, {}
        return stamp

    def test_snapshot_unchanged_off_on_and_if_observer_fails(self):
        stamp = self._snapshot_setup()
        snapshot = lambda **kwargs: build_snapshot(use_news=False, history_loader=lambda: history(stamp), **kwargs)
        recorder = PairRecorder(self.root)
        with patch("research.pair_capture.observation", side_effect=AssertionError) as spy:
            unobserved = snapshot()
        spy.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])
        observed = snapshot(pair_recorder=recorder)
        self.assertEqual(unobserved["decision_dict"], observed["decision_dict"])
        self.assertEqual(snapshot_signature(unobserved), snapshot_signature(observed))
        self.assertEqual(set(observed), set(unobserved))
        self.assertEqual(recorder.counters(), {"pareja_guardada": 1})
        self.assertEqual(len(list(journal.read(self.root))), 1)
        with patch.object(recorder, "observe", side_effect=RuntimeError(PRIVATE)):
            failed = snapshot(pair_recorder=recorder)
        self.assertEqual(snapshot_signature(failed), snapshot_signature(unobserved))
        self.assertEqual([self.path], list(self.root.rglob("*.jsonl")))

    def test_snapshot_cut_precedes_export_mutating_history_and_failures_counted(self):
        stamp = self._snapshot_setup()
        rows = history(stamp, 82)
        original_last = rows[-1]["captured_at"]
        recorder = PairRecorder(self.root)

        def fake_export(*args, history_rows, **kwargs):
            history_rows[:] = [compact_history_row({"captured_at": PRIVATE})]

        with patch("history.export_decision_snapshot", side_effect=fake_export):
            build_snapshot(use_news=False, history_loader=lambda: rows, export=True, pair_recorder=recorder)
        row, = journal.read(self.root)
        self.assertEqual(row["history_rows"], 80)
        self.assertEqual(row["history_last_at"], original_last)
        self.assertEqual(row["history_effective"]["5d"]["buys"], 79)
        self.assertEqual(rows[0]["captured_at"], PRIVATE)
        with patch("research.pair_journal.append", side_effect=OSError(PRIVATE)):
            build_snapshot(use_news=False, history_loader=lambda: [], pair_recorder=recorder)
        self.assertEqual(recorder.counters(), {"pareja_guardada": 1, "diario_no_disponible": 1})


class TestInstalledShadowWiring(TemporaryJournal):
    def test_only_opted_in_local_builds_write_not_cache_reads_or_scheduled_jobs(self):
        from snapshot_service import SnapshotService
        from uuid import uuid4

        control = LocalShadowRecording(self.root)
        calls = []

        def builder(**options):
            calls.append(options)
            return {"captured_at_utc": str(len(calls))}

        service = SnapshotService(builder=builder, shadow=control)
        service.get()
        self.assertEqual(calls, [{"export": False}])
        control.marker.parent.mkdir()
        control.marker.touch(mode=0o600)
        self.assertTrue(control.status()["enabled"])
        self.assertFalse(self.path.exists())

        service.get()
        self.assertEqual(len(calls), 1)
        service.get(force=True, export=True, automatic=True)
        self.assertEqual(calls[-1], {"export": True, "automatic": True})
        attempt = uuid4()
        service.get(force=True, export=True, automatic=True, attempt_id=attempt)
        self.assertEqual(calls[-1], {"export": True, "automatic": True, "pair_recorder": control.recorder})
        service.get(force=True, export=True, automatic=True, attempt_id=attempt)
        self.assertEqual(len(calls), 3)

        control.marker.chmod(0o644)
        self.assertFalse(control.status()["enabled"])
        service.get(force=True)
        self.assertEqual(calls[-1], {"export": False})

    def test_local_opt_in_emits_an_eligible_pair_without_changing_production(self):
        from snapshot_service import SnapshotService

        stamp, data = market()
        history_rows = history(stamp)
        control = LocalShadowRecording(self.root)

        def builder(**options):
            return build_snapshot(use_news=False, history_loader=lambda: history_rows, **options)

        service = SnapshotService(builder=builder, shadow=control)
        with patch("data_ingestion.fetch_market_data", return_value=data), \
             patch("logic_engine.check_macro_events", return_value={"event_imminent": False}), \
             patch("history.export_decision_snapshot") as export, \
             patch("utils.datetime", wraps=datetime) as clock:
            clock.now.return_value = stamp
            normal = service.get()
            self.assertFalse(self.path.exists())
            control.marker.parent.mkdir()
            control.marker.touch(mode=0o600)
            shadow = service.get(force=True)
            export.assert_not_called()

        self.assertEqual(normal["decision_dict"], shadow["decision_dict"])
        self.assertEqual(snapshot_signature(normal), snapshot_signature(shadow))
        pair, = journal.read(self.root)
        self.assertEqual(pair["kind"], "pair")
        self.assertEqual(pair["with_history"]["score"], normal["decision"].score)
        self.assertEqual(pair["captured_at"], stamp.isoformat())
        self.assertEqual(audit_pairs._reason(pair), "permiso_explicito")
        self.assertEqual(control.status(), {"enabled": True, "counts": {"pareja_guardada": 1}})

    def test_symlink_cannot_enable_recording(self):
        control = LocalShadowRecording(self.root)
        control.marker.parent.mkdir()
        target = self.root / "other-file"
        target.touch(mode=0o600)
        control.marker.symlink_to(target)
        self.assertIsNone(control.active_recorder())


class TestPairStorage(TemporaryJournal):
    def test_roundtrip_private_permissions_and_rejection_of_unknown_nested_fields(self):
        pair = observation(*inputs())
        self.assertEqual(journal.append(self.root, pair), "guardado")
        self.assertEqual(list(journal.read(self.root)), [pair])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        raw = self.path.read_bytes()
        for change in (
            lambda r: r.update(watchlist=[PRIVATE]),
            lambda r: r["with_history"].update(notes=PRIVATE),
            lambda r: r["data_quality"]["Assets.UUP"].update(detail=PRIVATE),
            lambda r: r["data_quality"]["Assets.UUP"].update(status=PRIVATE),
            lambda r: r["without_history"]["allocation"].update({PRIVATE: 5}),
            lambda r: r["history_effective"]["20d"].update(account=PRIVATE),
            lambda r: r.update(model_version=PRIVATE),
            lambda r: r.update(applied_scale=0.85),
        ):
            data = deepcopy(pair)
            data.pop("signal_id")
            change(data)
            with self.assertRaises(ValueError):
                journal.seal(data)
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertNotIn(PRIVATE.encode(), raw)

    def test_content_integrity_torn_tail_and_size_limits(self):
        row = observation(*inputs())
        journal.append(self.root, row)
        old = self.path.read_bytes()
        with patch.object(journal, "MAX_BYTES", len(old)):
            self.assertEqual(journal.append(self.root, row), "limite_de_archivo")
        self.assertEqual(journal.append(self.root, {"x": "x" * journal.MAX_LINE}), "linea_grande")
        self.assertEqual(old, self.path.read_bytes())
        self.path.write_bytes(old.replace(b'"paused":false', b'"paused":true'))
        with self.assertRaises(ValueError):
            list(journal.read(self.root))
        partial = old + b'{"schema":'
        self.path.write_bytes(partial)
        self.assertEqual(journal.append(self.root, row), "final_incompleto")
        self.assertEqual(self.path.read_bytes(), partial)
        with self.assertRaises(ValueError):
            audit_pairs.audit(self.root, CLOSES[450])

    def test_links_and_shared_file_not_accepted(self):
        self.path.parent.mkdir()
        target = self.root / "other.jsonl"
        target.write_text("original\n")
        target.chmod(0o600)
        self.path.symlink_to(target)
        record = marker(CLOSES[410])
        with self.assertRaises(OSError):
            journal.append(self.root, record)
        self.path.unlink()
        os.link(target, self.path)
        with self.assertRaises(ValueError):
            journal.append(self.root, record)
        self.assertEqual(target.read_text(), "original\n")
        self.path.unlink()
        self.path.touch(mode=0o600)
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            journal.append(self.root, record)

    def test_parallel_appends_and_read_of_immutable_prefix(self):
        rows = [marker(CLOSES[410] + timedelta(seconds=i)) for i in range(40)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(lambda row: journal.append(self.root, row), rows))
        self.assertEqual(outcomes, ["guardado"] * 40)
        stream = journal.read(self.root)
        first = next(stream)
        journal.append(self.root, marker(CLOSES[412]))
        read = [first, *stream]
        self.assertCountEqual([r["signal_id"] for r in read], [r["signal_id"] for r in rows])
        self.assertEqual(len(list(journal.read(self.root))), 41)

    def test_counters_distinguish_rejected_and_unwritable(self):
        recorder = PairRecorder(self.root)
        engine, actual, cal, cut, stamp = inputs()
        recorder.observe(engine, replace(actual, score=1), cal, cut)
        with patch("research.pair_journal.MAX_BYTES", 1):
            recorder.observe(engine, actual, cal, cut)
        with patch("research.pair_journal.append", side_effect=BlockingIOError()):
            recorder.observe(engine, actual, cal, cut)
        self.assertEqual(recorder.counters(), {"replica_discrepante": 1, "limite_de_archivo": 1,
                                               "diario_ocupado": 1})
        r, = journal.read(self.root)
        self.assertEqual(r["kind"], "rejected")
        self.assertNotIn("without_history", r)


class TestPairAudit(TemporaryJournal):
    def prices(self, indices):
        folder = self.root / "cache" / "chart_series" / "spy" / "1d"
        folder.mkdir(parents=True, exist_ok=True)
        data = {"ticker": "SPY", "yf_ticker": "SPY", "interval": "1d", "timezone": "America/New_York",
                "session": "regular", "adjustment": "unadjusted", "adjusted": False,
                "fetched_at": CLOSES[460].isoformat(),
                "points": [{"date": CLOSES[i].date().isoformat(), "close": 100 + i} for i in indices]}
        (folder / "test.json").write_text(json.dumps(data))

    def test_exact_closes_maturity_embargo_and_no_legacy_fill(self):
        for i in (405, 410, 412, 430, 440):
            journal.append(self.root, observation(*inputs(i)))
        self.prices(set(range(405, 440)) - {415})
        (self.path.parent / "decisions.jsonl").write_text(PRIVATE)
        result = audit_pairs.audit(self.root, CLOSES[432])
        self.assertEqual(result["elegibles"], 4)
        self.assertEqual(result["posteriores"], 1)
        self.assertEqual(result["diferencias_elegibles"]["cambios_accion"], 4)
        five = result["sesiones_futuras_spy"]["5"]
        twenty = result["sesiones_futuras_spy"]["20"]
        self.assertEqual((five["etiquetadas"], five["no_solapadas"]), (2, 2))
        self.assertEqual(five["exclusiones"], {"sin_salida": 1, "inmaduras": 1})
        self.assertEqual((twenty["etiquetadas"], twenty["no_solapadas"]), (3, 1))
        self.assertEqual(twenty["exclusiones"], {"inmaduras": 1})
        self.assertTrue(twenty["muestra_insuficiente"])
        self.assertNotIn(PRIVATE, json.dumps(result))

    def test_later_rejection_and_veto_supersede_without_lookahead(self):
        for i in (410, 415):
            journal.append(self.root, observation(*inputs(i)))
        journal.append(self.root, marker(CLOSES[410] - timedelta(minutes=5)))
        blocked = inputs(415, status=MarketStatus.BLOCKED)
        journal.append(self.root, observation(*blocked[:-1], blocked[-1] + timedelta(minutes=10)))
        # En el instante de cierre ya corresponde al siguiente origen.
        signal = inputs(420)
        journal.append(self.root, observation(*signal[:-1], CLOSES[420]))
        self.prices([420, 425, 426])
        result = audit_pairs.audit(self.root, CLOSES[430])
        self.assertEqual(result["intentos_registrados"], 5)
        self.assertEqual(result["descartes"], {"replica_discrepante": 1})
        self.assertEqual(result["sesiones"], 3)
        self.assertEqual(result["elegibles"], 1)
        self.assertEqual(result["sesiones_futuras_spy"]["5"]["exclusiones"], {"sin_entrada": 1})

    def test_cli_no_activation_no_writes_and_no_private_fields(self):
        cmd = [sys.executable, "-B", "-m", "research.audit_pairs", "--datos", str(self.root),
               "--corte", CLOSES[450].isoformat()]
        args = {"capture_output": True, "text": True, "timeout": 30, "cwd": Path(__file__).resolve().parents[1]}
        empty = subprocess.run(cmd, **args)
        self.assertEqual(empty.returncode, 2)
        self.assertIn("no lo crea", empty.stderr)
        self.assertEqual(list(self.root.iterdir()), [])
        journal.append(self.root, observation(*inputs()))
        self.prices([410, 415, 430])
        initial = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        run = subprocess.run([*cmd, "--json"], check=True, **args)
        stats = json.loads(run.stdout)
        self.assertEqual(stats["elegibles"], 1)
        self.assertEqual(stats["sesiones_futuras_spy"]["20"]["etiquetadas"], 1)
        for key in ("signal_id", "data_quality", "allocation", "captured_at", PRIVATE, str(self.root)):
            self.assertNotIn(key, run.stdout)
        text = subprocess.run(cmd, check=True, **args)
        self.assertIn("Muestra insuficiente", text.stdout)
        self.assertEqual(initial, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
