#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

export PYTHONPATH="$ROOT_DIR/src${PYTHONPATH:+:$PYTHONPATH}"

if [ ! -d "$ROOT_DIR/.venv" ]; then
  echo "Error: Python virtualenv not found at $ROOT_DIR/.venv"
  echo "Create it with: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"
  exit 1
fi

if [ ! -d "$ROOT_DIR/frontend/dist" ]; then
  echo "Building frontend bundle..."
  npm --prefix "$ROOT_DIR/frontend" run build
fi

echo "Starting PRJ-287 MVP server (API + UI) at http://127.0.0.1:8000 ..."
exec "$ROOT_DIR/.venv/Scripts/uvicorn.exe" prj287.api:app --host 127.0.0.1 --port 8000
