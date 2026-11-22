# -*- coding: utf-8 -*-
"""MediaVideoAnalyzer 全局配置与路径。"""
import os
import shutil
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = PROJECT_ROOT / "output"
SECRETS_DIR = PROJECT_ROOT / "secrets"
DOUYIN_COOKIE_PATH = SECRETS_DIR / "douyin_cookie.txt"
AUTH_RUNTIME_DIR = OUTPUT_DIR / ".auth"
DATABASE_PATH = OUTPUT_DIR / "mva.sqlite3"

# 账号连接：每个平台一份独立的浏览器 profile 与 cookie 文件，避免串号。
# 重构后浏览器 profile 一律放在本项目 output/.auth 下，不再依赖已删除的
# yt-dlp 用的 Netscape cookie 统一放 secrets/。
COOKIE_PATHS = {
    "douyin": DOUYIN_COOKIE_PATH,
    "bilibili": SECRETS_DIR / "bilibili_cookie.txt",
    "xhs": SECRETS_DIR / "xhs_cookie.txt",
    "youtube": SECRETS_DIR / "youtube_cookie.txt",
}
YTDLP_COOKIE_PATHS = {
    "douyin": SECRETS_DIR / "douyin_cookies_netscape.txt",
    "bilibili": SECRETS_DIR / "bilibili_cookies_netscape.txt",
    "xhs": SECRETS_DIR / "xhs_cookies_netscape.txt",
    "youtube": SECRETS_DIR / "youtube_cookies_netscape.txt",
}
BROWSER_PROFILE_DIRS = {
    platform: AUTH_RUNTIME_DIR / "profiles" / platform for platform in
    ("douyin", "bilibili", "xhs", "youtube")
}
DOUYIN_BROWSER_DIR = BROWSER_PROFILE_DIRS["douyin"]  # 兼容旧引用
AUTH_PLATFORMS = ("douyin", "bilibili", "xhs", "youtube")
YTDLP_PLATFORMS = AUTH_PLATFORMS

# ZGCI Hub
ZGCI_BASE = os.environ.get("MVA_ZGCI_BASE", "https://hub.zgci.org")
ZGCI_KEY_PATH = Path.home() / ".hermes" / ".zgci_key"
LLM_MODEL = os.environ.get("MVA_LLM_MODEL", "glm")
ASR_MODEL = os.environ.get("MVA_ASR_MODEL", "qwen-asr")

# ASR 分段
ASR_CHUNK_SEC = 30          # qwen-asr ~30s/2048token 上限，保守切段
ASR_CHUNK_RETRY = 3
ASR_MIN_CHARS_PER_SEC = 1.0  # 中文口播约 2~4 字/秒，低于 1.0 字/秒视为转写可疑

PLATFORM_LABEL = {"douyin": "抖音", "bilibili": "B站", "xhs": "小红书", "youtube": "YouTube", "local": "本地"}

PLATFORM_COLOR = {
    "douyin": "#FE2C55",
    "bilibili": "#00AEEC",
    "xhs": "#FF2442",
    "youtube": "#D94336",
    "local": "#14110F",
}


def zgci_api_key() -> str:
    txt = ZGCI_KEY_PATH.read_text(encoding="utf-8").strip()
    if not txt:
        raise RuntimeError(f"ZGCI API key 为空: {ZGCI_KEY_PATH}")
    return txt


def douyin_cookie() -> str:
    """Read the local Douyin cookie without ever exposing it in logs or API data."""
    return platform_cookie("douyin")


# Playwright 的 add_cookies 需要显式 domain；只注入本站域，不跨站携带。
COOKIE_DOMAINS = {
    "douyin": ".douyin.com",
    "bilibili": ".bilibili.com",
    "xhs": ".xiaohongshu.com",
    "youtube": ".youtube.com",
}


def platform_cookie(platform: str) -> str:
    """读取本机保存的登录 Cookie（name=value; ...）。绝不写入日志或 API 响应。"""
    path = COOKIE_PATHS.get(platform)
    if path is None:
        return ""
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""


def platform_cookie_exists(platform: str) -> bool:
    return bool(platform_cookie(platform))


def cookie_pairs(platform: str) -> list[dict[str, str]]:
    """把本机 Cookie 文本还原成 Playwright 可注入的 cookie 字典列表。"""
    domain = COOKIE_DOMAINS.get(platform)
    if not domain:
        return []
    pairs: list[dict[str, str]] = []
    for part in platform_cookie(platform).split(";"):
        if "=" not in part:
            continue
        name, value = part.strip().split("=", 1)
        if name and value:
            pairs.append({"name": name, "value": value, "domain": domain, "path": "/"})
    return pairs


def write_private_cookie(path, text: str) -> None:
    """以 600 权限写入登录态文件，父目录 700。"""
    ensure_private_cookie_path()
    path.write_text(text, encoding="utf-8")
    path.chmod(0o600)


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


# ---------------------------------------------------------------- 额度计费
# 1 元 = 10 点。价格常量按真实用量校准（见 docs/design 压测记录）。
# LLM: glm 按 total_tokens 计费；ASR: qwen-asr 不返回 usage，按音频秒数计费。
CREDITS_PER_1K_TOKENS = 0.5      # 每 1000 token = 0.5 点（=0.05 元）
CREDITS_PER_ASR_MINUTE = 1.0     # 每 60 秒音频 = 1 点（=0.1 元）
FREE_TRIAL_CREDITS = 100         # 首次启动赠送的试用额度

# 预估模型：按视频时长推算总 token，用于提交前冻结与前端展示。
# 依据 docs/commercialization/04 的实测规模（12/30/60 分钟），线性拟合：
#   总 token ≈ 25000 + 1900 × 分钟数
# 12 分钟 → 47.8k｜30 分钟 → 82k｜60 分钟 → 139k（与 04 文档 §3 表一致）
ESTIMATE_BASE_TOKENS = 25000
ESTIMATE_TOKENS_PER_MINUTE = 1900
ESTIMATE_DEFAULT_MINUTES = 15.0   # 提交链接时尚未解析时长，先用典型值预估
ESTIMATE_BAND = 0.25              # 预估区间 ±25%，冻结按上限
MIN_ESTIMATE_MINUTES = 0.5


def credits_for_tokens(total_tokens: int) -> float:
    """LLM token 消耗折算点数。"""
    return round(max(0, int(total_tokens or 0)) / 1000 * CREDITS_PER_1K_TOKENS, 2)


def credits_for_audio(asr_seconds: float) -> float:
    """ASR 音频时长折算点数。"""
    return round(max(0.0, float(asr_seconds or 0)) / 60 * CREDITS_PER_ASR_MINUTE, 2)


def estimate_credits(duration_sec: float | None = None) -> dict:
    """按时长预估一份任务要花多少额度。

    duration_sec 未知（刚提交链接）时用 ESTIMATE_DEFAULT_MINUTES 兜底，
    并在返回值里标记 confidence，前端据此显示"按典型时长估算"。
    冻结额取区间上限，避免处理中追冻打扰用户；结算仍按真实用量多退少补。
    """
    known = bool(duration_sec and float(duration_sec) > 0)
    minutes = float(duration_sec) / 60 if known else ESTIMATE_DEFAULT_MINUTES
    minutes = max(MIN_ESTIMATE_MINUTES, minutes)
    tokens = int(ESTIMATE_BASE_TOKENS + ESTIMATE_TOKENS_PER_MINUTE * minutes)
    asr = credits_for_audio(minutes * 60)
    llm = credits_for_tokens(tokens)
    total = round(asr + llm, 2)
    return {
        "duration_sec": round(float(duration_sec), 1) if known else None,
        "minutes": round(minutes, 1),
        "estimated_tokens": tokens,
        "asr_credits": asr,
        "llm_credits": llm,
        "credits": total,
        "low": round(total * (1 - ESTIMATE_BAND), 1),
        "high": round(total * (1 + ESTIMATE_BAND), 1),
        "freeze": round(total * (1 + ESTIMATE_BAND), 1),
        "confidence": "exact" if known else "assumed",
    }



def credits_from_usage(usage: dict) -> dict:
    """把 ZGCI 用量累积器折算成可结算的账单明细。"""
    usage = usage or {}
    llm = credits_for_tokens(usage.get("total_tokens", 0))
    asr = credits_for_audio(usage.get("asr_seconds", 0))
    return {
        "llm_tokens": int(usage.get("total_tokens") or 0),
        "llm_calls": int(usage.get("llm_calls") or 0),
        "llm_credits": llm,
        "asr_seconds": round(float(usage.get("asr_seconds") or 0), 1),
        "asr_calls": int(usage.get("asr_calls") or 0),
        "asr_credits": asr,
        "total_credits": round(llm + asr, 2),
    }
