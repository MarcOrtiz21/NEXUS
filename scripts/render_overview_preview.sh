#!/usr/bin/env bash
# Render ContentView offscreen with a fixture and no engine. macOS/Xcode only.
set -euo pipefail
candidate="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export SDKROOT="${SDKROOT:-$(xcrun --sdk macosx --show-sdk-path)}"
target="${2:?specify an output directory}"
mkdir -p "$target"
target="$(cd "$target" && pwd)"
tmp="$(mktemp -d -t nexus-preview)"
trap 'rm -rf -- "$tmp"' EXIT

compile() {
    local source="$1" label="$2" f
    local files=()
    for f in "$source"/native/Sources/NEXUS/*.swift; do
        [[ "$f" == */NEXUSApp.swift ]] || files+=("$f")
    done
    swiftc -parse-as-library -O -whole-module-optimization -sdk "$SDKROOT" \
        "${files[@]}" "$candidate/native/Tests/RenderOverviewPreview.swift" -o "$tmp/$label"
}

render() {
    local label="$1" clock="$2"
    mkdir -p "$tmp/home-$label"
    env -i HOME="$tmp/home-$label" PATH="$PATH" "$tmp/$label" \
        "$candidate/tests/fixtures/native_snapshot.json" "$target" "$label" "$clock"
}

if [[ "$1" == "--compare" ]]; then
    baseline="${3:?specify a baseline source directory}"
    compile "$baseline" before
    compile "$candidate" after
    # Compile first, so both sides render within seconds of the same clock.
    clock="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
    render before "$clock"
    render after "$clock"
else
    label="${3:-overview}"
    compile "${1:-$candidate}" "$label"
    render "$label" "$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
fi
