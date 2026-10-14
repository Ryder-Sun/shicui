# -*- coding: utf-8 -*-
"""Best-effort local sync of the authenticated Douyin library.

Douyin changes the private library UI more often than its public detail page.
This adapter deliberately reports coverage and selector failures instead of
claiming that a complete likes/favorites export was obtained.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from playwright.async_api import async_playwright

from .config import DOUYIN_COOKIE_PATH
from .db import Database


CATEGORY_NAMES = {"education": "教育", "cognition": "认知", "business": "商业", "self_media": "自媒体", "other": "其他"}
CATEGORY_KEYWORDS = {
    "self_media": ("自媒体", "内容创作", "短视频运营", "短视频经验", "短视频创作", "视频创作", "视频号", "涨粉", "账号运营", "直播带货", "个人IP", "个人ip", "创作者", "选题", "爆款", "小红书运营", "抖音运营"),
    "education": ("教育", "学习", "课程", "老师", "学生", "读书", "知识", "教学", "方法论"),
    "cognition": ("认知", "思维", "心理", "成长", "人生", "逻辑", "意识", "决策", "底层"),
    "business": ("商业", "创业", "公司", "管理", "营销", "销售", "投资", "赚钱", "职场", "产品"),
}


def classify_title(title: str) -> tuple[str, float, str]:
    text = (title or "").strip()
    if any(word in text for word in CATEGORY_KEYWORDS["self_media"]):
        return "self_media", 0.85, "标题命中自媒体关键词"
    scores = {key: sum(text.count(word) for word in words) for key, words in CATEGORY_KEYWORDS.items()}
    category = max(scores, key=scores.get) if scores else "other"
    score = scores.get(category, 0)
    if score <= 0:
        return "other", 0.2, "标题没有命中分类关键词"
    confidence = min(0.95, 0.55 + score * 0.1)
    return category, confidence, f"标题命中 {CATEGORY_NAMES[category]} 关键词"


def _duration(text: str) -> int | None:
    matches = re.findall(r"(?<!\d)(\d{1,3}):(\d{2})(?!\d)", text or "")
    if not matches:
        return None
    values = [int(minutes) * 60 + int(seconds) for minutes, seconds in matches]
    return max(values)


def _item_id(url: str) -> str:
    match = re.search(r"(?:/video/|modal_id=)(\d+)", url)
    return match.group(1) if match else url.rstrip("/").split("/")[-1]


def _cookie_pairs() -> list[dict[str, str]]:
    try:
        raw = DOUYIN_COOKIE_PATH.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return []
    result = []
    for pair in raw.split(";"):
        if "=" not in pair:
            continue
        name, value = pair.strip().split("=", 1)
        if name and value:
            result.append({"name": name, "value": value, "domain": ".douyin.com", "path": "/"})
    return result


class DouyinLibrarySync:
    def __init__(self, db: Database):
        self.db = db

    async def sync(self, *, days: int = 90, limit: int = 200) -> dict[str, Any]:
        days = max(1, min(days, 3650))
        limit = max(1, min(limit, 200))
        if not _cookie_pairs():
            return {
                "status": "unauthorized",
                "message": "请先完成抖音扫码登录",
                "scanned": 0,
                "stored": 0,
                "selected": 0,
                "warnings": ["本地没有抖音登录态"],
            }

        raw_items: list[dict[str, Any]] = []
        warnings: list[str] = []
        routes = {
            "liked": "https://www.douyin.com/user/self?showTab=like",
            "favorited": "https://www.douyin.com/user/self?showTab=collection",
        }
        try:
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(headless=True)
                context = await browser.new_context(locale="zh-CN")
                await context.add_cookies(_cookie_pairs())
                page = await context.new_page()
                for source_flag, url in routes.items():
                    try:
                        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
                        await self._scroll(page, limit)
                        cards = await page.eval_on_selector_all("a[href]", """
                            (anchors) => anchors.map((anchor) => ({
                                href: anchor.href,
                                text: (anchor.innerText || anchor.getAttribute('aria-label') || '').trim()
                            }))
                        """)
                        for card in cards:
                            href = str(card.get("href") or "")
                            if "/video/" not in href and "modal_id=" not in href:
                                continue
                            item_id = _item_id(href)
                            if not item_id:
                                continue
                            existing = next((item for item in raw_items if item["platform_item_id"] == item_id), None)
                            if existing:
                                if source_flag not in existing["source_flags"]:
                                    existing["source_flags"].append(source_flag)
                                continue
                            title = str(card.get("text") or "").replace("\n", " ").strip()
                            raw_items.append({
                                "platform": "douyin",
                                "platform_item_id": item_id,
                                "source_flags": [source_flag],
                                "url": href,
                                "title": title[:500],
                                "duration_sec": _duration(title),
                                "raw_json": card,
                            })
                        # Card markup often omits duration.  Resolve it only for
                        # titles that look like knowledge content; this keeps a
                        # 200-item sync bounded while allowing the 3-minute rule
                        # to work when the detail page exposes video metadata.
                        for item in raw_items[:limit]:
                            if item.get("duration_sec") is not None:
                                continue
                            category, _, _ = classify_title(item.get("title", ""))
                            if category != "other":
                                item["duration_sec"] = await self._resolve_duration(page, item["url"])
                    except Exception as exc:
                        warnings.append(f"{source_flag} 同步失败：{type(exc).__name__}")
                await context.close()
                await browser.close()
        except Exception as exc:
            return {
                "status": "error",
                "message": "无法启动抖音同步浏览器",
                "scanned": 0,
                "stored": 0,
                "selected": 0,
                "warnings": [type(exc).__name__],
            }

        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        selected = []
        date_filter_applied = False
        stored_items = raw_items[:limit]
        for item in stored_items:
            category, confidence, reason = classify_title(item.get("title", ""))
            item["category"] = category
            item["category_confidence"] = confidence
            item["category_reason"] = reason
            # The web cards do not always expose publication dates.  When a
            # date is available, enforce the requested window; otherwise keep
            # the item and report that the date filter was incomplete.
            published = item.get("published_at")
            if published:
                date_filter_applied = True
                with contextlib.suppress(ValueError, TypeError):
                    if datetime.fromisoformat(published).replace(tzinfo=timezone.utc) < cutoff:
                        continue
            duration = item.get("duration_sec")
            if duration is None:
                item["analysis_status"] = "missing_duration"
            elif duration >= 180 and category != "other":
                item["selected"] = True
                item["analysis_status"] = "queued_candidate"
                selected.append(item)
            else:
                item["analysis_status"] = "filtered"
            self.db.upsert_library_item(item)

        if stored_items and not date_filter_applied:
            warnings.append("页面未提供发布时间，90 天范围未能逐条核验")
        if not stored_items:
            warnings.append("页面没有提取到视频链接，可能需要更新抖音页面适配器")
        return {
            "status": "partial" if warnings else "success",
            "message": "同步完成" if raw_items else "未获取到可用素材",
            "scanned": len(raw_items),
            "stored": len(stored_items),
            "selected": len(selected),
            "date_filter_applied": date_filter_applied,
            "days": days,
            "limit": limit,
            "warnings": warnings,
            "selected_items": selected,
        }

    @staticmethod
    async def _scroll(page, limit: int) -> None:
        for _ in range(max(1, min(30, (limit // 20) + 2))):
            await page.mouse.wheel(0, 1800)
            await asyncio.sleep(0.5)

    @staticmethod
    async def _resolve_duration(page, url: str) -> int | None:
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=15000)
            value = await page.evaluate("""
                () => {
                    const video = document.querySelector('video');
                    if (video && Number.isFinite(video.duration) && video.duration > 0) return video.duration;
                    const node = document.querySelector('[data-duration], [aria-label*="时长"], [class*="duration"]');
                    return node ? (node.getAttribute('data-duration') || node.textContent || '') : '';
                }
            """)
            if isinstance(value, (int, float)) and value > 0:
                return int(value)
            return _duration(str(value))
        except Exception:
            return None


def group_key(category: str) -> str:
    return category if category in CATEGORY_NAMES else "other"


def refresh_groups(db: Database) -> list[dict[str, Any]]:
    """Rebuild lightweight group summaries from completed reports.

    Full cross-video LLM synthesis can be added later without changing the
    storage/API contract.  The foundation already exposes stable source IDs.
    """
    for key in CATEGORY_NAMES:
        items = [item for item in db.list_library_items(category=key, limit=500)
                 if item.get("report_id") and item.get("analysis_status") == "completed"]
        report_ids = [str(item["report_id"]) for item in items]
        titles = [item.get("title") for item in items if item.get("title")]
        summary = {"report_count": len(report_ids), "titles": titles[:50], "note": "等待跨视频总结"}
        db.update_group(key, summary=summary, report_ids=report_ids, status="ready" if report_ids else "empty")
    return db.list_groups()
