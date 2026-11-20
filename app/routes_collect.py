# -*- coding: utf-8 -*-
"""采集路由：多平台账号连接、收藏夹浏览与手动勾选入库。

本模块属于采集链（app/sources），商业构建不加载本文件。
主 server 启动时通过 register_collect_routes() 条件注册。

保留的旧接口：/api/v1/library/sync*、/api/v1/library/items。
旧抖音登录路径 /api/v1/auth/douyin/{start,status,qr,logout} 由下面的
动态平台路由等价承接，行为与状态完全一致。
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .config import PLATFORM_COLOR, PLATFORM_LABEL
from .db import Database
from .jobs import JobManager
from .sources import parse_input
from .sources.auth import AuthRegistry
from .sources.favorites import FavoritesError, list_folders, list_items
from .sources.library import DouyinLibrarySync, refresh_groups

_FOLDER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class LibrarySyncRequest(BaseModel):
    days: int = 90
    limit: int = 200
    auto_analyze: bool = True


class FavoritesAnalyzeRequest(BaseModel):
    urls: list[str] = Field(default_factory=list, min_length=1, max_length=60)
    analysis_goal: str = Field(default="", max_length=2000)


def _manager(registry: AuthRegistry, platform: str):
    try:
        return registry.get(platform)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"不支持的平台: {platform}") from exc


def register_collect_routes(app: FastAPI, db: Database, job_manager: JobManager) -> None:
    """在 app 上注册平台采集相关路由（商业版不调用本函数）。"""

    registry = AuthRegistry()
    library_sync = DouyinLibrarySync(db)
    library_state: dict[str, Any] = {"status": "idle", "result": None, "error": None}
    library_task: Optional[asyncio.Task] = None

    async def _run_library_sync(request: LibrarySyncRequest) -> None:
        nonlocal library_state, library_task
        library_state = {"status": "running", "result": None, "error": None}
        try:
            result = await library_sync.sync(days=request.days, limit=request.limit)
            queued = []
            if request.auto_analyze:
                for item in result.get("selected_items", []):
                    try:
                        platform, _, final_url = parse_input(item["url"])
                    except ValueError:
                        db.update_library_item(item["id"], analysis_status="invalid_url")
                        continue
                    flags = item.get("source_flags", [])
                    source_kind = "library" if len(flags) > 1 else (flags[0] if flags else "library")
                    job = db.create_job(
                        item["url"], final_url, platform,
                        source_kind=source_kind,
                        library_item_id=item["id"],
                    )
                    db.update_library_item(item["id"], selected=1, analysis_status="queued")
                    await job_manager.enqueue(job["id"])
                    queued.append(job["id"])
            result["queued_job_ids"] = queued
            refresh_groups(db)
            library_state = {"status": result.get("status", "success"), "result": result, "error": None}
        except Exception as exc:
            library_state = {"status": "error", "result": None, "error": str(exc)}
        finally:
            library_task = None

    # ------------------------------------------------------------ 账号连接
    @app.get("/api/v1/auth/platforms")
    async def auth_platforms() -> dict[str, Any]:
        status = registry.public_status()
        for entry in status["platforms"]:
            entry["color"] = PLATFORM_COLOR.get(entry["platform"], "#9b5037")
            entry["label"] = PLATFORM_LABEL.get(entry["platform"], entry["platform"])
        return status

    @app.post("/api/v1/auth/{platform}/start")
    async def start_login(platform: str) -> dict[str, Any]:
        return await _manager(registry, platform).start()

    @app.get("/api/v1/auth/{platform}/status")
    async def login_status(platform: str) -> dict[str, Any]:
        return _manager(registry, platform).public_status()

    @app.get("/api/v1/auth/{platform}/qr")
    async def login_qr(platform: str) -> Response:
        data = await _manager(registry, platform).qr_bytes()
        if not data:
            raise HTTPException(status_code=404, detail="二维码尚未生成")
        return Response(content=data, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/auth/{platform}/logout")
    async def logout(platform: str) -> dict[str, Any]:
        return await _manager(registry, platform).logout()

    # ------------------------------------------------------------ 收藏夹
    @app.get("/api/v1/favorites/{platform}/folders")
    async def favorites_folders(platform: str) -> dict[str, Any]:
        _manager(registry, platform)  # 平台合法性校验
        try:
            return await list_folders(platform)
        except FavoritesError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"收藏夹读取失败：{type(exc).__name__}") from exc

    @app.get("/api/v1/favorites/{platform}/folders/{folder_id}/items")
    async def favorites_items(
        platform: str,
        folder_id: str,
        limit: int = Query(default=60, ge=1, le=60),
    ) -> dict[str, Any]:
        _manager(registry, platform)
        if not _FOLDER_ID_RE.fullmatch(folder_id):
            raise HTTPException(status_code=422, detail="收藏夹 ID 无效")
        try:
            return await list_items(platform, folder_id, limit)
        except FavoritesError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"收藏内容读取失败：{type(exc).__name__}") from exc

    @app.post("/api/v1/favorites/analyze", status_code=202)
    async def analyze_selected(request: FavoritesAnalyzeRequest) -> dict[str, Any]:
        """把用户手动勾选的视频送入既有分析流水线。"""
        accepted, rejected = [], []
        for value in dict.fromkeys(u.strip() for u in request.urls if u and u.strip()):
            try:
                platform, _, final_url = parse_input(value)
            except ValueError as exc:
                rejected.append({"url": value, "error": str(exc)})
                continue
            job = db.create_job(
                value, final_url, platform,
                source_kind="favorites",
                analysis_goal=request.analysis_goal.strip(),
            )
            await job_manager.enqueue(job["id"])
            accepted.append(job["id"])
        if not accepted:
            raise HTTPException(status_code=422, detail={"accepted": [], "rejected": rejected})
        return {"accepted": accepted, "rejected": rejected}

    # ------------------------------------------------------------ 旧素材库接口
    @app.post("/api/v1/library/sync", status_code=202)
    async def start_library_sync(request: LibrarySyncRequest) -> dict[str, Any]:
        nonlocal library_task
        if library_task and not library_task.done():
            raise HTTPException(status_code=409, detail="素材同步正在进行")
        library_task = asyncio.create_task(_run_library_sync(request), name="douyin-library-sync")
        return {"status": "queued", "days": request.days, "limit": request.limit, "auto_analyze": request.auto_analyze}

    @app.get("/api/v1/library/sync/status")
    async def get_library_sync_status() -> dict[str, Any]:
        return library_state

    @app.get("/api/v1/library/items")
    async def list_library_items(category: Optional[str] = None, limit: int = Query(default=200, ge=1, le=500)) -> dict[str, Any]:
        return {"items": db.list_library_items(category=category, limit=limit)}
