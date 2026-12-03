#!/usr/bin/env bash
# 视萃 Web 服务启动器（不依赖已删除的 MediaCrawler 目录）
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$DIR/.venv/bin/python"
if [[ $# -gt 1 || ( $# -eq 1 && "$1" != "--setup-only" ) ]]; then
  echo "用法：$0 [--setup-only]" >&2
  exit 2
fi
if [ ! -x "$PY" ]; then
  if command -v uv >/dev/null 2>&1; then
    uv venv --python 3.13 "$DIR/.venv"
  else
    python3 -m venv "$DIR/.venv"
  fi
fi
if ! "$PY" -c 'import fastapi, uvicorn, python_multipart, requests, pydantic, playwright, pptx, yt_dlp' 2>/dev/null; then
  echo "· 安装视萃依赖 …"
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python "$PY" -r "$DIR/requirements.txt"
  else
    "$PY" -m pip install -r "$DIR/requirements.txt"
  fi
fi
if [[ ${1:-} == "--setup-only" ]]; then
  echo "· 依赖就绪。若需要浏览器登录，请执行："$PY" -m playwright install chromium"
  exit 0
fi
cd "$DIR"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
exec "$PY" -m uvicorn app.server:app --host 127.0.0.1 --port "${MVA_PORT:-8080}"
