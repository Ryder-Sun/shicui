#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$DIR/MediaCrawler/.venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "✗ MediaCrawler venv 不存在，请先在 MediaCrawler 目录执行 uv sync"
  exit 1
fi
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
exec "$PY" -m uvicorn app.server:app --host 127.0.0.1 --port "${MVA_PORT:-8080}"
