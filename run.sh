#!/usr/bin/env bash
# TankerWatch launcher for macOS / Linux: creates a venv, installs deps, seeds config, starts the app.
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
    echo "python3 not found. Install Python 3.13 and re-run." >&2
    exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
    echo "[TankerWatch] creating virtual environment..."
    "$PYTHON" -m venv .venv
fi
PY=".venv/bin/python"

echo "[TankerWatch] installing / updating dependencies..."
"$PY" -m pip install --upgrade pip >/dev/null
"$PY" -m pip install -r requirements.txt

if [ ! -f "config.yaml" ]; then
    echo "[TankerWatch] creating config.yaml from config.example.yaml"
    cp config.example.yaml config.yaml
fi

echo "[TankerWatch] starting..."
exec "$PY" app.py "$@"
