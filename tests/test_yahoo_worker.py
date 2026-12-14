"""Regresiones sin red: el motor nativo y sus hijos comparten dependencias."""
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path


class YahooWorkerTests(unittest.TestCase):
    def test_native_bootstrap_propagates_its_isolated_imports_to_real_workers(self):
        root = Path(__file__).resolve().parents[1]
        source = (root / "native/Sources/NEXUS/EngineProcess.swift").read_text()
        bootstrap = textwrap.dedent(re.search(r'static let bootstrapCode = """\n(.*?)\n    """', source, re.S)[1])

        with tempfile.TemporaryDirectory() as folder:
            packages = Path(folder) / "paquetes 'de prueba'; sin red"
            packages.mkdir()
            # Mismo bootstrap que la app, pero sin servidor, red ni datos del usuario.
            (packages / "uvicorn.py").write_text(textwrap.dedent('''
                def run(module, **kwargs):
                    import json
                    import data_ingestion as di
                    # Si el hijo pierde los paquetes de la app, parar ANTES de llamar al proveedor.
                    rc = di._run_isolated(
                        "import sys; assert sys.flags.isolated; "
                        "import yfinance as yf; assert yf.SYNTHETIC", timeout=10)
                    assert rc == 0, f"No se ha heredado el entorno aislado: {rc}"
                    market = di._yf_download(["SPY", "QQQ"])
                    companies = di._yf_download_batches(["AAPL", "TEF"])
                    pe = di._fetch_sp500_pe()
                    print(json.dumps([market["Close"]["SPY"].iloc[-1],
                                      companies["Close"]["TEF"].iloc[-1],
                                      pe["PE_Trailing"]]))
            '''))
            (packages / "yfinance.py").write_text(textwrap.dedent('''
                import pandas as pd
                SYNTHETIC = True

                def download(tickers, **kwargs):
                    return pd.DataFrame({("Close", symbol): [float(len(symbol))]
                                         for symbol in tickers}, index=pd.to_datetime(["2026-12-11"]))

                class Ticker:
                    def __init__(self, symbol):
                        self.info = {"trailingPE": 22.0, "forwardPE": 20.0}
            '''))
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-u", "-c", bootstrap, str(root), str(packages)],
                cwd="/", env={**os.environ, "PYTHONPATH": "/no/es/la/ruta"},
                capture_output=True, text=True, timeout=60,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [3.0, 6.0, 22.0])

    def test_noisy_worker_does_not_deadlock_and_timeout_still_works(self):
        from data_ingestion import _run_isolated
        self.assertEqual(_run_isolated("import sys; sys.stderr.write('x' * 1000000)", 3), 0)
        self.assertEqual(_run_isolated("import time; time.sleep(20)", 1), -9)
