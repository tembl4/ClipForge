#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if [ ! -f ".env" ]; then
  cp .env.example .env
  echo "[setup] Created .env from .env.example"
fi

if [ ! -d "backend/.venv" ]; then
  echo "[setup] Creating Python virtual environment..."
  python3 -m venv backend/.venv
fi

echo "[setup] Installing backend dependencies..."
backend/.venv/bin/python -m pip install --upgrade pip
backend/.venv/bin/pip install -r backend/requirements.txt

if [ ! -d "frontend/node_modules" ]; then
  echo "[setup] Installing frontend dependencies..."
  (cd frontend && npm install)
fi

cleanup() {
  if [ -n "${BACKEND_PID:-}" ]; then
    kill "$BACKEND_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

echo "[run] Starting Backend (http://localhost:8000) and Frontend (http://localhost:5173)..."
(cd backend && .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload) &
BACKEND_PID=$!

(cd frontend && npm run dev -- --host 0.0.0.0 --port 5173)
