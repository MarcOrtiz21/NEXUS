"""Ejemplos sintéticos: sin API, cuenta, descargas ni datos de usuario."""

from __future__ import annotations

import json
import math
import subprocess
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd

from research import evaluate_models, forecast, metrics, policy, series
from research.series import ASSETS, CLOSES, INDEX, Capture


def signal(i, **overrides):
    stamp = CLOSES[i] - timedelta(hours=1)
    quality = {"Assets." + k: {"status": "OK", "captured_at": stamp.isoformat(),
                              "as_of": stamp.date().isoformat()} for k in ASSETS}
    return {"captured_at": stamp.isoformat(), "actionable": True, "market_status": "HEALTHY",
            "operational_action": "COMPRAR", "macro_action": "COMPRAR PARCIAL",
            "score": 64, "allocation": {"SPY": 60, "CASH": 40}, "data_quality": quality,
            **overrides}


def market(n=400):
    return {i: 100 + i / 30 + 7 * math.sin(i / 11) + 2 * math.cos(i / 3) for i in range(n)}


class TestSources(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "history" / "decisions.jsonl"
        self.path.parent.mkdir()

    def rows(self, *rows):
        self.path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        return series.captures(self.path, CLOSES[400])

    def cache(self, name, points, **kw):
        p = self.root / "cache" / "chart_series" / "spy" / "1d" / (name + ".json")
        p.parent.mkdir(parents=True, exist_ok=True)
        data = {"ticker": "SPY", "yf_ticker": "SPY", "interval": "1d", "timezone": "America/New_York",
                "session": "regular", "adjustment": "unadjusted", "adjusted": False,
                "fetched_at": CLOSES[300].isoformat(),
                "points": [{"date": CLOSES[i].date().isoformat(), "close": p} for i, p in points],
                **kw}
        p.write_text(json.dumps(data), encoding="utf-8")

    def test_strict_next_close_early_close_holiday_timezone(self):
        i = INDEX[date(2025, 11, 28)]
        self.assertEqual(CLOSES[i].hour, 18)
        rows, _ = self.rows(signal(i), signal(i, captured_at=CLOSES[i].isoformat(), score=80))
        self.assertEqual(rows[i].score, 64)
        self.assertEqual(rows[i + 1].score, 80)
        self.assertEqual(CLOSES[i + 1].date(), date(2025, 12, 1))
        self.assertNotIn(date(2025, 1, 9), INDEX)
        self.assertIsNone(series.timestamp("2025-11-28T15:00:00"))

    def test_later_veto_no_resurrection_even_unordered(self):
        early = signal(50, captured_at=(CLOSES[50] - timedelta(hours=2)).isoformat())
        rows, audit = self.rows(signal(50, actionable=False), early, signal(51, market_status="BLOCKED"),
                                signal(52, operational_pause_reason="Pausa"), signal(53, actionable=1),
                                signal(54, stale_since="2025-01-02"), signal(401), {}, None)
        self.assertEqual([r.gate for r in rows.values()], ["sin_permiso", "pausa_o_bloqueo",
                         "pausa_o_bloqueo", "sin_permiso", "caducada"])
        self.assertEqual(audit["invalidas"], 2)
        self.assertEqual(audit["posteriores"], 1)

    def test_explicit_and_legacy_never_mix_or_assume_missing_quality(self):
        old = signal(11)
        del old["actionable"]
        for item in old["data_quality"].values():
            item.pop("as_of")
        stale = signal(12)
        stale["data_quality"]["Assets.SPY"]["status"] = "STALE"
        future = signal(13)
        future["data_quality"]["Assets.GLD"]["captured_at"] = CLOSES[14].isoformat()
        rows, audit = self.rows(signal(10), old, stale, future, signal(14, data_quality={}),
                                signal(15, data_quality=old["data_quality"]))
        self.assertEqual([r.gate for r in rows.values()], ["permiso_explicito", "heredada",
                         "calidad_sin_verificar", "sellos_invalidos", "calidad_sin_verificar",
                         "fecha_sin_verificar"])
        self.assertEqual(audit["con_permiso_explicito"], 5)

    def test_no_reverse_engineering_or_implicit_factor(self):
        pair = {"score_before_history": 70, "history_buy_scale": 0.7,
                "history_as_of": CLOSES[5].isoformat(), "model_version": "test"}
        rows, audit = self.rows(signal(10), signal(11, **pair), signal(12, score=65, **pair),
                                signal(13, **{**pair, "history_as_of": CLOSES[14].isoformat()}),
                                signal(14, history_buy_scale=0.7))
        self.assertEqual([r.paired_score for r in rows.values()], [None, 70, None, None, None])
        self.assertEqual(audit["parejas_verificables"], 1)

    def test_partial_future_conflicting_or_wrong_series_rejected(self):
        self.cache("primera", [(0, 100), (1, 99), (2, 0), (3, True), (4, 110), (5, 101), (6, -2)],
                   fetched_at=(CLOSES[5] - timedelta(seconds=1)).isoformat())
        self.cache("segunda", [(1, 103), (7, 110)])
        self.cache("ajustada", [(8, 102)], adjusted=True)
        self.cache("sustituto", [(9, 103)], yf_ticker="ETF")
        self.cache("futuro", [(10, 104)], fetched_at=CLOSES[301].isoformat())
        prices, report = series._local(self.root, "SPY", CLOSES[300])
        self.assertEqual(prices, {0: 100, 4: 110, 7: 110})
        self.assertEqual(report["conflictos"], 1)
        self.assertEqual(report["archivos_rechazados"], 3)

    def test_extension_checks_all_overlaps_and_never_fills_a_gap_or_overwrites(self):
        local = market(22)
        del local[4]
        snapshot = local.copy()
        for bad in (market(20), {**market(25), 6: 999}, {**market(22), 24: 101}):
            self.assertNotEqual(series._extend(local, bad)["estado"], "verificada")
            self.assertEqual(local, snapshot)
        result = series._extend(local, {**market(25), 6: local[6] + 0.004})
        self.assertEqual(result["nuevos"], 3)
        self.assertNotIn(4, local)
        self.assertEqual(snapshot[6], local[6])

    def test_public_provider_uses_close_and_rejects_split_wrong_product_and_timezone(self):
        local, incoming = market(21), market(25)
        index = pd.DatetimeIndex([CLOSES[i].date() for i in incoming], tz="America/New_York")
        table = pd.DataFrame({"Close": list(incoming.values()), "Adj Close": 999,
                              "Dividends": 1.0, "Stock Splits": 0}, index=index)
        metadata = {"symbol": "SPY", "currency": "USD", "exchangeTimezoneName": "America/New_York",
                    "instrumentType": "ETF", "dataGranularity": "1d"}
        sample = SimpleNamespace(history=lambda **kwargs: table, history_metadata=metadata)
        provider = SimpleNamespace(Ticker=lambda _: sample)
        for key, wrong in (("symbol", "XXX"), ("exchangeTimezoneName", "UTC"), ("currency", "EUR")):
            with patch.dict(metadata, {key: wrong}):
                self.assertNotIn("nuevos", series._public("SPY", local, provider))
        table.iloc[0, 3] = 2
        self.assertNotIn("nuevos", series._public("SPY", local, provider))
        table.iloc[0, 3] = 0
        self.assertEqual(series._public("SPY", local, provider)["nuevos"], 4)
        self.assertEqual(local, incoming)

    def test_cli_offline_aggregates_only_no_input_changes(self):
        self.rows(signal(100, ignored_private="NO_SERIALIZAR"))
        self.cache("prueba", market(160).items())
        initial = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        cmd = [sys.executable, "-B", "-m", "research.evaluate_models", "--datos", str(self.root),
               "--corte", CLOSES[180].isoformat(), "--json"]
        result = subprocess.run(cmd, check=True, text=True, capture_output=True,
                                cwd=Path(__file__).resolve().parents[1], timeout=30)
        self.assertNotIn("NO_SERIALIZAR", result.stdout)
        self.assertNotIn("captured_at", result.stdout)
        self.assertNotIn(str(self.root), result.stdout)
        data = json.loads(result.stdout)
        self.assertEqual(data["modo"], "solo_cache")
        self.assertEqual(data["prediccion"]["5"]["permiso_explicito"]["etiquetadas"], 1)
        self.assertIn("No concluyente", evaluate_models.report(data))
        self.assertEqual(initial, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_empty_corrupted_and_no_implicit_download(self):
        for contents in ("", "{truncada\nnull\n"):
            self.path.write_text(contents, encoding="utf-8")
            with patch("research.series._public", side_effect=AssertionError) as remote:
                data = evaluate_models.evaluate(self.root, CLOSES[300])
            remote.assert_not_called()
            self.assertEqual(data["capturas"]["sesiones"], 0)
            self.assertIn("Sin reserva suficiente", evaluate_models.report(data))
            self.assertEqual(data["capturas"]["invalidas"], 2 if contents else 0)
            json.dumps(data, allow_nan=False)


class TestForecast(unittest.TestCase):
    def test_exact_target_and_origin_required_and_no_use_of_entry_price(self):
        prices = market(120)
        past = forecast.features(prices, 75)
        prices[75] = 900
        np.testing.assert_array_equal(past, forecast.features(prices, 75))
        del prices[80]
        labels, forecasts, cutoff, _ = forecast.walk(prices, 5)
        self.assertNotIn(75, labels)
        self.assertNotIn(80, labels)
        self.assertIn(76, labels)
        self.assertIsNone(forecast.features(prices, 100))
        self.assertEqual(forecasts, {})
        self.assertIsNone(cutoff)

    def test_no_later_observation_can_change_past_forecast(self):
        prices = market(380)
        for h in (5, 20):
            _, baseline, boundary, audit = forecast.walk(prices, h)
            for i in (208, boundary + 10):
                disrupted = {j: p if j < i else p * (1 + j % 3 / 10) for j, p in prices.items()}
                _, modified, _, _ = forecast.walk(disrupted, h)
                self.assertEqual(modified[i], baseline[i])
            self.assertEqual(audit["primer_entrenamiento"], 126)
            self.assertEqual(audit["purgadas_antes_reserva"], h + 1)
            self.assertEqual(audit["purga_por_ajuste_min"], h + 1)
            self.assertEqual(audit["purga_por_ajuste_max"], h + 1)
            self.assertEqual(len(forecast._past(list(range(300)), 200, h)), 200 - h - 1)

    def test_holdout_one_fit_no_feedback_and_same_support(self):
        for h in (5, 20):
            with patch.object(forecast, "fit", wraps=forecast.fit) as fit:
                labels, models, first, audit = forecast.walk(market(), h)
            tail = {k: v for k, v in models.items() if k >= first}
            self.assertEqual(len(tail), 63)
            self.assertEqual(len({m["frecuencia"] for m in tail.values()}), 1)
            self.assertEqual(fit.call_count, len(models) - 63 + 1)
            self.assertEqual(fit.call_count, audit["ajustes"])
            self.assertTrue(all(i + h < first - 1 for i in models if i < first))
            result = metrics.comparison(labels, tail, h)
            self.assertEqual(result["no_solapadas"], 13 if h == 5 else 4)
            self.assertEqual(len(result["modelos"]), 7)
            for stats in result["modelos"].values():
                self.assertEqual(stats["n"], 63)
                self.assertEqual(sum(b["n"] for b in stats["calibracion"]), 63)
                self.assertEqual(stats["delta_no_solapado"]["ic95"] is None, h == 20)
            self.assertEqual(result["modelos"]["neutral"]["brier"], 0.25)

    def test_no_calibration_on_scarce_data_or_fake_probability(self):
        signals = {i: Capture(CLOSES[i], "heredada", 55, 1, None, None) for i in range(330, 355)}
        result = forecast.evaluate(market(), signals, 5, 399)
        score = result["heredada"]["score"]
        self.assertEqual(score["ordinal"]["n"], 25)
        self.assertNotIn("brier", score["ordinal"])
        self.assertEqual(score["calibracion_oos"]["n"], 0)
        self.assertEqual(result["heredada"]["operativa"]["abstenciones"], 25)
        self.assertEqual(result["permiso_explicito"]["etiquetadas"], 0)
        self.assertEqual(score["sin_factor"]["n"], 0)
        self.assertEqual(score["referencias_comunes"]["n"], score["ordinal_comun"]["n"])

    def test_calibration_only_after_disjoint_minimum_both_classes_and_embargo(self):
        labels = {i: i % 2 for i in range(190)}
        panel = {i: Capture(CLOSES[i], "permiso_explicito", i % 92, 0, 0, None, version="v1")
                 for i in labels}
        forecasts = {i: {"frecuencia": 0.6} for i in labels}
        result = forecast._score(panel, labels, forecasts, 5, 160)["calibracion_oos"]
        # La 30.ª ventana comienza en 145, madura en 150 y está embargada hasta 151.
        self.assertEqual(result["n"], 190 - 152)
        self.assertIn("score_calibrado", result["modelos"])
        self.assertEqual(forecast._score(panel, labels, forecasts, 5, 150)["calibracion_oos"]["n"], 0)
        for i in range(150):
            panel[i] = Capture(CLOSES[i], "permiso_explicito", i % 92, 0, 0, None, version="anterior")
        self.assertEqual(forecast._score(panel, labels, forecasts, 5, 160)["calibracion_oos"]["n"], 0)

    def test_auc_ties_one_class_balanced_accuracy_and_bootstrap(self):
        self.assertEqual(metrics.nonoverlap([6, 2, 0, 5, 10], 5), [0, 5, 10])
        self.assertAlmostEqual(metrics.auc(np.array([1, 0, 0]), np.array([3, 3, 2])), 0.75)
        self.assertIsNone(metrics.auc(np.ones(4), np.ones(4)))
        stats = metrics.probabilities(np.array([0, 0, 0, 1]), np.array([0, 0, 1, 1]))
        self.assertAlmostEqual(stats["acierto_equilibrado"], (2 / 3 + 1) / 2)
        self.assertTrue(math.isfinite(stats["perdida_log"]))
        self.assertIsNone(metrics.paired(np.ones(11), 3, 12)["ic95"])
        self.assertEqual(metrics.paired(np.ones(12), 3, 12)["ic95"], [1, 1])
        self.assertEqual(metrics.paired(np.arange(20), 3, 12), metrics.paired(np.arange(20), 3, 12))


class TestPolicy(unittest.TestCase):
    @staticmethod
    def target(p):
        return (p, 0, 0, 0, 0, 1 - p)

    def test_close_then_rebalance_no_backdating_or_turnover_from_drift(self):
        paths = np.ones((4, 5))
        paths[:, 0] = [1, 2, 0.5, 0.1]
        targets = [self.target(0.5), self.target(0.5), self.target(0), None]
        stats, logs = policy._simulate(paths, targets, policy.CURRENT, 0)
        self.assertEqual(stats["cambios_tras_entrada"], 1)
        self.assertEqual(stats["retorno_neto_pct"], 0)
        self.assertAlmostEqual(stats["caida_max_pct"], 100 / 3)
        self.assertAlmostEqual(stats["rotacion_bruta_pct"], 100)
        self.assertEqual(len(logs), 3)
        self.assertAlmostEqual(sum(logs), 0)

    def test_costs_include_buys_and_sales_and_solve_net_budget(self):
        paths = np.ones((3, 5))
        targets = [self.target(1), self.target(0), None]
        stats, logs = policy._simulate(paths, targets, policy.CURRENT, 10)
        value = (1 - 0.001) / (1 + 0.001)
        self.assertAlmostEqual(stats["retorno_neto_pct"], (value - 1) * 100)
        self.assertAlmostEqual(stats["gastos_pct_inicial"], (1 - value) * 100)
        self.assertAlmostEqual(stats["rotacion_bruta_pct"], (1 / 1.001 + 1) * 100)
        self.assertAlmostEqual(math.exp(sum(logs)), value)

    def test_strict_threshold_confirmation_and_interruption(self):
        targets = [self.target(x) if x is not None else None for x in (0.5, 0.505, 0.55, None, 0.55, 0.55)]
        paths = np.ones((len(targets), 5))
        for rule, expected in ((policy.CURRENT, 1), ("banda_5", 0), ("mantener", 0),
                               ("confirmacion", 1), ("spy_pasivo", 0)):
            stats, _ = policy._simulate(paths, targets, rule, 0)
            self.assertEqual(stats["cambios_tras_entrada"], expected)
        stats, _ = policy._simulate(paths[:-1], targets[:-1], "confirmacion", 0)
        self.assertEqual(stats["cambios_tras_entrada"], 0)

    def test_no_bypassing_veto_or_missing_price(self):
        px = {symbol: market(100) for symbol in ASSETS}
        signals = {i: Capture(CLOSES[i], gate, 60, 1, 1, self.target((i % 5) / 5))
                   for i, gate in [(10, "heredada"), (11, "sin_permiso"), (12, "pausa_o_bloqueo")]}
        self.assertNotIn("costes_pb", policy.evaluate(px, signals, "permiso_explicito"))
        simulation = policy.evaluate(px, signals, "heredada")
        self.assertEqual(simulation["objetivos_en_periodo"], 1)
        self.assertEqual(simulation["costes_pb"]["10"][policy.CURRENT]["cambios_tras_entrada"], 0)
        del px["UUP"][35]
        self.assertEqual(policy.evaluate(px, signals, "heredada")["estado"], "faltan_cierres_interiores")
        self.assertIsNone(series._target({"SPY": 99}))
        self.assertIsNone(series._target({"SPY": 101, "CASH": -1}))
        self.assertIsNone(series._target({"OTRO": 100}))
