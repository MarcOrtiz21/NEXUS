#!/usr/bin/env bash
# Render ContentView offscreen with a fixture and no engine. macOS/Xcode only.
set -euo pipefail
candidate="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export SDKROOT="${SDKROOT:-$(xcrun --sdk macosx --show-sdk-path)}"
source="${1:-$candidate}"
target="${2:?specify an output directory}"
label="${3:-overview}"
mkdir -p "$target"
target="$(cd "$target" && pwd)"
tmp="$(mktemp -d -t nexus-preview)"
trap 'rm -rf -- "$tmp"' EXIT
files=()
for f in "$source"/native/Sources/NEXUS/*.swift; do
    [[ "$f" == */NEXUSApp.swift ]] || files+=("$f")
done
swiftc -parse-as-library -O -whole-module-optimization -sdk "$SDKROOT" \
    "${files[@]}" "$candidate/native/Tests/RenderOverviewPreview.swift" -o "$tmp/preview"
mkdir -p "$tmp/home"
env -i HOME="$tmp/home" PATH="$PATH" "$tmp/preview" "$candidate/tests/fixtures/native_snapshot.json" "$target" "$label"
