# -*- coding: utf-8 -*-
"""采集路由：抖音登录、素材库同步、链接版任务创建辅助。

本模块属于采集链（app/sources），商业构建不加载本文件。
主 server 启动时通过 register_collect_routes() 条件注册。
"""
from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel

from .db import Database
from .jobs import JobManager
from .sources import parse_input
from .sources.auth import DouyinAuthManager
from .sources.library import DouyinLibrarySync, refresh_groups


class LibrarySyncRequest(BaseModel):
    days: int = 90
    limit: int = 200
    auto_analyze: bool = True


def register_collect_routes(app: FastAPI, db: Database, job_manager: JobManager) -> None:
    """在 app 上注册平台采集相关路由（商业版不调用本函数）。"""

    auth_manager = DouyinAuthManager()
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

    @app.post("/api/v1/auth/douyin/start")
    async def start_douyin_login() -> dict[str, Any]:
        return await auth_manager.start()

    @app.get("/api/v1/auth/douyin/status")
    async def douyin_login_status() -> dict[str, Any]:
        return auth_manager.public_status()

    @app.get("/api/v1/auth/douyin/qr")
    async def douyin_login_qr() -> Response:
        data = await auth_manager.qr_bytes()
        if not data:
            raise HTTPException(status_code=404, detail="二维码尚未生成")
        return Response(content=data, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/auth/douyin/logout")
    async def logout_douyin() -> dict[str, Any]:
        return await auth_manager.logout()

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
