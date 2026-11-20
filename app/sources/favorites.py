# -*- coding: utf-8 -*-
"""读取当前登录账号的收藏夹 / 播放列表，供用户手动勾选。

实现策略按平台能力分层，避免为了统一接口去伪造不存在的能力：

- B站：官方 Web API（SESSDATA 鉴权），可拿到真实的多个收藏夹与全部条目，最稳定。
- 抖音 / 小红书：私有接口需要 a_bogus / x-s 签名，改走 Playwright 页面 DOM，
  与既有 DouyinLibrarySync 同一条已验证过的路径；平台本身不暴露多收藏夹时，
  用「收藏 / 赞过」两个 tab 表达，并在 warnings 中如实说明。
- YouTube：没有「收藏夹」概念，映射为播放列表 / 稍后观看(WL) / 喜欢的视频(LL)，
  同样走 Playwright 页面 DOM；采集链另由 yt-dlp 承接。

所有函数返回统一结构，路由层与前端不感知平台差异。
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from typing import Any, Callable, Coroutine

import requests

from ..config import PLATFORM_LABEL, cookie_pairs, platform_cookie

try:
    from playwright.async_api import async_playwright

    PLAYWRIGHT_AVAILABLE = True
except ImportError:  # pragma: no cover
    async_playwright = None  # type: ignore[assignment]
    PLAYWRIGHT_AVAILABLE = False


UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MAX_ITEMS = 60
BILI_PAGE_SIZE = 20
BILI_MAX_PAGES = 3  # 最多 60 条，避免对平台造成压力


class FavoritesError(RuntimeError):
    """可直接展示给用户的中文错误。"""


def _require_login(platform: str) -> None:
    if not platform_cookie(platform):
        raise FavoritesError(f"请先连接{PLATFORM_LABEL.get(platform, platform)}账号")


def _cookie_dict(platform: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for part in platform_cookie(platform).split(";"):
        if "=" not in part:
            continue
        name, value = part.strip().split("=", 1)
        if name and value:
            result[name] = value
    return result


def _item(
    platform: str,
    folder_id: str,
    item_id: str,
    title: str,
    url: str,
    **extra: Any,
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": str(item_id),
        "platform": platform,
        "folder_id": folder_id,
        "title": (title or "").strip()[:200] or "未命名视频",
        "url": url,
        "cover": "",
        "duration_sec": None,
        "author": "",
    }
    base.update(extra)
    return base


def _ok(folders: list[dict], warnings: list[str] | None = None) -> dict[str, Any]:
    return {"status": "success", "folders": folders, "warnings": warnings or []}


def _items_ok(items: list[dict], warnings: list[str] | None = None) -> dict[str, Any]:
    return {"status": "success", "items": items, "warnings": warnings or []}


# ---------------------------------------------------------------- B 站 API


def _bili_get(path: str, params: dict[str, Any]) -> dict[str, Any]:
    cookies = _cookie_dict("bilibili")
    if not cookies.get("SESSDATA"):
        raise FavoritesError("B站登录态已失效，请重新连接账号")
    try:
        response = requests.get(
            f"https://api.bilibili.com{path}",
            params=params,
            cookies=cookies,
            headers={"User-Agent": UA, "Referer": "https://www.bilibili.com/"},
            timeout=20,
        )
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise FavoritesError(f"B站接口读取失败：{type(exc).__name__}") from exc
    if payload.get("code") != 0:
        message = str(payload.get("message") or "登录态无效")
        raise FavoritesError(f"B站返回错误：{message}")
    return payload.get("data") or {}


def _bili_mid() -> str:
    # DedeUserID 只有登录后才是真实 mid，省掉一次 /x/space/myinfo 请求。
    mid = _cookie_dict("bilibili").get("DedeUserID", "")
    if not mid or mid == "0":
        raise FavoritesError("B站登录态不完整，请重新连接账号")
    return mid


def _bili_folders() -> dict[str, Any]:
    data = _bili_get(
        "/x/v3/fav/folder/created/list-all",
        {"up_mid": _bili_mid(), "type": 2, "web_location": 333.1387},
    )
    folders = []
    for entry in data.get("list") or []:
        folder_id = str(entry.get("id") or "")
        if not folder_id:
            continue
        folders.append({
            "id": folder_id,
            "title": str(entry.get("title") or "未命名收藏夹"),
            "count": entry.get("media_count"),
            "cover": "",
            "kind": "folder",
        })
    return _ok(folders)


def _duration_to_sec(value: Any) -> int | None:
    if isinstance(value, (int, float)) and value > 0:
        return int(value)
    text = str(value or "")
    match = re.match(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$", text)
    if not match:
        return None
    a, b, c = int(match.group(1)), int(match.group(2)), match.group(3)
    return a * 60 + b if c is None else a * 3600 + b * 60 + int(c)


def _bili_items(folder_id: str, limit: int) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    warnings: list[str] = []
    pages = max(1, min(BILI_MAX_PAGES, (limit + BILI_PAGE_SIZE - 1) // BILI_PAGE_SIZE))
    for page in range(1, pages + 1):
        data = _bili_get(
            "/x/v3/fav/resource/list",
            {
                "media_id": folder_id,
                "pn": page,
                "ps": BILI_PAGE_SIZE,
                "platform": "web",
                "web_location": 333.1387,
            },
        )
        medias = data.get("medias") or []
        for media in medias:
            bvid = str(media.get("bvid") or "")
            if not bvid:
                continue
            if str(media.get("title") or "").startswith("已失效"):
                continue
            items.append(_item(
                "bilibili", folder_id, bvid,
                str(media.get("title") or ""),
                f"https://www.bilibili.com/video/{bvid}",
                cover=str(media.get("cover") or ""),
                duration_sec=_duration_to_sec(media.get("duration")),
                author=str((media.get("upper") or {}).get("name") or ""),
            ))
            if len(items) >= limit:
                break
        if len(items) >= limit or not data.get("has_more"):
            break
    if not items:
        warnings.append("该收藏夹暂无可读取的视频，或视频已失效")
    return _items_ok(items[:limit], warnings)


# ---------------------------------------------------------------- 页面抓取


# 从所有 <a> 中抽出链接、文字与最近的封面图，前端不再二次解析 DOM。
# 作为函数表达式传给 page.evaluate，pattern 由调用方作为 arg 注入。
_PAGE_CARDS_JS = """
        (pattern) => {
            const re = new RegExp(pattern, 'i');
            const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
            const out = [];
            const seen = new Set();
            document.querySelectorAll('a[href]').forEach((a) => {
                const href = a.href;
                if (!href || !re.test(href)) return;
                const img = a.querySelector('img') || (a.parentElement && a.parentElement.querySelector('img'));
                const cover = img ? (img.getAttribute('src') || img.getAttribute('data-src') || '') : '';
                const text = clean(a.innerText || a.getAttribute('aria-label') || a.getAttribute('title') || '');
                const key = href.split('?')[0];
                if (seen.has(key)) return;
                seen.add(key);
                out.push({ href, text, cover });
            });
            return out;
        }
    """


async def _with_page(
    platform: str,
    url: str,
    runner: Callable[[Any, Any], Coroutine[Any, Any, Any]],
    *,
    scrolls: int = 6,
) -> Any:
    """统一的 headless 浏览器上下文：注入本机 Cookie → 打开页面 → 滚动 → 执行 runner。"""
    if not PLAYWRIGHT_AVAILABLE:
        raise FavoritesError("缺少 Playwright，请先在项目环境安装 playwright 并下载 Chromium")
    pairs = cookie_pairs(platform)
    if not pairs:
        raise FavoritesError(f"{PLATFORM_LABEL.get(platform, platform)}登录态不存在，请重新连接")
    context = None
    browser = None
    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            context = await browser.new_context(
                locale="zh-CN",
                user_agent=UA,
                viewport={"width": 1440, "height": 900},
            )
            await context.add_cookies(pairs)
            # B站/YouTube 图片与接口常校验 Referer；这里给页面一个真实来源。
            page = await context.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
            for _ in range(max(0, scrolls)):
                await page.mouse.wheel(0, 1600)
                await asyncio.sleep(0.45)
            return await runner(page, context)
    except FavoritesError:
        raise
    except Exception as exc:
        raise FavoritesError(
            f"{PLATFORM_LABEL.get(platform, platform)}页面读取失败：{type(exc).__name__}"
        ) from exc
    finally:
        if context:
            with contextlib.suppress(Exception):
                await context.close()
        if browser:
            with contextlib.suppress(Exception):
                await browser.close()


def _douyin_folders() -> dict[str, Any]:
    return _ok(
        [
            {"id": "collection", "title": "我的收藏", "count": None, "cover": "", "kind": "tab"},
            {"id": "liked", "title": "喜欢的视频", "count": None, "cover": "", "kind": "tab"},
        ],
        ["抖音网页端按 Tab 展示收藏与喜欢，不提供独立的多收藏夹结构"],
    )


def _xhs_folders() -> dict[str, Any]:
    return _ok(
        [
            {"id": "collect", "title": "收藏", "count": None, "cover": "", "kind": "tab"},
            {"id": "like", "title": "赞过", "count": None, "cover": "", "kind": "tab"},
        ],
        ["小红书网页端以「收藏 / 赞过」两个 Tab 组织，不提供独立的多收藏夹结构"],
    )


async def _douyin_items(folder_id: str, limit: int) -> dict[str, Any]:
    routes = {
        "collection": "https://www.douyin.com/user/self?showTab=collection",
        "liked": "https://www.douyin.com/user/self?showTab=like",
    }
    if folder_id not in routes:
        raise FavoritesError("未知的抖音收藏分组")

    async def runner(page, _context):
        cards = await page.evaluate(_PAGE_CARDS_JS, r"/video/|modal_id=")
        items = []
        for card in cards:
            href = str(card.get("href") or "")
            match = re.search(r"/video/(\d+)|modal_id=(\d+)", href)
            if not match:
                continue
            item_id = match.group(1) or match.group(2)
            items.append(_item(
                "douyin", folder_id, item_id,
                str(card.get("text") or ""), href,
                cover=str(card.get("cover") or ""),
                duration_sec=_duration_to_sec(card.get("text")),
            ))
            if len(items) >= limit:
                break
        return items

    items = await _with_page("douyin", routes[folder_id], runner, scrolls=8)
    warnings = [] if items else ["页面未提取到视频链接，抖音可能更新了页面结构或触发了登录校验"]
    return _items_ok(items, warnings)


async def _xhs_items(folder_id: str, limit: int) -> dict[str, Any]:
    routes = {
        "collect": "https://www.xiaohongshu.com/user/profile/self?tab=collect",
        "like": "https://www.xiaohongshu.com/user/profile/self?tab=like",
    }
    if folder_id not in routes:
        raise FavoritesError("未知的小红书收藏分组")

    async def runner(page, _context):
        cards = await page.evaluate(_PAGE_CARDS_JS, r"/explore/|/search_result/|/discovery/item/")
        items = []
        for card in cards:
            href = str(card.get("href") or "")
            match = re.search(r"/(?:explore|search_result|discovery/item)/([0-9a-fA-F]{16,32})", href)
            if not match:
                continue
            item_id = match.group(1)
            url = f"https://www.xiaohongshu.com/explore/{item_id}"
            items.append(_item(
                "xhs", folder_id, item_id,
                str(card.get("text") or ""), url,
                cover=str(card.get("cover") or ""),
            ))
            if len(items) >= limit:
                break
        return items

    items = await _with_page("xhs", routes[folder_id], runner, scrolls=8)
    warnings = [] if items else ["页面未提取到笔记链接，小红书可能更新了页面结构或触发了登录校验"]
    return _items_ok(items, warnings)


async def _youtube_folders() -> dict[str, Any]:
    builtin = [
        {"id": "WL", "title": "稍后观看", "count": None, "cover": "", "kind": "builtin"},
        {"id": "LL", "title": "喜欢的视频", "count": None, "cover": "", "kind": "builtin"},
    ]
    warnings = ["YouTube 以播放列表代替收藏夹；WL / LL 为账号私有列表，需要有效登录态"]

    async def runner(page, _context):
        return await page.evaluate("""
            () => {
                const out = [];
                const seen = new Set();
                document.querySelectorAll('a[href*="/playlist?list="]').forEach((a) => {
                    const m = a.href.match(/[?&]list=([^&]+)/);
                    if (!m) return;
                    const id = decodeURIComponent(m[1]);
                    if (!id.startsWith('PL') || seen.has(id)) return;
                    seen.add(id);
                    const img = a.querySelector('img');
                    out.push({
                        id,
                        title: (a.innerText || a.getAttribute('title') || '').trim() || '未命名播放列表',
                        cover: img ? (img.src || img.getAttribute('data-src') || '') : ''
                    });
                });
                return out;
            }
        """)

    try:
        extra = await _with_page(
            "youtube", "https://www.youtube.com/feed/playlists", runner, scrolls=4
        )
        for entry in extra:
            builtin.append({
                "id": str(entry.get("id") or ""),
                "title": str(entry.get("title") or "未命名播放列表"),
                "count": None,
                "cover": str(entry.get("cover") or ""),
                "kind": "playlist",
            })
    except FavoritesError as exc:
        warnings.append(f"自定义播放列表读取失败，仅显示内置列表：{exc}")
    return _ok(builtin, warnings)


async def _youtube_items(folder_id: str, limit: int) -> dict[str, Any]:
    if not folder_id or not re.fullmatch(r"[A-Za-z0-9_-]{2,64}", folder_id):
        raise FavoritesError("无效的 YouTube 播放列表 ID")
    url = f"https://www.youtube.com/playlist?list={folder_id}"

    async def runner(page, _context):
        return await page.evaluate("""
            () => {
                const out = [];
                const seen = new Set();
                document.querySelectorAll('a#thumbnail[href*="watch?"], a[href*="/watch?v="]').forEach((a) => {
                    const m = a.href.match(/[?&]v=([A-Za-z0-9_-]{11})/);
                    if (!m || seen.has(m[1])) return;
                    seen.add(m[1]);
                    const row = a.closest('ytd-playlist-video-renderer') || a.parentElement;
                    const title = row ? row.querySelector('#video-title, .yt-core-attributed-string') : null;
                    const img = a.querySelector('img') || (row && row.querySelector('img'));
                    out.push({
                        id: m[1],
                        title: title ? (title.innerText || title.textContent || '').trim() : '',
                        cover: img ? (img.src || '') : ''
                    });
                });
                return out;
            }
        """)

    raw = await _with_page("youtube", url, runner, scrolls=10)
    items = [
        _item(
            "youtube", folder_id, str(entry.get("id") or ""),
            str(entry.get("title") or ""),
            f"https://www.youtube.com/watch?v={entry.get('id')}",
            cover=str(entry.get("cover") or ""),
        )
        for entry in raw[:limit]
        if entry.get("id")
    ]
    warnings = [] if items else [
        "播放列表为空，或 Google 账号登录态已过期；YouTube Cookie 通常约 14 天需要重新连接"
    ]
    return _items_ok(items, warnings)


# ---------------------------------------------------------------- 对外入口


async def list_folders(platform: str) -> dict[str, Any]:
    _require_login(platform)
    if platform == "bilibili":
        return await asyncio.to_thread(_bili_folders)
    if platform == "douyin":
        return _douyin_folders()
    if platform == "xhs":
        return _xhs_folders()
    if platform == "youtube":
        return await _youtube_folders()
    raise FavoritesError(f"不支持的平台: {platform}")


async def list_items(platform: str, folder_id: str, limit: int = MAX_ITEMS) -> dict[str, Any]:
    _require_login(platform)
    limit = max(1, min(MAX_ITEMS, int(limit or MAX_ITEMS)))
    if platform == "bilibili":
        return await asyncio.to_thread(_bili_items, folder_id, limit)
    if platform == "douyin":
        return await _douyin_items(folder_id, limit)
    if platform == "xhs":
        return await _xhs_items(folder_id, limit)
    if platform == "youtube":
        return await _youtube_items(folder_id, limit)
    raise FavoritesError(f"不支持的平台: {platform}")
