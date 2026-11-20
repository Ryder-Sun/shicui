#!/usr/bin/env bash
# 视萃命令行启动器（不依赖已删除的 MediaCrawler 目录）
# 用法: ./run.sh "粘贴抖音/B站/小红书/YouTube 分享文本或链接" [--no-comments]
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
fi
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
exec "$PY" -m app.cli "$@"
