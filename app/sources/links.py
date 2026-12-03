# -*- coding: utf-8 -*-
"""从用户粘贴的任意文本中提取视频链接，识别平台，解析短链。"""
import re
from typing import Optional, Tuple
from urllib.parse import parse_qs, urljoin, urlsplit

import requests

URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")


def extract_url(text: str) -> Optional[str]:
    """从粘贴文本（含抖音分享口令等垃圾字符）中提取第一个 http(s) 链接。"""
    if not text:
        return None
    if text.strip().lower().startswith("http"):
        return text.strip().split()[0].rstrip('.,;:!?，。；：！？)）」】')
    m = URL_RE.search(text)
    if not m:
        return None
    return m.group(0).rstrip('.,;:!?，。；：！？)）」】')


PLATFORM_DOMAINS = {
    "douyin": ("douyin.com", "iesdouyin.com"),
    "bilibili": ("bilibili.com", "b23.tv"),
    "xhs": ("xiaohongshu.com", "xhslink.com", "rednote.com"),
    "youtube": ("youtube.com", "youtu.be", "youtube-nocookie.com"),
}
SHORT_LINK_DOMAINS = {"v.douyin.com", "b23.tv", "xhslink.com"}


def detect_platform(url: str) -> Optional[str]:
    try:
        parts = urlsplit(url)
        if (parts.scheme not in ("http", "https") or parts.username is not None
                or parts.port not in (None, 80 if parts.scheme == "http" else 443)):
            return None
        host = (parts.hostname or "").rstrip(".")
    except ValueError:
        return None
    for platform, domains in PLATFORM_DOMAINS.items():
        if any(host == domain or host.endswith("." + domain) for domain in domains):
            return platform
    return None


UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
)


def resolve_redirect(url: str, timeout: int = 15) -> str:
    """仅请求已支持平台的分享短链，逐跳校验跳转目的地。"""
    if urlsplit(url).hostname not in SHORT_LINK_DOMAINS:
        return url
    current = url
    platform = detect_platform(url)
    try:
        for _ in range(5):
            with requests.get(current, headers={"User-Agent": UA}, stream=True,
                              allow_redirects=False, timeout=timeout) as response:
                location = response.headers.get("Location")
                if not response.is_redirect or not location:
                    return current
            target = urljoin(current, location)
            if detect_platform(target) != platform:
                raise ValueError("分享短链跳转到了其他站点，请从原平台复制完整视频链接")
            if urlsplit(target).hostname not in SHORT_LINK_DOMAINS:
                return target
            current = target
    except requests.RequestException:
        return url
    return url


def normalize(url: str, platform: str) -> str:
    """统一 YouTube 单视频 URL，保留其他平台的分 P 和访问参数。"""
    if platform == "youtube":
        parts = urlsplit(url)
        path = parts.path.strip("/").split("/")
        if parts.hostname == "youtu.be":
            video_id = path[0]
        elif path == ["watch"]:
            video_id = parse_qs(parts.query).get("v", [""])[0]
        elif len(path) == 2 and path[0] in ("shorts", "live", "embed"):
            video_id = path[1]
        else:
            video_id = ""
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            raise ValueError("请提供 YouTube 单个视频、Shorts 或直播回放页面的链接")
        return f"https://www.youtube.com/watch?v={video_id}"
    return url


def parse_input(text: str) -> Tuple[str, str, str]:
    """入口: 任意粘贴文本 -> (platform, 原始链接, 最终链接)。"""
    url = extract_url(text)
    if not url:
        raise ValueError("没有从输入文本中找到链接（支持抖音/B站/小红书/YouTube 分享文本或 URL）")
    platform = detect_platform(url)
    if not platform:
        raise ValueError(f"无法识别平台: {url}\n支持: 抖音 / B站 / 小红书 / YouTube")
    return platform, url, normalize(resolve_redirect(url), platform)
