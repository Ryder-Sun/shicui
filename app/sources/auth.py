# -*- coding: utf-8 -*-
"""Local Douyin QR login coordinator.

The browser is intentionally kept behind this module.  API callers only see
an opaque session id and login state; cookie values never cross the boundary.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from playwright.async_api import BrowserContext, Page, async_playwright

from ..config import AUTH_RUNTIME_DIR, DOUYIN_BROWSER_DIR, DOUYIN_COOKIE_PATH, ensure_private_cookie_path


def _now() -> datetime:
    return datetime.now(timezone.utc)


class DouyinAuthManager:
    def __init__(self):
        self.session_id: Optional[str] = None
        self.state = "idle"
        self.message = "尚未登录"
        self.started_at: Optional[datetime] = None
        self.expires_at: Optional[datetime] = None
        self.qr_path: Optional[Path] = None
        self._task: Optional[asyncio.Task] = None

    def public_status(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "state": self.state,
            "message": self.message,
            "qr_available": bool(self.qr_path and self.qr_path.exists()),
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "logged_in": self.state == "success" or self.cookie_exists(),
        }

    @staticmethod
    def cookie_exists() -> bool:
        try:
            return bool(DOUYIN_COOKIE_PATH.read_text(encoding="utf-8").strip())
        except FileNotFoundError:
            return False

    async def start(self) -> dict[str, Any]:
        if self._task and not self._task.done():
            return self.public_status()
        self.session_id = uuid.uuid4().hex
        self.state = "starting"
        self.message = "正在启动抖音登录窗口"
        self.started_at = _now()
        self.expires_at = _now() + timedelta(minutes=5)
        AUTH_RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        self.qr_path = AUTH_RUNTIME_DIR / f"douyin_qr_{self.session_id}.png"
        self._task = asyncio.create_task(self._run(self.session_id, self.qr_path))
        return self.public_status()

    async def _run(self, session_id: str, qr_path: Path) -> None:
        context: Optional[BrowserContext] = None
        try:
            self.state = "waiting_qr"
            self.message = "请使用抖音 App 扫描二维码"
            DOUYIN_BROWSER_DIR.mkdir(parents=True, exist_ok=True)
            async with async_playwright() as playwright:
                context = await playwright.chromium.launch_persistent_context(
                    str(DOUYIN_BROWSER_DIR),
                    headless=False,
                    viewport={"width": 1280, "height": 900},
                    locale="zh-CN",
                )
                page = context.pages[0] if context.pages else await context.new_page()
                await page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=60000)
                if await self._is_logged_in(context, page):
                    self._save_cookies(await context.cookies())
                    self.state = "success"
                    self.message = "抖音已登录"
                    return

                await self._open_login_dialog(page)
                deadline = _now() + timedelta(minutes=5)
                while _now() < deadline:
                    if await self._is_logged_in(context, page):
                        self._save_cookies(await context.cookies())
                        self.state = "success"
                        self.message = "抖音登录成功"
                        return
                    await self._capture_qr(page, qr_path)
                    await asyncio.sleep(1)
                self.state = "expired"
                self.message = "二维码已过期，请重新发起登录"
        except asyncio.CancelledError:
            self.state = "cancelled"
            self.message = "登录已取消"
            raise
        except Exception as exc:
            self.state = "error"
            self.message = f"登录窗口启动失败：{type(exc).__name__}"
        finally:
            if context:
                with contextlib.suppress(Exception):
                    await context.close()

    async def _open_login_dialog(self, page: Page) -> None:
        selectors = [
            "text=登录",
            "p:text('登录')",
            "button:text('登录')",
        ]
        for selector in selectors:
            try:
                locator = page.locator(selector).first
                if await locator.is_visible(timeout=1000):
                    await locator.click(timeout=3000)
                    break
            except Exception:
                continue

    async def _capture_qr(self, page: Page, qr_path: Path) -> None:
        selectors = [
            "#animate_qrcode_container img",
            "img[src^='data:image']",
            "img[alt*='二维码']",
        ]
        for selector in selectors:
            try:
                locator = page.locator(selector).first
                if await locator.is_visible(timeout=300):
                    await locator.screenshot(path=str(qr_path))
                    return
            except Exception:
                continue

    async def _is_logged_in(self, context: BrowserContext, page: Page) -> bool:
        try:
            cookies = await context.cookies()
            names = {cookie.get("name") for cookie in cookies}
            if "sessionid" in names or "sid_tt" in names:
                return True
            storage = await page.evaluate("() => window.localStorage")
            return storage.get("HasUserLogin") == "1"
        except Exception:
            return False

    @staticmethod
    def _save_cookies(cookies: list[dict]) -> None:
        values = []
        for cookie in cookies:
            domain = str(cookie.get("domain") or "")
            if "douyin.com" not in domain:
                continue
            name, value = cookie.get("name"), cookie.get("value")
            if name and value is not None:
                values.append(f"{name}={value}")
        if not values:
            raise RuntimeError("登录成功但未拿到抖音 Cookie")
        ensure_private_cookie_path()
        DOUYIN_COOKIE_PATH.write_text("; ".join(values), encoding="utf-8")
        DOUYIN_COOKIE_PATH.chmod(0o600)

    async def logout(self) -> dict[str, Any]:
        if self._task and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        self._task = None
        self.state = "idle"
        self.message = "已退出登录"
        self.session_id = None
        self.qr_path = None
        with contextlib.suppress(FileNotFoundError):
            DOUYIN_COOKIE_PATH.unlink()
        return self.public_status()

    async def qr_bytes(self) -> Optional[bytes]:
        if not self.qr_path or not self.qr_path.exists():
            return None
        return self.qr_path.read_bytes()
