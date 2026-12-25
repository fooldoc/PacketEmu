#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

usage() {
  cat <<'EOF'
用法：./build.sh [run|build|dmg]
  run     编译并启动 PacketEmu（默认）
  build   强制重新编译 dist/PacketEmu.app，不启动
  dmg     打包 dist/PacketEmu-<版本>.dmg，不启动
run 和 dmg 在源码未变化时复用已校验的 App。
EOF
}

fail() { echo "错误：$*" >&2; exit 1; }
mode=${1:-run}
[[ $# -le 1 ]] || { usage >&2; exit 2; }
case "$mode" in
  run|build|dmg) ;;
  --dmg) mode=dmg ;;
  -h|--help) usage; exit 0 ;;
  *) usage >&2; exit 2 ;;
esac
[[ $(uname -s) == Darwin && $(uname -m) == arm64 ]] || fail "请在 Apple 芯片 Mac 上原生运行。"
out="$PWD/dist"
stamp=build/app.sha256
# Package an update without replacing a live bundle or interrupting a capture.
if [[ "$mode" == dmg ]] && ps -ax -o comm= | grep -Fx "$out/PacketEmu.app/Contents/MacOS/PacketEmu" >/dev/null; then
  out="$out/$(plutil -extract CFBundleShortVersionString raw native/Info.plist)"
  stamp="build/app-$(basename "$out").sha256"
fi
app="$out/PacketEmu.app"

prepare_tools() {
  xcrun --find swiftc >/dev/null || fail "请先运行 xcode-select --install。"
  if [[ -z ${JAVA_HOME:-} ]]; then
    for version in 21 17; do
      JAVA_HOME="/opt/homebrew/opt/openjdk@$version/libexec/openjdk.jdk/Contents/Home"
      [[ -x "$JAVA_HOME/bin/javac" ]] && break
      JAVA_HOME=$(/usr/libexec/java_home -F -v "$version" 2>/dev/null || true)
      [[ -n "$JAVA_HOME" ]] && break
    done
  fi
  [[ -x "$JAVA_HOME/bin/javac" ]] || fail "请安装 JDK 21 或 17，并设置 JAVA_HOME。"
  export JAVA_HOME

  export PATH="$PWD/build/tools/bin:$PATH"
  if ! command -v uv >/dev/null; then
    python3 -m pip install --disable-pip-version-check --target build/tools uv==0.14.0
  fi
  export UV_PYTHON_INSTALL_DIR="$PWD/build/python"
  if [[ ! -x build/venv/bin/python ]]; then
    uv venv --python 3.12 build/venv
  fi
  export PATH="$PWD/build/venv/bin:$PATH"
  uv pip install --python "$PWD/build/venv/bin/python" -r requirements.txt
  if [[ -z ${ZIG:-} ]]; then
    if [[ $(zig version 2>/dev/null || true) == 0.13.0 ]]; then
      ZIG=$(command -v zig)
    else
      ZIG="$PWD/build/zig-tool/ziglang/zig"
      if [[ ! -x "$ZIG" ]]; then
        uv pip install --python "$PWD/build/venv/bin/python" --target build/zig-tool ziglang==0.13.0
      fi
    fi
  fi
  export ZIG
}

make_dmg() {
  local version target
  version=$(plutil -extract CFBundleShortVersionString raw "$app/Contents/Info.plist")
  target="$PWD/dist/PacketEmu-$version.dmg"
  stage=$(mktemp -d "$PWD/build/dmg-XXXXXX")
  trap 'rm -rf "$stage"' EXIT
  mkdir "$stage/root"
  ditto "$app" "$stage/root/PacketEmu.app"
  ln -s /Applications "$stage/root/Applications"
  hdiutil create -volname PacketEmu -srcfolder "$stage/root" -fs HFS+ -format UDZO "$stage/image.dmg"
  hdiutil verify "$stage/image.dmg"
  mv -f "$stage/image.dmg" "$target"
  echo "已生成 $target"
}

# Hash file names and contents so renames and deletions also invalidate the app.
fingerprint=$(find build.sh requirements.txt frontend native packetemu scripts \
  -type f ! -name '.DS_Store' ! -name '*.pyc' ! -path '*/__pycache__/*' \
  -exec shasum -a 256 {} + | LC_ALL=C sort | shasum -a 256)
if [[ "$mode" != build && -f "$stamp" && "$(<"$stamp")" == "$fingerprint" ]] &&
   codesign --verify --strict "$app" 2>/dev/null; then
  echo "复用 $app"
else
  # A separately installed copy can keep capturing while we package dist/.
  if ps -ax -o comm= | grep -Fx "$app/Contents/MacOS/PacketEmu" >/dev/null; then
    fail "需要重新编译，请先用 ⌘Q 退出正在运行的 PacketEmu。"
  fi
  mkdir -p build
  prepare_tools
  export MACOSX_DEPLOYMENT_TARGET=15.0
  bash scripts/build.sh "$PWD/build" "$out"
  echo "$fingerprint" > "$stamp"
fi
case "$mode" in
  run)
    if pgrep -x PacketEmu >/dev/null && ! ps -ax -o comm= | grep -Fx "$app/Contents/MacOS/PacketEmu" >/dev/null; then
      fail "另一个版本的 PacketEmu 正在运行，请先退出再启动新版。"
    fi
    open "$app" ;;
  dmg) make_dmg ;;
esac
