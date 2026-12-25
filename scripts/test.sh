#!/bin/bash
# Run the three suites without touching the installed app's data.
set -euo pipefail
cd "$(dirname "$0")/.."
scratch="$(mktemp -d "${TMPDIR:-/tmp}/packetemu-tests.XXXXXX")"
trap 'rm -rf "$scratch"' EXIT
export PACKETEMU_HOME="$scratch/home"
unset PACKETEMU_SDK PACKETEMU_ENGINE
python -m unittest discover -s tests -v
node --test tests/catalog.test.cjs

swiftc native/FrameReader.swift tests/FrameReaderTests.swift -framework Cocoa -o "$scratch/frames"
"$scratch/frames"
swiftc native/WindowPlacement.swift tests/WindowPlacementTests.swift -o "$scratch/windows"
"$scratch/windows"
swiftc native/Screen.swift native/FrameReader.swift native/WindowPlacement.swift \
  tests/KeyboardTests.swift -framework Cocoa -o "$scratch/keyboard"
"$scratch/keyboard"
