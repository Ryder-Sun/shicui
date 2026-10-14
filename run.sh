#!/usr/bin/env bash
# 视萃启动器
# 用法: ./run.sh "粘贴抖音/B站/小红书分享文本或链接" [--login] [--no-comments]
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$DIR/MediaCrawler/.venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "✗ MediaCrawler venv 不存在, 先: cd MediaCrawler && uv sync && uv run playwright install chromium"
  exit 1
fi
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
exec "$PY" -m app.cli "$@"
