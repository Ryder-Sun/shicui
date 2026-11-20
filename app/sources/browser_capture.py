# -*- coding: utf-8 -*-
"""浏览器签名采集降级通道。

抖音自 2025 起启用 ArgusSecurity 风控：yt-dlp 直连 aweme/detail API 会被
`Blocked by ArgusSecurityPlugin Uifid Not Found` 拦截，且需要浏览器 JS 实时
计算的 a_bogus 签名，静态 cookie 文件无解。

本模块用本机 Chrome 打开分享页，让页面 JS 自己完成签名并发出 detail 请求，
我们只「截获」返回的 200 响应，再从 play_addr 下载视频。产出与 yt-dlp 完全
一致的 crawl/ 目录结构（detail_contents_<platform>.jsonl + 视频 + 封面），
因此下游 parse_meta / audio / ASR / 分析链路零改动。

设计原则：
- 只在 yt-dlp 明确失败时降级，不影响 B站/小红书/YouTube
- 不打印、不落盘任何 cookie 明文到对外可见的位置
- 失败时抛 RuntimeError，由调用方按常规任务失败流程处理
"""
import contextlib
import json
import time
from pathlib import Path
from typing import Optional, Tuple

import requests
import urllib3

urllib3.disable_warnings()

# 桌面 UA 才能拿到完整风控 cookie（UIFID / s_v_web_id / __ac_signature）；
# 移动端 UA 只能拿到 ttwid，detail API 仍会被拦。
DESKTOP_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)
CHROME_PATHS = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
]

VIDEO_EXTS = {".mp4": "video/mp4", ".webm": "video/webm", ".m4s": "video/mp4"}


def _find_chrome() -> Optional[str]:
    import os
    for p in CHROME_PATHS:
        if os.path.isfile(p):
            return p
    return None


def _intercept_detail(url: str, wait_sec: int) -> Tuple[Optional[dict], dict]:
    """用浏览器打开页面，截获 aweme/detail 的 200 响应。返回 (detail, cookie_dict)。"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("浏览器降级采集需要 playwright，请先安装") from exc

    chrome = _find_chrome()
    if not chrome:
        raise RuntimeError("浏览器降级采集需要本机安装 Chrome/Chromium")

    box: dict = {"detail": None, "cookies": {}}

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=chrome,
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        ctx = browser.new_context(user_agent=DESKTOP_UA, viewport={"width": 1440, "height": 900})
        # 隐藏自动化特征，降低被风控识别概率
        ctx.add_init_script('Object.defineProperty(navigator,"webdriver",{get:()=>undefined})')
        page = ctx.new_page()

        def on_response(resp):
            if box["detail"] is not None:
                return
            if "aweme/detail" not in resp.url or resp.status != 200:
                return
            try:
                body = resp.json()
            except Exception:
                return
            detail = body.get("aweme_detail")
            if isinstance(detail, dict) and detail.get("aweme_id"):
                box["detail"] = detail

        page.on("response", on_response)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            for _ in range(max(1, wait_sec)):
                if box["detail"] is not None:
                    break
                page.wait_for_timeout(1000)
            box["cookies"] = {c["name"]: c["value"] for c in ctx.cookies() if c["name"]}
        finally:
            browser.close()

    return box["detail"], box["cookies"]


def _pick_play_url(detail: dict) -> Optional[str]:
    video = detail.get("video") or {}
    for key in ("play_addr", "download_addr", "bitrate_info"):
        addr = video.get(key) or {}
        url_list = addr.get("url_list") or []
        for u in url_list:
            if u:
                return u
        # bitrate_info 是 [{bit_rate:{url_list:[...]}}]
        if isinstance(addr, list):
            for entry in addr:
                for u in ((entry.get("bit_rate") or {}).get("url_list") or []):
                    if u:
                        return u
    return None


def _download(url: str, dest: Path, cookies: dict, timeout: int = 180) -> bool:
    headers = {"User-Agent": DESKTOP_UA, "Referer": "https://www.douyin.com/"}
    try:
        with requests.get(url, headers=headers, cookies=cookies, stream=True,
                          timeout=timeout, verify=False) as r:
            if r.status_code != 200:
                return False
            with dest.open("wb") as f:
                for chunk in r.iter_content(1 << 20):
                    if chunk:
                        f.write(chunk)
        return dest.stat().st_size > 1000
    except requests.RequestException:
        return False


def capture_douyin(url: str, crawl_dir: Path, timeout: int = 180) -> Tuple[int, Path]:
    """抖音浏览器降级采集。返回 (exit_code, 日志路径)，与 _run_ytdlp 契约一致。"""
    crawl_dir.mkdir(parents=True, exist_ok=True)
    log = crawl_dir.parent / "browser_capture.log"
    lines: list[str] = []

    def record(msg: str):
        lines.append(msg)
        log.write_text("\n".join(lines), encoding="utf-8")

    record(f"[browser-capture] 启动浏览器签名采集: {url[:100]}")

    detail, cookies = _intercept_detail(url, wait_sec=20)
    if not detail:
        record("[browser-capture] 失败: 未截获 aweme_detail")
        return 1, log

    record(f"[browser-capture] 截获成功: id={detail.get('aweme_id')} "
           f"desc={str(detail.get('desc', ''))[:50]}")

    # 内容 jsonl —— 原生 aweme_detail 形状，parse_meta 直接消费
    (crawl_dir / "detail_contents_douyin.jsonl").write_text(
        json.dumps(detail, ensure_ascii=False) + "\n", encoding="utf-8")

    # 评论（detail 里带的话）
    raw_comments = detail.get("comments") or []
    if isinstance(raw_comments, list) and raw_comments:
        clines = []
        for c in raw_comments[:20]:
            if not isinstance(c, dict) or not c.get("text"):
                continue
            clines.append(json.dumps({
                "text": c["text"],
                "user": {"nickname": (c.get("user") or {}).get("nickname") or "匿名"},
                "like_count": c.get("digg_count") or 0,
            }, ensure_ascii=False))
        if clines:
            (crawl_dir / "detail_comments_douyin.jsonl").write_text(
                "\n".join(clines) + "\n", encoding="utf-8")
            record(f"[browser-capture] 评论 {len(clines)} 条")

    # 视频
    play_url = _pick_play_url(detail)
    if not play_url:
        record("[browser-capture] 失败: 未找到 play_addr")
        return 1, log
    if not _download(play_url, crawl_dir / "video_douyin.mp4", cookies, timeout):
        record("[browser-capture] 失败: 视频下载失败")
        return 1, log
    record(f"[browser-capture] 视频 {(crawl_dir / 'video_douyin.mp4').stat().st_size} bytes")

    # 封面（best-effort）
    video = detail.get("video") or {}
    covers = (video.get("cover") or {}).get("url_list") or []
    if not covers:
        covers = (video.get("origin_cover") or {}).get("url_list") or []
    if covers:
        with contextlib.suppress(Exception):
            if _download(covers[0], crawl_dir / "cover.jpg", cookies, timeout=30):
                record("[browser-capture] 封面已下载")

    record("[browser-capture] 完成")
    return 0, log
