#!/usr/bin/env bash
# Build libprism (dylib on macOS, .so on Linux) from the pinned Prism
# source and copy it, with its license texts, into packaging/, where
# BlindPilot.spec picks it up. Re-runnable: trees are reused, the pin wins.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PIN="4f5d359a887c7e67ac730685585450b37baf95c9"
SCRATCH="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
SOURCE="${PRISM_SOURCE:-$SCRATCH/bp-prism-src}"
BUILD="${PRISM_BUILD:-$SCRATCH/bp-prism-build}"

if [ ! -d "$SOURCE/.git" ]; then
  git clone --depth 1 https://github.com/ethindp/prism "$SOURCE"
fi
git -C "$SOURCE" fetch --depth 1 origin "$PIN"
git -C "$SOURCE" checkout --quiet "$PIN"

cmake -S "$SOURCE" -B "$BUILD" -DCMAKE_BUILD_TYPE=Release \
  -DPRISM_ENABLE_TESTS=OFF -DPRISM_ENABLE_DEMOS=OFF -DBUILD_SHARED_LIBS=ON
cmake --build "$BUILD" -j 4

case "$(uname -s)" in
  Darwin) LIB="libprism.dylib" ;;
  *) LIB="libprism.so" ;;
esac
BUILT="$(find "$BUILD" -name "$LIB" -type f | head -n 1)"
if [ -z "$BUILT" ]; then
  echo "Prism build reported success but $LIB was not created" >&2
  exit 1
fi
cp "$BUILT" "$ROOT/packaging/$LIB"
rm -rf "$ROOT/packaging/prism-licenses"
cp -R "$SOURCE/LICENSES" "$ROOT/packaging/prism-licenses"
echo "Built $ROOT/packaging/$LIB"
