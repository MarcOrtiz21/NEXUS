import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from decision_engine import DecisionResult
from history import export_decision_snapshot
from paper_trading import summarize_paper_trading, update_paper_portfolio


class PaperTradingSummaryTests(unittest.TestCase):
    def _summarize(self, portfolio, trades, limit=2):
        with tempfile.TemporaryDirectory() as tmp:
            portfolio_path = Path(tmp) / "portfolio.json"
            trades_path = Path(tmp) / "trades.jsonl"
            portfolio_path.write_text(json.dumps(portfolio), encoding="utf-8")
            trades_path.write_text(
                "".join(json.dumps(trade) + "\n" for trade in trades),
                encoding="utf-8",
            )
            with patch("paper_trading.PAPER_PORTFOLIO_JSON", portfolio_path), patch(
                "paper_trading.PAPER_TRADES_JSONL", trades_path
            ):
                return summarize_paper_trading(limit=limit)

    def test_trade_count_is_total_before_list_limit(self):
        portfolio = {
            "starting_value": 100000,
            "current_value": 102000,
            "benchmark_spy_entry_price": 100,
            "benchmark_start_value": 100000,
            "benchmark_current_value": 110000,
        }

        summary = self._summarize(portfolio, [{"id": index, "kind": "rebalance"} for index in range(5)])

        self.assertEqual(summary["trade_count"], 5)
        self.assertEqual(summary["returned_trade_count"], 2)
        self.assertEqual(len(summary["trades"]), 2)
        self.assertTrue(summary["benchmark_valid"])
        self.assertEqual(summary["data_warnings"], [])

    def test_implausible_benchmark_is_reported_without_mutating_file(self):
        portfolio = {
            "starting_value": 100000,
            "current_value": 100000,
            "benchmark_spy_entry_price": 100,
            "benchmark_start_value": 100000,
            "benchmark_current_value": 738179.99,
        }
        original = json.loads(json.dumps(portfolio))

        summary = self._summarize(portfolio, [])

        self.assertFalse(summary["benchmark_valid"])
        self.assertIsNone(summary["benchmark_return_pct"])
        self.assertIsNone(summary["alpha_vs_spy_pct"])
        self.assertIn("inverosímil", summary["data_warnings"][0])
        self.assertEqual(summary["portfolio"], original)

    def test_missing_benchmark_data_is_invalid(self):
        summary = self._summarize(
            {"starting_value": 100000, "current_value": 100500},
            [],
        )

        self.assertFalse(summary["benchmark_valid"])
        self.assertIn("incompleto", summary["data_warnings"][0])

    def test_existing_holdings_are_marked_before_rebalance(self):
        portfolio = {
            "starting_value": 100000,
            "current_value": 100000,
            "holdings": {"SPY": 500, "CASH": 50000},
            "entry_prices": {"SPY": 100},
            "benchmark_spy_entry_price": 100,
            "benchmark_start_value": 100000,
            "benchmark_current_value": 100000,
        }

        class Decision:
            allocation = {"SPY": 50, "CASH": 50}
            action = "MANTENER"
            score = 60

        with tempfile.TemporaryDirectory() as tmp:
            portfolio_path = Path(tmp) / "portfolio.json"
            trades_path = Path(tmp) / "trades.jsonl"
            portfolio_path.write_text(json.dumps(portfolio), encoding="utf-8")
            with patch("paper_trading.PAPER_PORTFOLIO_JSON", portfolio_path), patch(
                "paper_trading.PAPER_TRADES_JSONL", trades_path
            ):
                result = update_paper_portfolio(Decision(), {"SPY": 110})

        self.assertEqual(result["portfolio"]["current_value"], 105000)
        self.assertEqual(result["valuation"]["pnl_since_last_pct"], 5.0)
        self.assertIsNone(result["trade"])
        self.assertEqual(result["portfolio"]["holdings"], portfolio["holdings"])

    def test_missing_quote_uses_last_entry_price_instead_of_liquidating_position(self):
        portfolio = {
            "starting_value": 100000,
            "current_value": 100000,
            "holdings": {"SPY": 500, "CASH": 50000},
            "entry_prices": {"SPY": 100},
        }

        class Decision:
            allocation = {"SPY": 50, "CASH": 50}
            action = "MANTENER"
            score = 60

        with tempfile.TemporaryDirectory() as tmp:
            portfolio_path = Path(tmp) / "portfolio.json"
            trades_path = Path(tmp) / "trades.jsonl"
            portfolio_path.write_text(json.dumps(portfolio), encoding="utf-8")
            with patch("paper_trading.PAPER_PORTFOLIO_JSON", portfolio_path), patch(
                "paper_trading.PAPER_TRADES_JSONL", trades_path
            ):
                result = update_paper_portfolio(Decision(), {})

        self.assertEqual(result["portfolio"]["current_value"], 100000)
        self.assertEqual(result["portfolio"]["holdings"]["SPY"], 500.0)


class PaperValuationTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(folder)
        self.portfolio = self.root / "paper_portfolio.json"
        self.trades = self.root / "paper_trades.jsonl"
        self.enterContext(patch("paper_trading.PAPER_PORTFOLIO_JSON", self.portfolio))
        self.enterContext(patch("paper_trading.PAPER_TRADES_JSONL", self.trades))
        self.decision = DecisionResult(
            action="MANTENER", operational_action="MANTENER", score=62, confidence="ALTA",
            allocation={"SPY": 50, "CASH": 50}, favored_assets=["SPY"], asset_scores={},
            rationale="", inputs_used=[], missing_inputs=[],
        )

    def export(self, price):
        return export_decision_snapshot(
            {"Assets": {"SPY": {"price": price}}}, self.decision, [],
            jsonl_path=self.root / "decisions.jsonl", csv_path=self.root / "decisions.csv",
        )

    def test_exports_mark_without_resizing_and_rebalance_only_above_threshold(self):
        self.export(100)
        self.decision.action = self.decision.operational_action = "ESPERAR"
        self.decision.allocation = {"CASH": 49.75, "SPY": 50.25}
        self.export(150)
        self.decision.allocation = {"SPY": 50.5, "CASH": 49.5, "GLD": 0}
        self.export(80)
        summary = summarize_paper_trading(limit=1)
        self.assertEqual(summary["trade_count"], 1)
        self.assertEqual(summary["valuation_count"], 3)
        self.assertEqual(summary["portfolio"]["current_value"], 90000)
        self.assertEqual(summary["portfolio"]["holdings"], {"SPY": 500, "CASH": 50000})
        self.assertEqual(summary["portfolio"]["cash_pct"], 55.6)
        self.assertEqual(summary["risk_summary"]["position_weights"], {"SPY": 44.4, "CASH": 55.6})
        self.assertEqual(summary["risk_summary"]["max_drawdown_pct"], -28)
        self.assertEqual([v["portfolio_value"] for v in summarize_paper_trading()["valuations"]],
                         [100000, 125000, 90000])
        self.assertEqual(len(self.trades.read_text().splitlines()), 1)
        # 0,51 pp frente al reparto ejecutado, no frente al objetivo de la captura anterior.
        self.decision.allocation = {"SPY": 50.51, "CASH": 49.49}
        self.export(80)
        changed = summarize_paper_trading()
        self.assertEqual(changed["trade_count"], 2)
        self.assertEqual(changed["valuation_count"], 4)
        self.assertFalse(changed["trades"][-1]["action_changed"])
        self.assertEqual(changed["portfolio"]["holdings"]["SPY"], 568.2375)
        self.assertEqual(len(self.trades.read_text().splitlines()), 2)
        self.decision.actionable = False
        self.decision.allocation = {"CASH": 100}
        self.assertNotIn("paper", self.export(200))
        self.assertEqual(summarize_paper_trading(), changed)

    def test_legacy_rows_are_not_rewritten_or_counted_as_rebalances(self):
        old = {"captured_at": "2026-01-08T15:00:00Z", "prices": {"SPY": 120},
               "allocation": {"SPY": 50, "CASH": 50}, "portfolio_value": 120000}
        original = json.dumps(old) + "\n"
        self.trades.write_text(original)
        self.portfolio.write_text(json.dumps({
            "starting_value": 100000, "current_value": 120000, "entry_prices": {"SPY": 100},
            "holdings": {"CASH": 60000, "SPY": 500},
        }))
        self.export(80)
        summary = summarize_paper_trading()
        self.assertEqual(self.trades.read_text(), original)
        self.assertEqual(summary["legacy_count"], 1)
        self.assertEqual(summary["trade_count"], 0)
        self.assertEqual(summary["valuation_count"], 2)
        self.assertEqual(summary["valuations"][0]["kind"], "legacy")
        self.assertEqual(summary["risk_summary"]["max_drawdown_pct"], -16.67)
        self.assertEqual(summary["portfolio"]["holdings"], {"CASH": 60000, "SPY": 500})

    def test_missing_quote_keeps_latest_mark_and_defers_unpriced_rebalance(self):
        self.export(100)
        self.export(110)
        self.decision.allocation = {"SPY": 75, "CASH": 25}
        self.export(None)
        summary = summarize_paper_trading()
        self.assertEqual(summary["trade_count"], 1)
        self.assertEqual(summary["portfolio"]["current_value"], 105000)
        self.assertEqual(summary["portfolio"]["benchmark_current_value"], 110000)
        self.assertEqual(summary["risk_summary"]["position_weights"]["SPY"], 52.4)
        self.export(110)
        self.assertEqual(summarize_paper_trading()["trade_count"], 2)

    def test_missing_first_quote_does_not_confirm_a_fictitious_rebalance(self):
        self.export(None)
        wait = summarize_paper_trading()
        self.assertEqual(wait["portfolio"]["holdings"], {"CASH": 100000})
        self.assertEqual(wait["trade_count"], 0)
        self.assertEqual(wait["valuation_count"], 1)
        self.export(100)
        self.assertEqual(summarize_paper_trading()["trade_count"], 1)

    def test_normalization_and_missing_zero_weight_do_not_create_trades(self):
        self.export(100)
        self.decision.allocation = {"CASH": 1, "SPY": 1, "GLD": 0}
        self.export(120)
        self.assertEqual(summarize_paper_trading()["trade_count"], 1)


if __name__ == "__main__":
    unittest.main()
