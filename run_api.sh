#!/usr/bin/env bash
# 视萃 Web 服务启动器（不依赖已删除的 MediaCrawler 目录）
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$DIR/.venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "· 首次运行，正在创建本机 Python 环境并安装依赖 …"
  if command -v uv >/dev/null 2>&1; then
    uv venv --python 3.13 "$DIR/.venv" >/dev/null
    uv pip install --python "$PY" -r "$DIR/requirements.txt" >/dev/null
  else
    python3 -m venv "$DIR/.venv"
    "$PY" -m pip install -q --upgrade pip
    "$PY" -m pip install -q -r "$DIR/requirements.txt"
  fi
  echo "· 依赖就绪。若需要浏览器登录，请执行：\"$PY\" -m playwright install chromium"
fi
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
exec "$PY" -m uvicorn app.server:app --host 127.0.0.1 --port "${MVA_PORT:-8080}"
