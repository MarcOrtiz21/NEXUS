import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from datetime import datetime

from web_dashboard import api_health, code_changed_since_start


class EngineHealthTests(unittest.TestCase):
    def test_health_reports_process_and_code_state(self):
        payload = json.loads(api_health().body)
        self.assertEqual(payload["service"], "nexus")
        self.assertEqual(payload["pid"], os.getpid())
        self.assertIn("code_stale", payload)
        self.assertEqual(Path(payload["project_root"]).resolve(), Path(__file__).resolve().parents[1])
        started_at = datetime.fromisoformat(payload["started_at_utc"])
        self.assertIsNotNone(started_at.tzinfo)

    def test_detects_module_modified_after_start(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "risk_filters").mkdir()
            module = root / "risk_filters" / "calendar.py"
            module.write_text("x = 1\n")
            started = time.time() + 5
            self.assertFalse(code_changed_since_start(root, started))
            os.utime(module, (started + 1, started + 1))
            self.assertTrue(code_changed_since_start(root, started))

    def test_native_store_never_signals_remote_pid(self):
        native_sources = Path(__file__).resolve().parents[1] / "native" / "Sources" / "NEXUS"
        for swift_file in native_sources.glob("*.swift"):
            text = swift_file.read_text(encoding="utf-8")
            self.assertNotIn("stopForeignEngine", text, swift_file.name)
            self.assertNotIn("kill(", text, swift_file.name)


if __name__ == "__main__":
    unittest.main()
