#!/usr/bin/env bash
# Native bootstrap chain: stage-0 -> stage-1 -> stage-2, without Python.
#
# The committed seed binary is produced once from bootstrap/nulldriver.null by
# bench/build_seed.sh (which necessarily needs the host VM). After that this
# script runs only Null binaries and the system C compiler:
#
#   stage 0 (seed nulldriver) compiles nulldriver.null -> stage1
#   stage 1 compiles nulldriver.null                   -> stage2
#   stage 1 IR and stage 2 IR must be byte-identical
#
# Usage: bash bench/native_bootstrap.sh [path-to-seed-binary]
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT=$(pwd)
WORK="$ROOT/bench/build/native_bootstrap"
SEED=${1:-"$ROOT/bootstrap/nulldriver-seed"}

if [ ! -x "$SEED" ]; then
    echo "seed binary not found: $SEED" >&2
    echo "build it once with: bash bench/build_seed.sh" >&2
    exit 1
fi
if ! command -v cc >/dev/null 2>&1; then
    echo "cc is required to assemble generated code" >&2
    exit 1
fi

rm -rf "$WORK"
mkdir -p "$WORK/stage1" "$WORK/stage2"

echo "== stage 0: seed compiles the driver source =="
( cd "$WORK/stage1" && "$SEED" "$ROOT/bootstrap/nulldriver.null" nulldriver )

echo "== stage 1: that binary compiles the driver source again =="
( cd "$WORK/stage2" && "$WORK/stage1/nulldriver" "$ROOT/bootstrap/nulldriver.null" nulldriver )

echo "== fixed point =="
if ! cmp -s "$WORK/stage1/nulldriver.ir" "$WORK/stage2/nulldriver.ir"; then
    echo "FAIL stage 1 and stage 2 IR differ" >&2
    diff "$WORK/stage1/nulldriver.ir" "$WORK/stage2/nulldriver.ir" | head -20 >&2
    exit 1
fi
echo "PASS native bootstrap fixed point: $(wc -l < "$WORK/stage1/nulldriver.ir") rows, no Python"
