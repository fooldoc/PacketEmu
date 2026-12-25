#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
export LC_ALL=en_US.UTF-8 LANG=en_US.UTF-8
out="${1:-$PWD/build}"
mkdir -p "$out"
bash scripts/input.sh "$out"
python -m PyInstaller -y \
  --clean \
  --name PacketEngine \
  --paths . \
  --hidden-import packetemu.__main__ \
  --add-data "$PWD/packetemu/models.json:packetemu" \
  --add-data "$out/guest-input/PacketInput.jar:packetemu" \
  --collect-all mitmproxy \
  --collect-all mitmproxy_rs \
  --collect-all mitmproxy_macos \
  --collect-all apkutils2 \
  --collect-all cigam \
  --copy-metadata mitmproxy \
  --distpath "$out/bin" \
  --workpath "$out/temp" \
  --specpath "$out" native/worker.py
