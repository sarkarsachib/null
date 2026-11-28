#!/usr/bin/env bash
# One-time seed build for the native bootstrap chain.
#
# This is the only step that needs the Python host VM: it compiles the linked
# Null driver source to assembly using bootstrap/emitter.null and
# bootstrap/native.null, then assembles it with cc. The resulting binary is the
# stage-0 seed consumed by bench/native_bootstrap.sh, which needs no Python.
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT=$(pwd)
WORK="$ROOT/bench/build/seed"
SEED="$ROOT/bootstrap/nulldriver-seed"

if [ ! -x "$ROOT/venv/bin/python" ]; then
    echo "venv/bin/python is required for the one-time seed build" >&2
    exit 1
fi

rm -rf "$WORK"
mkdir -p "$WORK/bootstrap"
cp "$ROOT/bootstrap/nulldriver.null" "$WORK/bootstrap/input.null"
touch "$WORK/bootstrap/compile-only.flag"

echo "== emit driver IR =="
( cd "$WORK" && env PYTHONPATH="$ROOT/src" "$ROOT/venv/bin/python" \
    "$ROOT/bench/stage_runner.py" "$ROOT/bootstrap/emitter.null" )

echo "== lower driver IR =="
( cd "$WORK" && env PYTHONPATH="$ROOT/src" "$ROOT/venv/bin/python" \
    "$ROOT/bench/stage_runner.py" "$ROOT/bootstrap/native.null" )

if grep -q '^FALLBACK' "$WORK/bootstrap/backend.report"; then
    echo "FAIL the backend could not lower its own driver" >&2
    grep '^FALLBACK' "$WORK/bootstrap/backend.report" | head -5 >&2
    exit 1
fi

cc -O0 -o "$SEED" "$WORK/bootstrap/program.s"
echo "seed written to $SEED"
