#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

export PYTHONPATH="$ROOT_DIR/src${PYTHONPATH:+:$PYTHONPATH}"

echo "1/2 Training contextual operator selector on seed-split ALNS experiences..."
"$ROOT_DIR/.venv/bin/python" -m prj287.cli train-selector --iterations-per-seed 35

echo "2/2 Running fair multi-seed benchmark (demo-small; seeds 42,7,19,31,55; scenarios base,low,high)..."
"$ROOT_DIR/.venv/bin/python" -m prj287.cli benchmark \
  --instance demo-small \
  --seeds 42,7,19,31,55 \
  --scenarios base,low,high \
  --iterations 50 \
  --time-limit 15.0

echo "Benchmark artifacts written to:"
echo "  - $ROOT_DIR/artifacts/benchmark_summary.json"
echo "  - $ROOT_DIR/artifacts/benchmark_summary.csv"
