"""Supply-chain-free environment checks: no dependency installs or application start."""

from __future__ import annotations

import argparse
import ast
import importlib.metadata
import importlib.util
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tokenize


ROOT = Path(__file__).resolve().parents[1]
CI_PYTHON = (3, 12)
MIN_NATIVE_SDK = 26
PACKAGE_FALLBACK_SDK = Path("/Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk")
DISTRIBUTIONS = (
    "yfinance", "pandas", "numpy", "requests", "openpyxl", "rich", "customtkinter",
    "pillow", "pyobjc-framework-Quartz", "feedparser", "fastapi", "uvicorn",
)


def _run(*command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=ROOT, text=True, capture_output=True, check=False)


def _syntax() -> bool:
    tracked = _run("git", "ls-files", "-z", "--", "*.py")
    if tracked.returncode:
        print("No se pudo listar código Python desde Git.")
        return False

    count = 0
    failed = []
    for name in filter(None, tracked.stdout.split("\0")):
        path = ROOT / name
        try:
            if not path.resolve().is_relative_to(ROOT):
                raise ValueError("ruta fuera del repositorio")
            with tokenize.open(path) as file:
                ast.parse(file.read(), filename=name)
            count += 1
        except (OSError, ValueError, SyntaxError) as exc:
            failed.append(f"{name}: {getattr(exc, 'msg', str(exc))}")

    print(f"Sintaxis AST de Python: {count} archivos correctos.")
    for failure in failed:
        print(f"  {failure}")
    return not failed


def _native() -> bool:
    if platform.system() != "Darwin":
        print("El chequeo nativo requiere macOS.")
        return False
    swift = _run("swift", "--version")
    sdk = _run("xcrun", "--sdk", "macosx", "--show-sdk-version")
    sdk_path = _run("xcrun", "--sdk", "macosx", "--show-sdk-path")
    if swift.returncode or sdk.returncode or sdk_path.returncode:
        print("Swift o SDK macOS no detectado por xcrun; comprueba el Xcode seleccionado.")
        return False

    version = sdk.stdout.strip()
    print(swift.stdout.strip())
    print(f"SDK detectado por xcrun: {version}")
    override = os.environ.get("SDKROOT")
    if override:
        print(f"SDKROOT explícito: {override}")
    elif PACKAGE_FALLBACK_SDK.is_dir():
        print(f"SDK alternativo elegido por el empaquetador: {PACKAGE_FALLBACK_SDK.name}")

    # El shim de Swift usa el SDKROOT indicado al compilar; comprobar también
    # su version si el operador ha elegido explícitamente otro SDK.
    actual_sdk = Path(override) if override else Path(sdk_path.stdout.strip())
    if not actual_sdk.is_dir():
        print("No existe el SDK seleccionado.")
        return False
    try:
        # xcrun valida el SDK seleccionado; en los CLT el nombre a veces es un
        # symlink abreviado, por lo que se usa el contenido de SDKSettings.
        settings = actual_sdk / "SDKSettings.json"
        if settings.is_file():
            import json
            version = str(json.loads(settings.read_text(encoding="utf-8")).get("Version") or version)
        major = int(version.split(".", 1)[0])
    except (OSError, ValueError):
        print(f"No se pudo determinar la versión del SDK: {version}")
        return False
    if major < MIN_NATIVE_SDK:
        print(f"SDK {major} insuficiente: NEXUS requiere macOS SDK {MIN_NATIVE_SDK}+ para Liquid Glass.")
        return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true", help="Comprueba también Swift y SDK macOS.")
    args = parser.parse_args()
    print(f"Python {platform.python_version()} en {platform.system()} {platform.machine()}.")
    version_matches = sys.version_info[:2] == CI_PYTHON
    if not version_matches:
        print("Aviso: el job Python de CI usa Python 3.12.")
    missing = False
    for name in DISTRIBUTIONS:
        try:
            version = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            if name == "pyobjc-framework-Quartz" and platform.system() != "Darwin":
                continue
            version = "no instalado"
            missing = True
        print(f"  {name}: {version}")
    for tool in ("ruff", "pyflakes"):
        available = shutil.which(tool) is not None or importlib.util.find_spec(tool) is not None
        print(f"  {tool}: {'disponible' if available else 'no instalado (opcional)'}")

    pip_check = _run(sys.executable, "-m", "pip", "check")
    print(pip_check.stdout.strip() or pip_check.stderr.strip())
    syntax = _syntax()
    native = _native() if args.native else True
    return int(missing or bool(pip_check.returncode) or not syntax or not native)


if __name__ == "__main__":
    raise SystemExit(main())
