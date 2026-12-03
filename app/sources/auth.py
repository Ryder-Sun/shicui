# -*- coding: utf-8 -*-
"""多平台本机登录协调器：抖音 / B站 / 小红书 / YouTube。

浏览器只存在于本模块内。API 调用方只看到不透明的 session id 与登录状态，
Cookie 明文永远不跨边界。登录成功后自动从浏览器上下文导出 Cookie 到
secrets/<platform>_cookie.txt（600 权限），供采集链注入。

与旧版的关系：DouyinAuthManager 仍然可用，保持原有路由 /api/v1/auth/douyin/*
的行为（含二维码截图），但它现在只是 PlatformAuthManager("douyin") 的薄封装。
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from ..config import (
    AUTH_PLATFORMS,
    AUTH_RUNTIME_DIR,
    BROWSER_PROFILE_DIRS,
    COOKIE_PATHS,
    PLATFORM_LABEL,
    YTDLP_COOKIE_PATHS,
    platform_cookie_exists,
    write_private_cookie,
)

try:  # 采集链是可选依赖：缺失时服务仍应能启动并给出明确提示
    from playwright.async_api import BrowserContext, Page, async_playwright

    PLAYWRIGHT_AVAILABLE = True
except ImportError:  # pragma: no cover - 取决于运行环境
    BrowserContext = Any  # type: ignore[assignment,misc]
    Page = Any  # type: ignore[assignment,misc]
    async_playwright = None  # type: ignore[assignment]
    PLAYWRIGHT_AVAILABLE = False


LOGIN_TIMEOUT_MINUTES = 5


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- 登录判定
# check(cookies_by_name, local_storage) -> bool


def _check_douyin(cookies: dict[str, str], storage: dict[str, Any]) -> bool:
    if cookies.get("sessionid") or cookies.get("sid_tt"):
        return True
    return storage.get("HasUserLogin") == "1"


def _check_bilibili(cookies: dict[str, str], _storage: dict[str, Any]) -> bool:
    sessdata = cookies.get("SESSDATA", "")
    uid = cookies.get("DedeUserID", "")
    return bool(sessdata) and uid not in ("", "0")


def _check_xhs(cookies: dict[str, str], _storage: dict[str, Any]) -> bool:
    # a1 / webId 是游客态也有的设备指纹，不能作为登录依据。
    return bool(cookies.get("web_session"))


def _check_youtube(cookies: dict[str, str], _storage: dict[str, Any]) -> bool:
    # SAPISID 在部分 Google 服务的游客会话里也会出现，LOGIN_INFO 更可靠。
    return bool(cookies.get("LOGIN_INFO"))


PLATFORM_SPECS: dict[str, dict[str, Any]] = {
    "douyin": {
        "label": "抖音",
        "home_url": "https://www.douyin.com/",
        "cookie_domains": ("douyin.com",),
        "login_check": _check_douyin,
        "login_hint": "请使用抖音 App 扫描二维码",
        "qr_code": True,
        "qr_click_selectors": ("text=登录", "p:text('登录')", "button:text('登录')"),
        "qr_selectors": (
            "#animate_qrcode_container img",
            "img[src^='data:image']",
            "img[alt*='二维码']",
        ),
    },
    "bilibili": {
        "label": "B站",
        "home_url": "https://www.bilibili.com/",
        "cookie_domains": ("bilibili.com",),
        "login_check": _check_bilibili,
        "login_hint": "请在打开的 B 站页面点登录，用哔哩哔哩 App 扫页面上的二维码并在手机确认",
        "qr_code": False,
    },
    "xhs": {
        "label": "小红书",
        "home_url": "https://www.xiaohongshu.com/",
        "cookie_domains": ("xiaohongshu.com",),
        "login_check": _check_xhs,
        "login_hint": "请在打开的小红书页面点登录，出现二维码时用小红书 App 扫码并确认，也可使用页面提供的其他登录方式",
        "qr_code": False,
    },
    "youtube": {
        "label": "YouTube",
        "home_url": "https://www.youtube.com/",
        "cookie_domains": ("youtube.com",),
        "login_check": _check_youtube,
        "login_hint": "请在打开的 YouTube 页面点右上角登录，按 Google 页面提示完成验证，最后回到 YouTube",
        "qr_code": False,
    },
}


class PlatformAuthManager:
    """单平台登录会话。一次只允许一个进行中的登录任务。"""

    def __init__(self, platform: str):
        if platform not in PLATFORM_SPECS:
            raise ValueError(f"不支持的平台: {platform}")
        self.platform = platform
        self.spec = PLATFORM_SPECS[platform]
        self.session_id: Optional[str] = None
        self.state = "idle"
        self.message = "尚未登录"
        self.started_at: Optional[datetime] = None
        self.expires_at: Optional[datetime] = None
        self.qr_path: Optional[Path] = None
        self._task: Optional[asyncio.Task] = None

    # ------------------------------------------------------------ 对外状态
    def public_status(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "label": PLATFORM_LABEL.get(self.platform, self.spec["label"]),
            "session_id": self.session_id,
            "state": self.state,
            "message": self.message,
            "qr_available": bool(self.qr_path and self.qr_path.exists()),
            "qr_supported": bool(self.spec["qr_code"]),
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "logged_in": self.state == "success" or platform_cookie_exists(self.platform),
            "playwright_available": PLAYWRIGHT_AVAILABLE,
        }

    @staticmethod
    def cookie_exists() -> bool:
        """兼容旧调用点；具体平台请用 platform_cookie_exists()。"""
        return platform_cookie_exists("douyin")

    # ------------------------------------------------------------ 登录流程
    async def start(self) -> dict[str, Any]:
        if self._task and not self._task.done():
            return self.public_status()
        if not PLAYWRIGHT_AVAILABLE:
            self.state = "error"
            self.message = "缺少 Playwright，请先在项目环境安装 playwright 并下载 Chromium"
            return self.public_status()
        self.session_id = uuid.uuid4().hex
        self.state = "starting"
        self.message = f"正在启动{self.spec['label']}登录窗口"
        self.started_at = _now()
        self.expires_at = _now() + timedelta(minutes=LOGIN_TIMEOUT_MINUTES)
        AUTH_RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        self.qr_path = AUTH_RUNTIME_DIR / f"{self.platform}_qr_{self.session_id}.png"
        self._task = asyncio.create_task(self._run(self.session_id, self.qr_path))
        return self.public_status()

    async def _run(self, session_id: str, qr_path: Path) -> None:
        context: Optional[BrowserContext] = None
        try:
            self.state = "waiting_qr"
            self.message = self.spec["login_hint"]
            profile_dir = BROWSER_PROFILE_DIRS[self.platform]
            profile_dir.mkdir(parents=True, exist_ok=True)
            async with async_playwright() as playwright:
                context = await playwright.chromium.launch_persistent_context(
                    str(profile_dir),
                    headless=False,
                    viewport={"width": 1280, "height": 900},
                    locale="zh-CN",
                )
                page = context.pages[0] if context.pages else await context.new_page()
                await page.goto(
                    self.spec["home_url"], wait_until="domcontentloaded", timeout=60000
                )
                if self.spec["qr_code"]:
                    await self._open_login_dialog(page)

                deadline = _now() + timedelta(minutes=LOGIN_TIMEOUT_MINUTES)
                while _now() < deadline:
                    cookies = await context.cookies()
                    if await self._is_logged_in(page, cookies):
                        self._save_cookies(cookies)
                        self.state = "success"
                        self.message = f"{self.spec['label']}登录成功，Cookie 已保存到本机"
                        return
                    if self.spec["qr_code"]:
                        await self._capture_qr(page, qr_path)
                    await asyncio.sleep(1)
                self.state = "expired"
                self.message = "登录超时，请重新发起连接"
        except asyncio.CancelledError:
            self.state = "cancelled"
            self.message = "登录已取消"
            raise
        except Exception as exc:
            self.state = "error"
            if "Executable doesn't exist" in str(exc):
                self.message = "缺少 Chromium，请在视萃项目中运行 .venv/bin/python -m playwright install chromium 后重新连接"
            else:
                self.message = f"登录窗口启动失败：{type(exc).__name__}。请检查本机网络和浏览器窗口"
        finally:
            if context:
                with contextlib.suppress(Exception):
                    await context.close()
            # 会话结束后二维码截图不再有意义，避免前端拿到过期图片。
            with contextlib.suppress(OSError):
                qr_path.unlink(missing_ok=True)

    async def _is_logged_in(self, page: Page, cookies: list[dict]) -> bool:
        by_name = {
            str(c.get("name")): str(c.get("value") or "")
            for c in cookies
            if c.get("name")
        }
        try:
            storage = await page.evaluate("() => window.localStorage")
        except Exception:
            storage = {}
        return bool(self.spec["login_check"](by_name, storage or {}))

    async def _open_login_dialog(self, page: Page) -> None:
        for selector in self.spec.get("qr_click_selectors", ()):
            try:
                locator = page.locator(selector).first
                if await locator.is_visible(timeout=1000):
                    await locator.click(timeout=3000)
                    break
            except Exception:
                continue

    async def _capture_qr(self, page: Page, qr_path: Path) -> None:
        for selector in self.spec.get("qr_selectors", ()):
            try:
                locator = page.locator(selector).first
                if await locator.is_visible(timeout=300):
                    await locator.screenshot(path=str(qr_path))
                    return
            except Exception:
                continue

    # ------------------------------------------------------------ Cookie 导出
    def _save_cookies(self, cookies: list[dict]) -> None:
        domains: tuple[str, ...] = self.spec["cookie_domains"]
        matching = []
        for cookie in cookies:
            domain = str(cookie.get("domain") or "").lower().lstrip(".")
            if any(domain == part or domain.endswith("." + part) for part in domains):
                matching.append(cookie)
        values = [
            f"{cookie['name']}={cookie['value']}" for cookie in matching
            if cookie.get("name") and cookie.get("value") is not None
        ]
        if not values:
            raise RuntimeError(f"登录成功但未拿到{self.spec['label']} Cookie")

        path = COOKIE_PATHS[self.platform]
        write_private_cookie(path, "; ".join(values))
        # 四个平台统一导出 Netscape cookies.txt，采集链（yt-dlp）按平台读取。
        write_private_cookie(YTDLP_COOKIE_PATHS[self.platform], _netscape_cookie_file(matching))

    # ------------------------------------------------------------ 退出 / 二维码
    async def logout(self) -> dict[str, Any]:
        if self._task and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        self._task = None
        self.state = "idle"
        self.message = "已移除本机登录信息"
        self.session_id = None
        self.qr_path = None
        for path in (COOKIE_PATHS[self.platform], YTDLP_COOKIE_PATHS[self.platform]):
            with contextlib.suppress(FileNotFoundError):
                path.unlink()
        return self.public_status()

    async def qr_bytes(self) -> Optional[bytes]:
        if not self.qr_path or not self.qr_path.exists():
            return None
        return self.qr_path.read_bytes()


class DouyinAuthManager(PlatformAuthManager):
    """兼容层：保留旧路由 /api/v1/auth/douyin/* 的全部行为。"""

    def __init__(self):
        super().__init__("douyin")


def _netscape_cookie_file(cookies: list[dict]) -> str:
    """把 Playwright cookie 导出为 yt-dlp 可读的 Netscape cookies.txt。

    从我们自己的浏览器上下文导出的是明文 Cookie，因此绕开 Chrome 127+
    app-bound 加密导致的 --cookies-from-browser 失效问题。
    """
    lines = ["# Netscape HTTP Cookie File", "# 由视萃本机登录自动导出，请勿分享"]
    for c in cookies:
        domain = str(c.get("domain") or "")
        if not domain:
            continue
        name = str(c.get("name") or "")
        value = str(c.get("value") or "")
        if not name or not value:
            continue
        flag = "TRUE" if domain.startswith(".") else "FALSE"
        secure = "TRUE" if c.get("secure") else "FALSE"
        try:
            expires = int(float(c.get("expires") or 0))
        except (TypeError, ValueError):
            expires = 0
        if expires < 0:
            expires = 0
        lines.append(
            "\t".join((domain, flag, str(c.get("path") or "/"), secure, str(expires), name, value))
        )
    return "\n".join(lines) + "\n"


class AuthRegistry:
    """四个平台各一个 manager，供路由层统一查询。"""

    def __init__(self):
        self.managers: dict[str, PlatformAuthManager] = {
            platform: PlatformAuthManager(platform) for platform in AUTH_PLATFORMS
        }

    def get(self, platform: str) -> PlatformAuthManager:
        manager = self.managers.get(platform)
        if manager is None:
            raise KeyError(platform)
        return manager

    def public_status(self) -> dict[str, Any]:
        return {
            "platforms": [manager.public_status() for manager in self.managers.values()],
            "playwright_available": PLAYWRIGHT_AVAILABLE,
        }
