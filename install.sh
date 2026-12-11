#!/usr/bin/env bash
# ATLAS — One-Command macOS / Linux Desktop Software Installer

set -e

echo "=================================================="
echo "  ATLAS Desktop Assistant Installer (macOS/Linux)"
echo "=================================================="

PYTHON_BIN=""
if command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="python3"
elif command -v python >/dev/null 2>&1; then
  PYTHON_BIN="python"
else
  echo "[ERROR] Python 3.11+ is required."
  exit 1
fi

if ! command -v node >/dev/null 2>&1; then
  echo "[ERROR] Node.js 18+ is required."
  exit 1
fi

echo "[1/4] Setting up Python virtual environment (.venv)..."
if [ ! -d ".venv" ]; then
  "$PYTHON_BIN" -m venv .venv
fi
VENV_PY="./.venv/bin/python"

echo "[2/4] Installing Python dependencies..."
"$VENV_PY" -m pip install --upgrade pip
"$VENV_PY" -m pip install -r requirements.txt

echo "[3/4] Installing Electron desktop runtime & Node packages..."
npm install
npx playwright install chromium

echo "[4/4] Building desktop bundle & initializing config..."
npm run build:electron
"$VENV_PY" scripts/setup.py

echo ""
echo "ATLAS Desktop Software installed!"
echo "Launch the desktop app anytime with: npm start"
echo "Package an OS installer (.dmg / .AppImage) with: npm run dist"
