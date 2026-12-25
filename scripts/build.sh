#!/bin/bash
set -euo pipefail
export LC_ALL=en_US.UTF-8 LANG=en_US.UTF-8
cd "$(dirname "$0")/.."
src="$PWD"
build="${1:-$PWD/build}"
out="${2:-$PWD/dist}"
mkdir -p "$build" "$out"
build=$(cd "$build" && pwd)
out=$(cd "$out" && pwd)
cd "$build"
stage=$(mktemp -d "$build/stage-XXXXXX")
app="$stage/PacketEmu.app"
cleanup() {
  if [[ -d "$stage/Previous.app" && ! -e "$out/PacketEmu.app" ]]; then
    mv "$stage/Previous.app" "$out/PacketEmu.app" || return 1
  fi
  rm -rf "$stage"
}
trap cleanup EXIT
res="$app/Contents/Resources"
mkdir -p "$app/Contents/MacOS" "$res/frontend"
python "$src/scripts/engine.py" "$res/Virtualization"
export ZIG_GLOBAL_CACHE_DIR="$build/zig-cache"
"${ZIG:-zig}" cc -target aarch64-linux-musl -Os -static -s -o "$res/Virtualization/peinit" "$src/native/android/GuestInit.c"
bash "$src/scripts/worker.sh" "$build"
cp "$src/native/Info.plist" "$app/Contents"
swift "$src/scripts/icon.swift" "$build/PacketEmu.iconset"
iconutil -c icns "$build/PacketEmu.iconset" -o "$res/PacketEmu.icns"
swiftc -O "$src"/native/*.swift -o "$app/Contents/MacOS/PacketEmu" -framework Cocoa -framework WebKit
cp "$src/frontend/"{index.html,style.css,icons.js,catalog.js,inspector.js,replay.js,debug.js,ios.js,app.js} "$res/frontend/"
ditto bin/PacketEngine "$res/PacketEngine"
# No system trust manager or privileged redirector is used by the app.
rm -rf "$res/PacketEngine/_internal/mitmproxy_macos/macos-certificate-truster.app"
rm -f "$res/PacketEngine/_internal/mitmproxy_macos/Mitmproxy Redirector.app.tar"
python "$src/scripts/notices.py" "$res/Notices"
codesign -s - --force "$app"
codesign --verify --strict "$app"
if [[ -d "$out/PacketEmu.app" ]]; then mv "$out/PacketEmu.app" "$stage/Previous.app"; fi
mv "$app" "$out/"
echo "$out/PacketEmu.app"
