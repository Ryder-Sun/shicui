# -*- coding: utf-8 -*-
"""MediaVideoAnalyzer 全局配置与路径。"""
import os
import shutil
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MEDIACRAWLER_DIR = PROJECT_ROOT / "MediaCrawler"
VENV_PYTHON = MEDIACRAWLER_DIR / ".venv" / "bin" / "python"
OUTPUT_DIR = PROJECT_ROOT / "output"
SECRETS_DIR = PROJECT_ROOT / "secrets"
DOUYIN_COOKIE_PATH = SECRETS_DIR / "douyin_cookie.txt"
AUTH_RUNTIME_DIR = OUTPUT_DIR / ".auth"
DATABASE_PATH = OUTPUT_DIR / "mva.sqlite3"
DOUYIN_BROWSER_DIR = MEDIACRAWLER_DIR / "browser_data" / "dy_user_data_dir"

# ZGCI Hub
ZGCI_BASE = os.environ.get("MVA_ZGCI_BASE", "https://hub.zgci.org")
ZGCI_KEY_PATH = Path.home() / ".hermes" / ".zgci_key"
LLM_MODEL = os.environ.get("MVA_LLM_MODEL", "glm")
ASR_MODEL = os.environ.get("MVA_ASR_MODEL", "qwen-asr")

# ASR 分段
ASR_CHUNK_SEC = 30          # qwen-asr ~30s/2048token 上限，保守切段
ASR_CHUNK_RETRY = 3
ASR_MIN_CHARS_PER_SEC = 1.0  # 中文口播约 2~4 字/秒，低于 1.0 字/秒视为转写可疑

# 平台代号（MediaCrawler CLI）
PLATFORM_CODE = {"douyin": "dy", "bilibili": "bili", "xhs": "xhs"}

PLATFORM_LABEL = {"douyin": "抖音", "bilibili": "B站", "xhs": "小红书"}

PLATFORM_COLOR = {
    "douyin": "#FE2C55",
    "bilibili": "#00AEEC",
    "xhs": "#FF2442",
}


def zgci_api_key() -> str:
    txt = ZGCI_KEY_PATH.read_text(encoding="utf-8").strip()
    if not txt:
        raise RuntimeError(f"ZGCI API key 为空: {ZGCI_KEY_PATH}")
    return txt


def douyin_cookie() -> str:
    """Read the local Douyin cookie without ever exposing it in logs or API data."""
    try:
        return DOUYIN_COOKIE_PATH.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""


def ensure_private_cookie_path() -> None:
    """Create the private cookie directory/file parent with restrictive permissions."""
    SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        SECRETS_DIR.chmod(0o700)
    except OSError:
        pass


def ffmpeg_path() -> str:
    return shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"


def ffprobe_path() -> str:
    return shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
