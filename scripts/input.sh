#!/bin/bash
set -euo pipefail
build="$1"
src="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$build/guest-input"
cd "$build"
if [[ ! -f r8.jar ]]; then
  curl --retry 3 -fsSL 'https://dl.google.com/dl/android/maven2/com/android/tools/r8/8.7.18/r8-8.7.18.jar' -o r8.jar
fi
echo '58366f77067207c39a17d469de7b05701d2877212a9c55201bcb0af43e59e903  r8.jar' | shasum -a 256 -c -
if [[ -n "${JAVA_HOME:-}" ]]; then export PATH="$JAVA_HOME/bin:$PATH"; fi
javac --release 8 -d guest-input "$src/native/android/PacketInput.java"
java -cp r8.jar com.android.tools.r8.D8 --min-api 23 --output guest-input/PacketInput.jar guest-input/PacketInput.class
