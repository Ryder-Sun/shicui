# -*- coding: utf-8 -*-
"""统一视频采集：yt-dlp 产出标准 jsonl 元数据 + 媒体文件。

重构说明：MediaCrawler 目录已从仓库删除，本模块不再调用任何外部仓库的
main.py / venv / browser_data。四个平台（抖音 / B站 / 小红书 / YouTube）
统一由本机 yt-dlp 承接，登录态取自 secrets/<platform>_cookies_netscape.txt
（用户在本系统内连接账号时自动导出）。
"""
import contextlib
import json
import os
import shutil
import subprocess
import sys
import threading
from functools import wraps
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests

from ..config import YTDLP_COOKIE_PATHS, platform_cookie_exists

VIDEO_EXTS = {".mp4", ".m4s", ".flv", ".mov", ".mkv", ".webm"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def _env() -> dict:
    e = os.environ.copy()
    e["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + e.get("PATH", "")
    return e


# 同一账号 Cookie 不宜被并发进程反复改写，采集任务串行执行。
_browser_lock = threading.Lock()


def _serial_browser(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        with _browser_lock:
            return function(*args, **kwargs)
    return wrapped


def has_login_state(platform: str) -> bool:
    """是否存在本机保存的登录 Cookie（明文或 Netscape 格式任一即可）。"""
    if platform not in YTDLP_COOKIE_PATHS:
        return False
    return platform_cookie_exists(platform) or YTDLP_COOKIE_PATHS[platform].is_file()


@_serial_browser
def run_crawler(
    platform: str,
    url: str,
    crawl_dir: Path,
    headless: bool = True,
    get_comments: bool = True,
    timeout: int = 900,
) -> Tuple[int, Path]:
    """采集单个视频。返回 (exit_code, 日志路径)。

    jsonl 字段布局与旧采集链保持一致，因此 parse_meta / audio / ASR / 分析
    流水线完全复用；headless 保留在签名里以兼容既有调用方。
    """
    _ = headless
    try:
        return _run_ytdlp(platform, url, crawl_dir, timeout, get_comments)
    except RuntimeError as exc:
        # 抖音 ArgusSecurity 风控会让 yt-dlp 直连 detail API 失败；
        # 降级到浏览器签名通道，让页面 JS 完成 a_bogus 签名后截获响应。
        msg = str(exc)
        is_fresh_cookie = "Fresh cookies" in msg or "not necessarily logged in" in msg
        if platform == "douyin" and is_fresh_cookie:
            from .browser_capture import capture_douyin
            rc, logpath = capture_douyin(url, crawl_dir, timeout)
            if rc == 0:
                return rc, logpath
            raise RuntimeError(f"yt-dlp 与浏览器降级采集均失败: {logpath}") from exc
        raise


# ---------------------------------------------------------------- yt-dlp


def _ytdlp_base() -> list[str]:
    """优先用 PATH 里的 yt-dlp，否则用当前解释器里的 yt_dlp 模块。"""
    exe = shutil.which("yt-dlp")
    if exe:
        return [exe]
    return [sys.executable, "-m", "yt_dlp"]


def _common_args(platform: str) -> list[str]:
    args = [
        "--no-playlist",
        "--no-warnings",
        "--socket-timeout", "30",
        "--retries", "2",
    ]
    cookie_file = YTDLP_COOKIE_PATHS.get(platform)
    if cookie_file and cookie_file.is_file():
        args += ["--cookies", str(cookie_file)]
    if platform == "youtube":
        args += ["--extractor-args", "youtubetab:skip=authcheck"]
    return args


def _dump_meta(base: list[str], args: list[str], url: str, want_comments: bool) -> dict:
    """--dump-json 拿元数据；评论不被该提取器支持时自动降级重试。"""
    attempts = [args + (["--write-comments"] if want_comments else [])]
    if want_comments:
        attempts.append(args)
    errors: list[str] = []
    for extra in attempts:
        cmd = base + extra + ["--dump-json", "--skip-download", url]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, env=_env())
        if proc.returncode == 0 and proc.stdout.strip():
            try:
                payload = json.loads(proc.stdout.strip().splitlines()[-1])
            except ValueError:
                errors.append("元数据不是合法 JSON")
                continue
            if isinstance(payload, dict) and payload.get("id"):
                return payload
        errors.append((proc.stderr or f"退出码 {proc.returncode}")[-400:])
    raise RuntimeError("yt-dlp 元数据读取失败：" + " | ".join(errors[-2:]))


def _run_ytdlp(
    platform: str, url: str, crawl_dir: Path, timeout: int, get_comments: bool
) -> Tuple[int, Path]:
    base = _ytdlp_base()
    args = _common_args(platform)
    crawl_dir.mkdir(parents=True, exist_ok=True)
    log = crawl_dir.parent / "crawler.log"

    with open(log, "w", encoding="utf-8") as lf:
        try:
            payload = _dump_meta(base, args, url, get_comments)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("yt-dlp 读取元数据超时") from exc

        (crawl_dir / f"detail_contents_{platform}.jsonl").write_text(
            json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        comments = payload.get("comments") or []
        if isinstance(comments, list) and comments:
            lines = []
            for comment in comments[:20]:
                if not isinstance(comment, dict) or not comment.get("text"):
                    continue
                lines.append(json.dumps({
                    "text": comment.get("text"),
                    "user": {"nickname": comment.get("author") or "匿名"},
                    "like_count": comment.get("like_count") or 0,
                }, ensure_ascii=False))
            if lines:
                (crawl_dir / f"detail_comments_{platform}.jsonl").write_text(
                    "\n".join(lines) + "\n", encoding="utf-8"
                )

        # 封面作为 best-effort：失败时由 cli 用元数据里的 thumbnail 兜底。
        with contextlib.suppress(Exception):
            thumb = subprocess.run(
                base + args + [
                    "--skip-download", "--write-thumbnail",
                    "-o", str(crawl_dir / "cover.%(ext)s"), url,
                ],
                stdout=lf, stderr=subprocess.STDOUT, timeout=90, env=_env(),
            )
            if thumb.returncode != 0:
                lf.write("封面下载失败，交由元数据 URL 兜底\n")

        output = str(crawl_dir / f"video_{platform}.%(ext)s")
        dl = subprocess.Popen(
            base + args + [
                "-f", "best[height<=720]/best",
                "--merge-output-format", "mp4",
                "-o", output, url,
            ],
            stdout=lf, stderr=subprocess.STDOUT, env=_env(),
        )
        try:
            rc = dl.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            dl.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                dl.wait(10)
            if dl.poll() is None:
                dl.kill()
            raise RuntimeError(f"yt-dlp 下载超时({timeout}s)，详见 {log}")
    if rc != 0:
        raise RuntimeError(f"yt-dlp 退出码 {rc}: {tail_log(log)}")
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
            out = out_dir / "cover.jpg"
            out.write_bytes(r.content)
            return out
    except requests.RequestException:
        pass
    return None


def download_video_url(url: str, dest, platform: str):
    """兜底: 从播放地址直下视频。成功返回 Path, 失败返回 None。"""
    ua = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
          "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
    referer = {
        "douyin": "https://www.douyin.com/",
        "bilibili": "https://www.bilibili.com/",
        "xhs": "https://www.xiaohongshu.com/",
        "youtube": "https://www.youtube.com/",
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


# ---------------------------------------------------------------- 兼容接口
# 旧 CLI 会在采集前检查 CDP 调试端口。重构后采集全部走 yt-dlp，
# 不再需要连接本机真实 Chrome；保留函数以免旧调用方 AttributeError。


def cdp_enabled() -> bool:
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
