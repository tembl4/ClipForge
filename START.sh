#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

echo "==================================================="
echo "  ClipForge — Twitch AI Clipper"
echo "==================================================="

command -v python3 >/dev/null 2>&1 || { echo "[Ошибка] Установите Python 3.11+"; exit 1; }
command -v ffmpeg >/dev/null 2>&1 || { echo "[Ошибка] Установите FFmpeg"; exit 1; }

[ -f ".env" ] || cp .env.example .env

if [ ! -d "backend/.venv" ]; then
  echo "[1/3] Создаю Python venv..."
  python3 -m venv backend/.venv
fi

if [ ! -f "backend/.venv/.deps_installed" ]; then
  echo "[2/3] Устанавливаю зависимости..."
  backend/.venv/bin/python -m pip install --upgrade pip --quiet
  backend/.venv/bin/pip install -r backend/requirements.txt
  touch backend/.venv/.deps_installed
fi

if [ ! -f "frontend/dist/index.html" ]; then
  echo "[3/3] Собираю веб-интерфейс..."
  (cd frontend && npm install --no-audit --no-fund && npm run build)
fi

echo "[OK] Приложение доступно на http://127.0.0.1:8000"
(sleep 2 && (xdg-open http://127.0.0.1:8000 2>/dev/null || open http://127.0.0.1:8000 2>/dev/null || true)) &

cd "$ROOT_DIR/backend"
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
