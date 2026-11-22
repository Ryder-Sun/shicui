# -*- coding: utf-8 -*-
"""FastAPI backend for the local Media Video Analyzer service."""

from __future__ import annotations

import asyncio
import contextlib
import json
import html
import io
import re
import shutil
import uuid
import zipfile
import sqlite3
from urllib.parse import quote
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import OUTPUT_DIR, PROJECT_ROOT
from .db import Database
from .jobs import JobManager
from .render import render_report, REPORT_TEMPLATE, _cover_html
from .titles import report_filename, clean_title
from .skill_export import build_group_skill
from .report_package import build_report_package
from .topic_summary import generate_topic_summary


class JobCreateRequest(BaseModel):
    urls: list[str] = Field(default_factory=list, description="视频链接或分享文本")
    text: Optional[str] = Field(default=None, description="一行一个链接的批量文本")
    no_comments: bool = False
    analysis_goal: str = Field(default="", max_length=2000, description="希望从视频中获得什么")
    duration_sec: Optional[float] = Field(default=None, ge=0, description="已知时长（上传文件时由 ffprobe 得到），用于精确预估额度")


class LibrarySyncRequest(BaseModel):
    days: int = Field(default=90, ge=1, le=3650)
    limit: int = Field(default=200, ge=1, le=200)
    auto_analyze: bool = True


class BatchDownloadRequest(BaseModel):
    report_ids: list[str] = Field(default_factory=list, min_length=1)


class ReportGroupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=50)


class MoveReportsRequest(BatchDownloadRequest):
    group_id: Optional[str] = None


db = Database()
job_manager = JobManager(db)


def _safe_path(path: str | Path) -> Path:
    candidate = Path(path).resolve()
    root = PROJECT_ROOT.resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="文件路径不在项目目录内") from exc
    return candidate


def _job_public(job: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    if not job:
        return None
    result = dict(job)
    result["cancel_requested"] = bool(result.get("cancel_requested"))
    return result


def _index_existing_reports() -> None:
    """Include completed CLI runs without recrawling or changing their manifests."""
    with db.connect() as conn:
        known = {str(Path(row[0]).resolve()) for row in conn.execute("SELECT manifest_path FROM reports")}
    for manifest_path in OUTPUT_DIR.glob("*/manifest.json"):
        if str(manifest_path.resolve()) in known:
            continue
        run_dir = manifest_path.parent
        if not (run_dir / "report.html").is_file():
            continue
        try:
            run_dir.resolve().relative_to(PROJECT_ROOT.resolve())
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            meta, analysis = manifest["meta"], manifest["analysis"]
            if not isinstance(meta, dict) or not isinstance(analysis, dict):
                continue
            if not meta.get("platform") or not meta.get("source_url"):
                continue
            transcript_path = run_dir / "transcript.txt"
            transcript = transcript_path.read_text(encoding="utf-8") if transcript_path.exists() else ""
            lines = transcript.splitlines()
            if len(lines) >= 3 and lines[1].startswith("http"):
                transcript = "\n".join(lines[3:])
            cover = next((run_dir / "crawl").rglob("cover*"), None)
            report_path = render_report(meta, analysis, transcript, [], cover, run_dir, manifest.get("models", {}))
        except (OSError, ValueError, KeyError, TypeError):
            continue
        job = db.create_job(meta["source_url"], meta["source_url"], meta["platform"], source_kind="local")
        db.update_job(job["id"], status="succeeded", phase="complete", progress=100, run_dir=str(run_dir))
        db.upsert_report(job["id"], meta, report_path, manifest_path)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await asyncio.to_thread(_index_existing_reports)
    await job_manager.start()
    yield
    await job_manager.stop()


app = FastAPI(
    title="视萃接口",
    version="0.1.0",
    description="本机视频知识分析服务的 API 基座",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    # 浏览器插件以 chrome-extension://<id> 作为来源，放行它才能让悬浮窗直接调本机服务
    allow_origin_regex=r"^(chrome-extension|moz-extension)://[a-z0-9-]+$",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/assets", StaticFiles(directory=PROJECT_ROOT / "web", check_dir=False), name="assets")

# 采集路由（抖音登录/素材库同步）: 个人版加载，商业构建不含 app/sources 时跳过
with contextlib.suppress(ImportError):
    from .routes_collect import register_collect_routes

    register_collect_routes(app, db, job_manager)


@app.get("/", include_in_schema=False)
async def frontend() -> FileResponse:
    return FileResponse(PROJECT_ROOT / "web" / "index.html", media_type="text/html")


@app.get("/api/v1/health")
async def health() -> dict[str, Any]:
    return {"status": "ok", "service": "media-video-analyzer", "worker": any(not task.done() for task in job_manager.worker_tasks)}


# ---------------------------------------------------------------- 额度钱包 API
class TopupRequest(BaseModel):
    amount: float = Field(gt=0, le=100000, description="充值点数")
    method: str = Field(default="demo", description="支付方式（原型阶段仅 demo）")


@app.get("/api/v1/wallet")
async def get_wallet() -> dict[str, Any]:
    """钱包快照 + 最近流水。"""
    from .config import estimate_credits

    wallet = db.get_wallet()
    return {
        "wallet": wallet,
        "ledger": db.list_ledger(limit=50),
        "pricing": {
            "credits_per_1k_tokens": 0.5,
            "credits_per_asr_minute": 1.0,
            "freeze_per_job": estimate_credits()["freeze"],
            "estimate_default_minutes": 15,
        },
    }


@app.post("/api/v1/wallet/topup")
async def topup(payload: TopupRequest) -> dict[str, Any]:
    """充值入账。原型阶段直接入账，生产环境应接支付回调验证后再调用。"""
    balance = db.topup_credits(payload.amount, {"method": payload.method, "source": "api"})
    return {"wallet": db.get_wallet(), "balance": balance}


@app.get("/api/v1/credits/estimate")
async def estimate(duration_sec: Optional[float] = Query(default=None, ge=0)) -> dict[str, Any]:
    """提交前预估：给定视频时长返回预计消耗区间。

    时长未知时按 ESTIMATE_DEFAULT_MINUTES 兜底，confidence=assumed，
    前端据此显示「按典型时长估算」，避免把估算值说成确定值。
    """
    from .config import estimate_credits

    result = estimate_credits(duration_sec)
    wallet = db.get_wallet()
    result["wallet"] = {"available": wallet["available"], "frozen": wallet["frozen"]}
    result["affordable"] = wallet["available"] >= result["freeze"]
    return result


VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
AUDIO_SUFFIXES = {".mp3", ".m4a", ".wav", ".aac", ".flac"}
SUBTITLE_SUFFIXES = {".srt", ".vtt"}
UPLOAD_MAX_BYTES = 2 * 1024 * 1024 * 1024


@app.post("/api/v1/uploads", status_code=202)
async def upload_job(
    file: UploadFile = File(..., description="音视频或字幕文件"),
    subtitle: Optional[UploadFile] = File(default=None, description="可选字幕，提供时跳过 ASR"),
    analysis_goal: str = Form(default="", description="希望从视频中获得什么"),
) -> dict[str, Any]:
    """本地上传入口：平台采集被剥离后，这是用户导入自己素材的唯一通道。

    有字幕就直通转写（零 ASR 成本、句级时间戳），没有则走 ASR。
    上传即给出按真实时长计算的预估，并按预估上限冻结额度。
    """
    from .audio import probe_duration
    from .cli import parse_subtitle
    from .config import estimate_credits

    main_suffix = Path(file.filename or "").suffix.lower()
    allowed = VIDEO_SUFFIXES | AUDIO_SUFFIXES | SUBTITLE_SUFFIXES
    if main_suffix not in allowed:
        raise HTTPException(
            status_code=422,
            detail=f"不支持的文件类型 {main_suffix or '（无扩展名）'}；支持 mp4/mov/mp3/m4a/wav/srt/vtt",
        )
    subtitle_suffix = Path(subtitle.filename or "").suffix.lower() if subtitle else ""
    if subtitle and subtitle_suffix not in SUBTITLE_SUFFIXES:
        raise HTTPException(status_code=422, detail="字幕仅支持 .srt 或 .vtt")

    upload_dir = OUTPUT_DIR / "_uploads" / uuid.uuid4().hex
    upload_dir.mkdir(parents=True, exist_ok=True)
    try:
        main_path = upload_dir / f"source{main_suffix}"
        with main_path.open("wb") as handle:
            shutil.copyfileobj(file.file, handle)
        if main_path.stat().st_size > UPLOAD_MAX_BYTES:
            raise HTTPException(status_code=413, detail="文件超过 2GB 上限")

        subtitle_path = None
        if subtitle:
            subtitle_path = upload_dir / f"subtitle{subtitle_suffix}"
            with subtitle_path.open("wb") as handle:
                shutil.copyfileobj(subtitle.file, handle)
        elif main_suffix in SUBTITLE_SUFFIXES:
            subtitle_path, main_path = main_path, None

        duration = 0.0
        if main_path is not None:
            duration = float(probe_duration(main_path) or 0)
        elif subtitle_path is not None:
            # 只有字幕时用最后一条时间戳作为时长，保证预估不虚低
            marks = re.findall(r"^\[(\d+):(\d{2})\]", parse_subtitle(subtitle_path), re.M)
            if marks:
                duration = float(max(int(minute) * 60 + int(second) for minute, second in marks))

        estimate = estimate_credits(duration or None)
        wallet = db.get_wallet()
        if wallet["available"] < estimate["freeze"]:
            raise HTTPException(
                status_code=402,
                detail={
                    "error": "额度不足",
                    "required": estimate["freeze"],
                    "available": wallet["available"],
                    "estimate": estimate,
                    "hint": f"本次预计消耗 {estimate['low']}–{estimate['high']} 点，请先充值后再上传",
                },
            )

        job = db.create_job(
            Path(file.filename or "本地上传").stem or "本地上传",
            f"local://{upload_dir}",
            "local",
            source_kind="upload",
            analysis_goal=analysis_goal.strip(),
        )
        if not db.freeze_credits(estimate["freeze"], job["id"]):
            raise HTTPException(status_code=402, detail={"error": "额度不足"})
        db.update_job(job["id"], credit_frozen=estimate["freeze"], credit_estimate=estimate["credits"])
        await job_manager.enqueue(job["id"])
        return {"job": _job_public(db.get_job(job["id"])), "estimate": estimate}
    except HTTPException:
        shutil.rmtree(upload_dir, ignore_errors=True)
        raise
    except Exception as exc:  # noqa: BLE001 - 上传失败要清理半成品并给出可读原因
        shutil.rmtree(upload_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"上传处理失败：{exc}") from exc


def _input_lines(request: JobCreateRequest) -> list[str]:
    values = [value.strip() for value in request.urls if value and value.strip()]
    if request.text:
        values.extend(line.strip() for line in request.text.splitlines() if line.strip())
    # Preserve order while removing duplicate pasted links/text.
    return list(dict.fromkeys(values))


@app.post("/api/v1/jobs", status_code=202)
async def create_jobs(request: JobCreateRequest) -> dict[str, Any]:
    values = _input_lines(request)
    if not values:
        raise HTTPException(status_code=422, detail="至少提供一个视频链接")
    try:
        from .sources import parse_input  # 采集链: 商业构建不含
    except ImportError:
        raise HTTPException(status_code=501, detail="本版本不含平台采集功能，请使用本地上传") from None
    from .config import estimate_credits

    accepted, rejected = [], []
    valid = []
    for value in values:
        try:
            platform, original, final_url = parse_input(value)
            valid.append((value, final_url, platform))
        except ValueError as exc:
            rejected.append({"input": value, "error": str(exc)})

    if not valid:
        raise HTTPException(status_code=422, detail={"accepted": [], "rejected": rejected})

    # 额度硬拦截：按预估上限一次性冻结全部任务，余额不足整体拒绝。
    estimate = estimate_credits(request.duration_sec)
    freeze_each = estimate["freeze"]
    freeze_total = round(freeze_each * len(valid), 2)
    wallet_before = db.get_wallet()
    if wallet_before["available"] < freeze_total:
        raise HTTPException(
            status_code=402,
            detail={
                "error": "额度不足",
                "required": freeze_total,
                "available": wallet_before["available"],
                "estimate": estimate,
                "hint": f"本次预计消耗 {estimate['low']}–{estimate['high']} 点，请先充值后再提交",
            },
        )

    for value, final_url, platform in valid:
        job = db.create_job(
            value, final_url, platform, source_kind="manual",
            analysis_goal=request.analysis_goal.strip(),
        )
        if not db.freeze_credits(freeze_each, job["id"]):
            # 理论上不会走到（前面已检查总额），兜底：把已建的标记失败并退还
            db.update_job(job["id"], status="failed", error="额度不足，未冻结")
            rejected.append({"input": value, "error": "额度不足"})
            continue
        db.update_job(job["id"], credit_frozen=freeze_each, credit_estimate=estimate["credits"])
        accepted.append(db.get_job(job["id"]))
        await job_manager.enqueue(job["id"])
    if not accepted:
        raise HTTPException(status_code=402, detail={"accepted": [], "rejected": rejected})
    return {"jobs": [_job_public(job) for job in accepted], "rejected": rejected, "estimate": estimate}


@app.get("/api/v1/jobs")
async def list_jobs(limit: int = Query(default=100, ge=1, le=500)) -> dict[str, Any]:
    return {"jobs": [_job_public(job) for job in db.list_jobs(limit)]}


@app.get("/api/v1/jobs/{job_id}")
async def get_job(job_id: str) -> dict[str, Any]:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"job": _job_public(job)}


@app.post("/api/v1/jobs/{job_id}/cancel")
async def cancel_job(job_id: str) -> dict[str, Any]:
    try:
        job = job_manager.control(job_id, "cancel")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc
    return {"job": _job_public(job)}


@app.post("/api/v1/jobs/{job_id}/pause")
async def pause_job(job_id: str) -> dict[str, Any]:
    try:
        job = job_manager.control(job_id, "pause")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"job": _job_public(job)}


@app.post("/api/v1/jobs/{job_id}/resume")
async def resume_job(job_id: str) -> dict[str, Any]:
    try:
        job = await job_manager.resume(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"job": _job_public(job)}


@app.delete("/api/v1/jobs/{job_id}")
async def delete_job(job_id: str) -> dict[str, Any]:
    try:
        job = job_manager.control(job_id, "delete")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"job": _job_public(job)}


@app.post("/api/v1/jobs/{job_id}/retry", status_code=202)
async def retry_job(job_id: str) -> dict[str, Any]:
    try:
        job = await job_manager.retry(job_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"job": _job_public(job)}


@app.get("/api/v1/events")
async def events(job_id: Optional[str] = None) -> StreamingResponse:
    queue = job_manager.events.subscribe()

    async def stream():
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                    if job_id and event.get("job_id") != job_id:
                        continue
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            job_manager.events.unsubscribe(queue)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.get("/api/v1/reports")
async def list_reports(limit: int = Query(default=100, ge=1, le=500)) -> dict[str, Any]:
    return {"reports": db.list_reports(limit), "groups": db.list_report_groups()}


@app.get("/api/v1/reports/lookup")
async def lookup_report(url: str = Query(..., description="视频来源链接")) -> dict[str, Any]:
    """查这个视频是否已经分析过，避免同一内容重复扣额度。

    注意：必须注册在 /reports/{report_id} 之前，否则会被当成报告 ID。
    """
    report = db.find_report_by_source(url)
    if not report:
        return {"found": False, "report": None}
    manifest_path = _safe_path(report["manifest_path"]) if report.get("manifest_path") else None
    one_liner = ""
    duration = None
    if manifest_path and manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            one_liner = (manifest.get("analysis") or {}).get("one_liner") or ""
            duration = (manifest.get("meta") or {}).get("duration_sec")
        except (OSError, json.JSONDecodeError):
            pass
    return {
        "found": True,
        "report": {
            "id": report["id"],
            "title": report.get("title") or "",
            "author": report.get("author") or "",
            "platform": report.get("platform") or "",
            "created_at": report.get("created_at") or "",
            "credit_settled": report.get("credit_settled") or 0,
            "duration_sec": duration,
            "one_liner": one_liner,
        },
    }


@app.post("/api/v1/report-groups/auto")
async def auto_group_reports() -> dict:
    return {"grouped": db.auto_group_reports()}


@app.post("/api/v1/report-groups/move")
async def move_reports(payload: MoveReportsRequest) -> dict:
    try:
        db.move_reports(payload.report_ids, payload.group_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc
    return {"status": "ok"}


@app.post("/api/v1/report-groups")
@app.patch("/api/v1/report-groups/{group_id}")
async def save_report_group(payload: ReportGroupRequest, group_id: Optional[str] = None) -> dict:
    try:
        return {"id": db.save_report_group(payload.name, group_id)}
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail="分组名称已存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc


def _group_skill_archive(group_id: str) -> tuple[str, bytes]:
    group = next((group for group in db.list_report_groups() if group["id"] == group_id), None)
    if not group:
        raise HTTPException(status_code=404, detail="分组不存在")
    reports = db.reports_in_group(group_id)
    if not reports:
        raise HTTPException(status_code=400, detail="分组内没有报告，无法转换为 Skill")
    sources = []
    for report in reports:
        title = report.get("title") or "未命名报告"
        run_dir = _safe_path(report["run_dir"])
        paths = {"html": _safe_path(report["report_path"]), "manifest": _safe_path(report["manifest_path"]), "transcript": _safe_path(run_dir / "transcript.txt")}
        for label, path in paths.items():
            if not path.is_file():
                label = {"html": "分析报告", "manifest": "分析数据", "transcript": "原文稿"}[label]
                raise HTTPException(status_code=410, detail=f"《{title}》缺少{label}，请补齐后再转换")
        try:
            manifest = json.loads(paths["manifest"].read_text(encoding="utf-8"))
            analysis = manifest.get("analysis")
            if not isinstance(analysis, dict) or not analysis:
                raise ValueError("缺少分析")
            summary_path = _safe_path(run_dir / "summary.md")
            sources.append({"report": report, "analysis": analysis, "html": paths["html"].read_bytes(), "transcript": paths["transcript"].read_text(encoding="utf-8"), "summary": summary_path.read_text(encoding="utf-8") if summary_path.is_file() else ""})
        except (OSError, ValueError, AttributeError) as exc:
            raise HTTPException(status_code=422, detail=f"《{title}》的分析数据或原文稿无法读取") from exc
    return build_group_skill(group, sources)


@app.post("/api/v1/report-groups/{group_id}/skill")
async def export_group_skill(group_id: str) -> Response:
    name, archive = await asyncio.to_thread(_group_skill_archive, group_id)
    return Response(archive, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}.zip"'})


def _group_topic_summary(group_id: str) -> dict:
    group = next((item for item in db.list_report_groups() if item["id"] == group_id), None)
    if not group:
        raise HTTPException(status_code=404, detail="分组不存在")
    reports = db.reports_in_group(group_id)
    if len(reports) < 2:
        raise HTTPException(status_code=422, detail="专题综述至少需要两份报告，请先将相关报告移入分组")
    sources = []
    for report in reports:
        path = _safe_path(report["manifest_path"])
        if not path.is_file():
            raise HTTPException(status_code=410, detail=f"《{report.get('title') or '未命名报告'}》缺少分析数据，请补齐后再生成")
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            analysis = manifest.get("analysis")
            if not isinstance(analysis, dict) or not analysis:
                raise ValueError("缺少分析")
        except (OSError, ValueError, AttributeError) as exc:
            raise HTTPException(status_code=422, detail="组内报告的分析数据无法读取，请补齐后再生成") from exc
        sources.append({"report": report, "analysis": analysis})
    try:
        return generate_topic_summary(group, sources)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail="请先在本机配置模型密钥，再生成专题综述") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail="专题综述生成失败或来源校验未通过，请稍后重试") from exc


@app.post("/api/v1/report-groups/{group_id}/summary")
async def create_group_topic_summary(group_id: str) -> dict:
    return await asyncio.to_thread(_group_topic_summary, group_id)


@app.delete("/api/v1/report-groups/{group_id}")
async def delete_report_group(group_id: str) -> dict:
    try:
        db.delete_report_group(group_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc
    return {"status": "ok"}


@app.post("/api/v1/reports/batch-delete")
async def batch_delete_reports(payload: BatchDownloadRequest) -> dict:
    try:
        deleted = db.delete_reports(payload.report_ids)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from exc
    # 采集链按重构拆到 app.sources；商业构建可能不含该包，缺失时跳过自动分组。
    with contextlib.suppress(ImportError):
        from .sources.library import refresh_groups
        refresh_groups(db)
    return {"deleted": deleted}


@app.delete("/api/v1/reports/{report_id}")
async def delete_report(report_id: str) -> dict:
    return await batch_delete_reports(BatchDownloadRequest(report_ids=[report_id]))


@app.get("/api/v1/reports/{report_id}")
async def get_report(report_id: str) -> dict[str, Any]:
    report = db.get_report(report_id)
    if not report:
        raise HTTPException(status_code=404, detail="报告不存在")
    manifest_path = _safe_path(report["manifest_path"])
    if not manifest_path.exists():
        raise HTTPException(status_code=410, detail="报告文件已不存在")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail="报告 manifest 无法读取") from exc
    return {"report": report, "manifest": manifest}


@app.get("/api/v1/reports/{report_id}/package")
async def download_report_package(report_id: str) -> Response:
    """单视频知识包（zip）：README + 报告 + 原文 + analysis.json，可直接交给 Agent。"""
    report = db.get_report(report_id)
    if not report:
        raise HTTPException(status_code=404, detail="报告不存在")
    manifest_path = _safe_path(report["manifest_path"])
    if not manifest_path.is_file():
        raise HTTPException(status_code=410, detail="报告文件已不存在")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail="报告 manifest 无法读取") from exc
    filename, payload = build_report_package(report, _safe_path(report["run_dir"]), manifest)
    return Response(
        payload,
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename*=utf-8''{quote(filename)}",
            "Cache-Control": "no-cache",
        },
    )


@app.get("/api/v1/reports/{report_id}/download")
async def download_report(report_id: str, request: Request) -> Response:
    report, path, media = _report_artifact(report_id, "html")
    return _download_html(report, path, str(request.base_url).rstrip("/"))


@app.post("/api/v1/reports/batch-download")
async def batch_download_reports(payload: BatchDownloadRequest) -> StreamingResponse:
    archive = io.BytesIO()
    filenames: set[str] = set()
    downloaded = 0
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for report_id in dict.fromkeys(payload.report_ids):
            report = db.get_report(report_id)
            if not report:
                raise HTTPException(status_code=404, detail="所选报告不存在")
            path = _safe_path(report.get("report_path", ""))
            if not path.is_file():
                raise HTTPException(status_code=410, detail="所选报告文件已不存在")
            filename = report_filename(report.get("title") or "视频报告", "html")
            if filename in filenames:
                filename = f"{Path(filename).stem}-{report_id}.html"
            filenames.add(filename)
            bundle.write(path, filename)
            downloaded += 1
    if not downloaded:
        raise HTTPException(status_code=404, detail="没有可下载的报告")
    archive.seek(0)
    return StreamingResponse(archive, media_type="application/zip", headers={"Content-Disposition": "attachment; filename*=UTF-8''%E6%8B%BE%E7%9F%A5-%E6%89%B9%E9%87%8F%E6%8A%A5%E5%91%8A.zip"})


def _report_artifact(report_id: str, extension: str) -> tuple[dict, Path, str]:
    report = db.get_report(report_id)
    if not report:
        raise HTTPException(status_code=404, detail="报告不存在")
    run_dir = _safe_path(report["run_dir"])
    # Older CLI runs may contain a raw social title. Re-render once on first
    # export so the visible report and its download name use the same title.
    if clean_title(report.get("title")) != str(report.get("title") or ""):
        try:
            manifest = json.loads(_safe_path(report["manifest_path"]).read_text(encoding="utf-8"))
            transcript_path = run_dir / "transcript.txt"
            transcript = transcript_path.read_text(encoding="utf-8") if transcript_path.exists() else ""
            lines = transcript.splitlines()
            if len(lines) >= 3 and lines[1].startswith("http"):
                transcript = "\n".join(lines[3:])
            cover = next(run_dir.joinpath("crawl").rglob("cover*"), None) if (run_dir / "crawl").exists() else None
            render_report(manifest.get("meta", {}), manifest.get("analysis", {}), transcript, [], cover, run_dir, manifest.get("models", {}))
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            pass
    summary_path = run_dir / "summary.md"
    if summary_path.is_file() and clean_title(report.get("title")) != str(report.get("title") or ""):
        try:
            lines = summary_path.read_text(encoding="utf-8").splitlines()
            if lines and lines[0].startswith("# "):
                lines[0] = f"# {clean_title(report.get('title'))}"
                summary_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass
    candidates = {"md": summary_path, "html": _safe_path(report["report_path"])}
    path = candidates.get(extension)
    if path is None or not path.is_file():
        raise HTTPException(status_code=410, detail="导出文件已不存在")
    if extension == "html":
        _refresh_report(report, path)
    media = "text/markdown; charset=utf-8" if extension == "md" else "text/html; charset=utf-8"
    return report, path, media


@app.get("/api/v1/reports/{report_id}/export/{extension}")
async def export_report(report_id: str, extension: str, request: Request) -> Response:
    extension = extension.lower()
    if extension in {"html", "md"}:
        report, path, media = _report_artifact(report_id, extension)
        if extension == "html":
            return _download_html(report, path, str(request.base_url).rstrip("/"))
        return FileResponse(path, media_type=media, filename=report_filename(report.get("title") or "视频报告", extension))
    if extension != "pdf":
        raise HTTPException(status_code=422, detail="支持 html、md、pdf 三种格式")
    report, html_path, _ = _report_artifact(report_id, "html")
    pdf_path = _safe_path(Path(report["run_dir"]) / report_filename(report.get("title") or "视频报告", "pdf"))
    if not pdf_path.exists() or pdf_path.stat().st_mtime < html_path.stat().st_mtime:
        try:
            await asyncio.to_thread(_render_pdf, html_path, pdf_path)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"PDF 导出失败：{exc}") from exc
    return FileResponse(pdf_path, media_type="application/pdf", filename=pdf_path.name)


def _render_pdf(html_path: Path, pdf_path: Path) -> None:
    from playwright.sync_api import sync_playwright
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=1)
        page.goto(html_path.as_uri(), wait_until="load")
        page.emulate_media(media="print")
        page.pdf(path=str(pdf_path), format="A4", print_background=True,
                 margin={"top": "12mm", "right": "12mm", "bottom": "14mm", "left": "12mm"})
        browser.close()


def _report_cover(report: dict) -> Optional[Path]:
    run_dir = _safe_path(report["run_dir"])
    return next((_safe_path(path) for path in sorted((run_dir / "crawl").rglob("cover*"))
                 if path.is_file() and path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}), None)


@app.get("/api/v1/reports/{report_id}/cover", include_in_schema=False)
async def report_cover(report_id: str) -> Response:
    report = db.get_report(report_id)
    if not report:
        raise HTTPException(status_code=404, detail="报告不存在")
    path = _report_cover(report)
    if path:
        return FileResponse(path, headers={"Cache-Control": "private, max-age=3600"})
    return Response('<svg xmlns="http://www.w3.org/2000/svg" width="96" height="68"><rect width="96" height="68" fill="#edf1f5"/><text x="48" y="38" text-anchor="middle" font-size="12" fill="#666">视频报告</text></svg>', media_type="image/svg+xml")


def _refresh_report(report: dict, path: Path) -> None:
    """Upgrade cached HTML only; never recrawl, reanalyze or change manifests."""
    renderer_mtime = max(REPORT_TEMPLATE.stat().st_mtime, Path(__file__).with_name("render.py").stat().st_mtime)
    if path.stat().st_mtime >= renderer_mtime:
        return
    manifest_path = _safe_path(report["manifest_path"])
    if not manifest_path.is_file():
        return  # Legacy HTML remains readable without its original manifest.
    run_dir = _safe_path(report["run_dir"])
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        transcript_path = _safe_path(run_dir / "transcript.txt")
        transcript = transcript_path.read_text(encoding="utf-8") if transcript_path.is_file() else ""
        lines = transcript.splitlines()
        if len(lines) >= 3 and lines[1].startswith("http"):
            transcript = "\n".join(lines[3:])
        render_report(manifest["meta"], manifest["analysis"], transcript, [], _report_cover(report), run_dir, manifest.get("models", {}))
    except (OSError, ValueError, KeyError, TypeError):
        return  # Keep an existing readable report if old source data is incomplete.


def _reader_html(report: dict, path: Path, base_url: str = "") -> str:
    # A complete, deterministic order also works for collections above the list API limit.
    with db.connect() as conn:
        reports = [dict(row) for row in conn.execute("SELECT * FROM reports WHERE deleted_at IS NULL ORDER BY created_at DESC, id DESC")]
    readable = []
    for item in reports:
        try:
            if _safe_path(item["report_path"]).is_file():
                readable.append(item)
        except HTTPException:
            continue
    index = next((i for i, item in enumerate(readable) if item["id"] == report["id"]), 0)
    def link(item):
        return html.escape(f'{base_url}/#report/{quote(item["id"], safe="")}', quote=True)
    previous = readable[index - 1] if index > 0 else None
    following = readable[index + 1] if index + 1 < len(readable) else None
    if previous:
        previous_html = (f'<a target="_top" class="pager-link" data-report="{html.escape(previous["id"])}"'
                         f' href="{link(previous)}" title="上一篇：{html.escape(clean_title(previous.get("title")))}">← 上一篇</a>')
    else:
        previous_html = '<span class="pager-link pager-end">已是第一篇</span>'
    if following:
        next_html = (f'<a target="_top" class="pager-link" data-report="{html.escape(following["id"])}"'
                     f' href="{link(following)}" title="下一篇：{html.escape(clean_title(following.get("title")))}">下一篇 →</a>')
    else:
        next_html = '<span class="pager-link pager-end">已是最后一篇</span>'
    nav = (f'<nav class="report-pager" aria-label="连续阅读">'
           f'<a target="_top" class="pager-link" href="{html.escape(base_url)}/#library">知识库</a>'
           f'{previous_html}{next_html}'
           f'<span class="pager-pos">{index + 1} / {len(readable)}</span></nav>')
    content = path.read_text(encoding="utf-8")
    content = re.sub(r"<footer\b[^>]*>.*?</footer>", "", content, flags=re.IGNORECASE | re.DOTALL)
    report_base = f'{html.escape(base_url)}/api/v1/reports/{quote(report["id"], safe="")}'
    exports = (
        '<details class="report-export-menu">'
        '<summary class="report-export" title="下载报告" aria-label="下载报告">↓</summary>'
        '<div class="report-export-options">'
        f'<a href="{report_base}/export/pdf" download>导出 PDF</a>'
        f'<a href="{report_base}/package" download>下载知识包 zip</a>'
        f'<a href="{report_base}/export/html" download>下载 HTML</a>'
        f'<a href="{report_base}/export/md" download>下载 Markdown</a>'
        f'<a href="{link(report)}" target="_blank" rel="noopener">独立阅读</a>'
        '</div></details>'
    )
    content = content.replace("__REPORT_EXPORTS__", exports)
    for shell in ('<div class="head-exports"></div>', '<div class="report-tab-tools"></div>'):
        if shell in content:
            content = content.replace(shell, shell.replace("></div>", f">{exports}</div>"), 1)
    # Local crawler media is addressable through the report artifact route when embedded.
    content = re.sub(
        r'(<video\b[^>]*\bsrc=")((?:crawl|media)/[^"?]+)(")',
        lambda match: f'{match.group(1)}{base_url}/api/v1/reports/{quote(report["id"], safe="")}/artifacts/{match.group(2)}{match.group(3)}',
        content,
    )
    if '<!-- report-navigation -->' in content:
        return content.replace('<!-- report-navigation -->', nav, 1)
    return content.replace('<body>', '<body>' + nav, 1)


def _download_html(report: dict, path: Path, base_url: str) -> Response:
    filename = quote(report_filename(report.get("title") or "视频报告", "html"))
    return HTMLResponse(_reader_html(report, path, base_url), headers={"Content-Disposition": f"attachment; filename*=utf-8''{filename}", "Cache-Control": "no-cache"})


@app.get("/api/v1/reports/{report_id}/view", include_in_schema=False)
async def view_report(report_id: str, request: Request, embedded: bool = False) -> Response:
    report = db.get_report(report_id)
    if not report:
        raise HTTPException(status_code=404, detail="报告不存在")
    path = _safe_path(report["report_path"])
    if not path.is_file():
        raise HTTPException(status_code=410, detail="报告文件已不存在")
    _refresh_report(report, path)
    content = _reader_html(report, path, str(request.base_url).rstrip("/"))
    if embedded:
        content = content.replace('<body>', '<body class="embedded">', 1)
    return HTMLResponse(content, headers={"Cache-Control": "no-cache"})


@app.get("/api/v1/reports/{report_id}/artifacts/{artifact_name:path}")
async def download_artifact(report_id: str, artifact_name: str) -> FileResponse:
    report = db.get_report(report_id)
    if not report:
        raise HTTPException(status_code=404, detail="报告不存在")
    run_dir = _safe_path(report["run_dir"])
    candidate = _safe_path(run_dir / artifact_name)
    try:
        candidate.relative_to(run_dir)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="产物路径无效") from exc
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="产物不存在")
    # Media elements must receive the artifact inline; attachment disposition
    # makes Chromium treat the source as a download and leaves a black player.
    return FileResponse(candidate, headers={"Content-Disposition": "inline"})


@app.get("/api/v1/groups")
async def list_groups() -> dict[str, Any]:
    groups = []
    for group in db.list_groups():
        item = dict(group)
        with contextlib.suppress(json.JSONDecodeError, TypeError):
            item["summary"] = json.loads(item.pop("summary_json") or "{}")
        with contextlib.suppress(json.JSONDecodeError, TypeError):
            item["report_ids"] = json.loads(item.pop("source_report_ids") or "[]")
        groups.append(item)
    return {"groups": groups}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.server:app", host="127.0.0.1", port=8080, reload=False)
