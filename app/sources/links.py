# -*- coding: utf-8 -*-
"""从用户粘贴的任意文本中提取视频链接，识别平台，解析短链。"""
import re
from typing import Optional, Tuple

import requests

URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")


def extract_url(text: str) -> Optional[str]:
    """从粘贴文本（含抖音分享口令等垃圾字符）中提取第一个 http(s) 链接。"""
    if not text:
        return None
    if text.strip().startswith("http"):
        return text.strip().split()[0].rstrip('.,;:!?，。；：！？)）」】')
    m = URL_RE.search(text)
    if not m:
        return None
    return m.group(0).rstrip('.,;:!?，。；：！？)）」】')


def detect_platform(url: str) -> Optional[str]:
    u = url.lower()
    if any(k in u for k in ("douyin.com", "iesdouyin.com")):
        return "douyin"
    if any(k in u for k in ("bilibili.com", "b23.tv", "bili")):
        return "bilibili"
    if any(k in u for k in ("xiaohongshu.com", "xhslink.com", "rednote")):
        return "xhs"
    if any(k in u for k in ("youtube.com", "youtu.be", "youtube-nocookie.com")):
        return "youtube"
    return None


UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
)


def resolve_redirect(url: str, timeout: int = 15) -> str:
    """跟随短链 302，拿到最终 URL。失败返回原链接。"""
    if not any(s in url for s in ("v.douyin.com", "b23.tv", "xhslink.com")):
        return url
    try:
        r = requests.get(
            url,
            headers={"User-Agent": UA},
            allow_redirects=True,
            timeout=timeout,
        )
        if r.url and r.url != url:
            return r.url
    except requests.RequestException:
        pass
    return url


def normalize(url: str, platform: str) -> str:
    """平台相关清洗，返回交给采集器的字符串。"""
    # 抖音移动端分享页: https://www.iesdouyin.com/share/video/{id}/...
    # yt-dlp 可直接吃下分享页链接, 不额外处理
    url = url.strip()
    if platform == "youtube":
        # yt-dlp 能吃短链，但统一成 watch?v= 便于收藏夹去重与任务回显。
        match = re.search(r"youtu\.be/([A-Za-z0-9_-]{11})", url)
        if match:
            return f"https://www.youtube.com/watch?v={match.group(1)}"
        match = re.search(r"[?&]v=([A-Za-z0-9_-]{11})", url)
        if match:
            return f"https://www.youtube.com/watch?v={match.group(1)}"
    return url


def parse_input(text: str) -> Tuple[str, str, str]:
    """入口: 任意粘贴文本 -> (platform, 原始链接, 最终链接)。"""
    url = extract_url(text)
    if not url:
        raise ValueError("没有从输入文本中找到链接（支持抖音/B站/小红书/YouTube 分享文本或 URL）")
    platform = detect_platform(url)
    if not platform:
        raise ValueError(f"无法识别平台: {url}\n支持: 抖音 / B站 / 小红书 / YouTube")
    final = normalize(resolve_redirect(url), platform)
    if detect_platform(final) and detect_platform(final) != platform:
        platform = detect_platform(final)
    return platform, url, final
    final = resolve_redirect(url)
    if detect_platform(final) and detect_platform(final) != platform:
        platform = detect_platform(final)
    return platform, url, final
