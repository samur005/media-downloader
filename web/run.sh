#!/usr/bin/env bash
# Запуск универсального загрузчика медиа.
#   ./run.sh            — на переднем плане (порт 8080)
#   ./run.sh --bg       — в фоне (nohup), PID в downloader.pid, лог в downloader.log
#   ./run.sh --stop     — остановить фоновый процесс
# Переменные: HOST (0.0.0.0), PORT (8080), AUTH_USER/AUTH_PASS (необязательная Basic-авторизация)
set -euo pipefail
cd "$(dirname "$0")"
HOST="${HOST:-0.0.0.0}"; PORT="${PORT:-8080}"

if [[ "${1:-}" == "--stop" ]]; then
  if [[ -f downloader.pid ]] && kill -0 "$(cat downloader.pid)" 2>/dev/null; then
    kill "$(cat downloader.pid)"; rm -f downloader.pid; echo "Остановлено."
  else echo "Не запущено."; fi
  exit 0
fi

command -v ffmpeg >/dev/null || { echo "Не найден ffmpeg: sudo apt install ffmpeg" >&2; exit 1; }
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv
fi
if ! .venv/bin/python -c "import fastapi, uvicorn, httpx, yt_dlp, multipart" 2>/dev/null; then
  .venv/bin/pip install -q -r requirements.txt
fi
mkdir -p data
CMD=(.venv/bin/python -m uvicorn app:app --host "$HOST" --port "$PORT" --no-access-log)
if [[ "${1:-}" == "--bg" ]]; then
  if [[ -f downloader.pid ]] && kill -0 "$(cat downloader.pid)" 2>/dev/null; then
    echo "Уже запущено, PID $(cat downloader.pid)"; exit 0
  fi
  nohup "${CMD[@]}" >> downloader.log 2>&1 &
  echo $! > downloader.pid
  echo "Запущено: http://$HOST:$PORT  PID $(cat downloader.pid)"
else
  exec "${CMD[@]}"
fi
