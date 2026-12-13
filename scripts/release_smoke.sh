#!/usr/bin/env bash
# Run from a clean, disposable NEXUS checkout. No installed app or market providers.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
python="${1:?usage: scripts/release_smoke.sh /absolute/path/to/python [cycles]}"
cycles="${2:-3}"
[[ "$python" = /* && -x "$python" ]] || { echo "Use an absolute Python path with project dependencies." >&2; exit 2; }
[[ "$cycles" =~ ^[1-9][0-9]?$ ]] || { echo "Specify 1–99 cycles." >&2; exit 2; }
# The config fallback may use the checkout; refuse one with an actual secrets file.
if [[ -e "$root/.env" || -L "$root/.env" ]]; then
  echo "Use a clean worktree without .env." >&2
  exit 2
fi
temp="$(mktemp -d -t nexus-release-smoke)"
trap 'rm -rf -- "$temp"' EXIT
cd "$root"

for ((i = 1; i <= cycles; i++)); do
    echo "Release smoke $i/$cycles"
    run="$temp/$i"
    mkdir -p "$run/"{home,cache,config,state,data,tmp}
    env -i PATH="$PATH" HOME="$run/home" TMPDIR="$run/tmp" \
      XDG_CACHE_HOME="$run/cache" XDG_CONFIG_HOME="$run/config" \
      XDG_STATE_HOME="$run/state" XDG_DATA_HOME="$run/data" \
      "$python" -B - <<'PY'
import os
import socket
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path.cwd() / "tests"))

def numeric_loopback(host):
    return host in ("127.0.0.1", "::1")

def only_loopback_connect(original):
    def checked(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6) and not numeric_loopback(address[0]):
            raise AssertionError("Unexpected external connection during release smoke")
        return original(sock, address)
    return checked

resolve = socket.getaddrinfo
def only_loopback_resolve(host, *args, **kwargs):
    if not numeric_loopback(host):
        raise AssertionError("Unexpected DNS lookup during release smoke")
    return resolve(host, *args, **kwargs)

with patch.object(socket.socket, "connect", only_loopback_connect(socket.socket.connect)), \
        patch.object(socket.socket, "connect_ex", only_loopback_connect(socket.socket.connect_ex)), \
        patch.object(socket, "getaddrinfo", only_loopback_resolve):
    from test_snapshot_transport import request
    import json
    from web_dashboard import app

    status, _, body = request("/api/health")
    health = json.loads(body)
    assert status == 200 and health["ok"] and health["service"] == "nexus"
    assert health["version"] == app.version == app.openapi()["info"]["version"]
    assert health["pid"] == os.getpid()
    print(f"Health API {health['version']}; plain ASGI startup read", flush=True)

    suite = unittest.defaultTestLoader.loadTestsFromNames((
        "test_engine_bootstrap", "test_native_snapshot_contract",
        "test_snapshot_transport", "test_web_dashboard",
        "test_snapshot_service", "test_data_cache", "test_gold_history",
    ))
    if not unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful():
        sys.exit(1)
PY
done
