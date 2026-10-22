# -*- coding: utf-8 -*-
"""调用 MediaCrawler 抓取指定视频: 元数据(jsonl) + 媒体文件(mp4/封面)。"""
import json
import os
import subprocess
import threading
from functools import wraps
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

from ..config import MEDIACRAWLER_DIR, PLATFORM_CODE, VENV_PYTHON, douyin_cookie

VIDEO_EXTS = {".mp4", ".m4s", ".flv", ".mov", ".mkv", ".webm"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def _env() -> dict:
    e = os.environ.copy()
    e["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + e.get("PATH", "")
    return e


def has_login_state(platform: str) -> bool:
    """是否存在已保存的浏览器登录态目录。"""
    code = PLATFORM_CODE[platform]
    bd = MEDIACRAWLER_DIR / "browser_data"
    if not bd.is_dir():
        return False
    return any(bd.glob(f"*{code}*"))


# Persistent browser profiles cannot be opened by concurrent crawler processes.
_browser_lock = threading.Lock()


def _serial_browser(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with _browser_lock:
            return function(*args, **kwargs)
    return wrapped


@_serial_browser
def run_crawler(
    platform: str,
    url: str,
    crawl_dir: Path,
    headless: bool = True,
    get_comments: bool = True,
    timeout: int = 900,
) -> Tuple[int, Path]:
    """跑 MediaCrawler detail 爬取。返回 (exit_code, 日志路径)。"""
    if not VENV_PYTHON.exists():
        raise RuntimeError(f"MediaCrawler venv 不存在: {VENV_PYTHON}, 先 uv sync")
    cmd = [
        str(VENV_PYTHON), "main.py",
        "--platform", PLATFORM_CODE[platform],
        # --lt 不传, 读 base_config.LOGIN_TYPE (当前 = cookie 注入)
        "--lt", "cookie",
        "--type", "detail",
        "--specified_id", url,
        "--get_media", "yes",
        "--get_comment", "yes" if get_comments else "no",
        "--save_data_option", "jsonl",
        "--save_data_path", str(crawl_dir),
        "--crawler_max_notes_count", "3",
        "--max_comments_count_singlenotes", "20",
        "--headless", "yes" if headless else "no",
        "--enable_ip_proxy", "no",
    ]
    # Cookie login remains the crawler's runtime mode.  The value is read from
    # the private local file and passed directly to the child process; it is
    # never included in logs or returned to callers.
    if platform == "douyin":
        cookie = douyin_cookie()
        if not cookie:
            raise RuntimeError("抖音登录态不存在，请先通过登录接口扫码登录")
        cmd.extend(["--cookies", cookie])
    crawl_dir.mkdir(parents=True, exist_ok=True)
    log = crawl_dir.parent / "crawler.log"
    with open(log, "w") as lf:
        proc = subprocess.Popen(
            cmd,
            cwd=str(MEDIACRAWLER_DIR),
            stdout=lf,
            stderr=subprocess.STDOUT,
            env=_env(),
        )
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
            raise RuntimeError(
                f"爬取超时({timeout}s)。若是首次使用需扫码登录, 请加 --login 重新运行; "
                f"也可能网络/风控卡住, 看日志: {log}"
            )
    return rc, log


def tail_log(log: Path, lines: int = 12) -> str:
    try:
        return "\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return "(日志不可读)"


def read_all_jsonl(crawl_dir: Path) -> Tuple[List[dict], List[dict]]:
    """读出 (内容记录, 评论记录)。按文件名/结构自动区分。"""
    contents: List[dict] = []
    comments: List[dict] = []
    for f in sorted(crawl_dir.rglob("*.jsonl")):
        name = f.name.lower()
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue
            is_comment = "comment" in name or _looks_like_comment(rec)
            (comments if is_comment else contents).append(rec)
    return contents, comments


def _looks_like_comment(rec: dict) -> bool:
    """无文件名线索时按字段判断: 评论有 text/content 但没有标题类字段。"""
    has_text = ("text" in rec) or ("content" in rec)
    has_title = any(k in rec for k in ("desc", "title", "aweme_id", "note_id", "bvid"))
    return has_text and not has_title


def find_media_files(crawl_dir: Path) -> Tuple[Optional[Path], Optional[Path]]:
    """在爬取目录中找 (最大视频文件, 最大图片文件)。"""
    video, cover = None, None
    for p in crawl_dir.rglob("*"):
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        if ext in VIDEO_EXTS:
            if video is None or p.stat().st_size > video.stat().st_size:
                video = p
        elif ext in IMAGE_EXTS:
            if cover is None or p.stat().st_size > cover.stat().st_size:
                cover = p
    return video, cover


def fetch_cover(meta_pic: Optional[str], out_dir: Path) -> Optional[Path]:
    """平台没给封面文件时, 直接下载元数据里的封面 URL。"""
    if not meta_pic:
        return None
    try:
        r = requests.get(meta_pic, timeout=30, verify=False,
                         headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code == 200 and len(r.content) > 1000:
            out = out_dir / "cover.img"
            out.write_bytes(r.content)
            return out
    except requests.RequestException:
        pass
    return None


def download_video_url(url: str, dest, platform: str):
    """兜底: 从播放地址直下视频。成功返回 Path, 失败返回 None。"""
    import requests
    ua = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
          "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
    referer = {
        "douyin": "https://www.douyin.com/",
        "bilibili": "https://www.bilibili.com/",
        "xhs": "https://www.xiaohongshu.com/",
    }.get(platform, "")
    headers = {"User-Agent": ua}
    if referer:
        headers["Referer"] = referer
    try:
        r = requests.get(url, headers=headers, timeout=180, stream=True, verify=False)
        r.raise_for_status()
        dest = Path(dest)
        tmp = dest.with_suffix(".part")
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                if chunk:
                    f.write(chunk)
        os.replace(tmp, dest)
        if dest.stat().st_size > 10000:
            return dest
        dest.unlink(missing_ok=True)
        return None
    except Exception:
        return None


# ---------------------------------------------------------------- CDP 预检


def cdp_enabled() -> bool:
    """MediaCrawler 是否启用 CDP 模式(连本机真实 Chrome)。"""
    try:
        import re as _re
        txt = (MEDIACRAWLER_DIR / "config" / "base_config.py").read_text()
        return bool(_re.search(r"ENABLE_CDP_MODE\s*=\s*True", txt))
    except OSError:
        return False


def cdp_port_open(port: int = 9222, host: str = "127.0.0.1") -> bool:
    import socket
    try:
        with socket.create_connection((host, port), timeout=2):
            return True
    except OSError:
        return False


def wait_cdp_port(timeout: int = 180, port: int = 9222) -> bool:
    import time as _t
    deadline = _t.time() + timeout
    while _t.time() < deadline:
        if cdp_port_open(port):
            return True
        _t.sleep(3)
    return cdp_port_open(port)
