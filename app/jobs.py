# -*- coding: utf-8 -*-
"""Persistent, multi-worker job orchestration for the local API."""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import threading
from pathlib import Path
from typing import Any, Optional

from .cli import PipelineCancelled, run_pipeline
from .db import Database, now_iso


class EventHub:
    def __init__(self):
        self._subscribers: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=200)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.discard(queue)

    def publish(self, event: dict[str, Any]) -> None:
        for queue in tuple(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                try:
                    queue.get_nowait()
                    queue.put_nowait(event)
                except asyncio.QueueEmpty:
                    pass


_LOCAL_VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
_LOCAL_AUDIO_EXT = {".mp3", ".m4a", ".wav", ".aac", ".flac"}
_LOCAL_SUB_EXT = {".srt", ".vtt"}


def _local_inputs(job: dict) -> tuple[Optional[Path], Optional[Path]]:
    """解析上传任务：source_url 为 ``local://<目录>`` 时从中取音视频与字幕。"""
    source = str(job.get("source_url") or "")
    if not source.startswith("local://"):
        return None, None
    base = Path(source[len("local://"):])
    if not base.is_dir():
        raise RuntimeError("上传目录已不存在，请重新上传文件")
    video = subtitle = None
    for path in sorted(base.iterdir()):
        suffix = path.suffix.lower()
        if suffix in _LOCAL_SUB_EXT:
            subtitle = path
        elif suffix in (_LOCAL_VIDEO_EXT | _LOCAL_AUDIO_EXT):
            video = path
    if video is None and subtitle is None:
        raise RuntimeError("上传目录里没有可用的音视频或字幕文件")
    return video, subtitle


def _redact_error(value: Any) -> str:
    text = str(value or "")
    # Avoid persisting a complete cookie if a third-party exception includes
    # command arguments or request headers.
    text = re.sub(r"(?i)(sessionid|sid_tt|passport_csrf_token)=[^;\s]+", r"\1=<已隐藏>", text)
    return text[-4000:]


def _add_manifest_fields(run_dir: Path, job: dict, *, report_id: Optional[str] = None,
                         usage: Optional[dict] = None, billing: Optional[dict] = None) -> Path:
    manifest_path = run_dir / "manifest.json"
    if not manifest_path.exists():
        return manifest_path
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return manifest_path
    # Additive fields only: old manifest keys remain untouched.
    manifest["service"] = {
        "job_id": job["id"],
        "source_kind": job.get("source_kind", "manual"),
        "library_item_id": job.get("library_item_id"),
        "report_id": report_id,
        "completed_at": now_iso(),
    }
    # 真实用量与账单（增量字段，不触碰旧键，兼容断点续渲）
    if usage:
        manifest["usage"] = usage
    if billing:
        manifest["billing"] = billing
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest_path


class JobManager:
    MAX_AUTO_RETRIES = 2
    AUTO_RETRY_DELAYS = (5, 20)

    def __init__(self, db: Database):
        self.db = db
        self.events = EventHub()
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.worker_tasks: list[asyncio.Task] = []
        self._control_lock = threading.RLock()

    async def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.db.recover_running_jobs()
        for job_id in self.db.queued_job_ids():
            await self.queue.put(job_id)
        if not self.worker_tasks or all(task.done() for task in self.worker_tasks):
            self.worker_tasks = [asyncio.create_task(self._worker(), name=f"mva-job-worker-{i}") for i in range(6)]

    async def stop(self) -> None:
        for task in self.worker_tasks:
            task.cancel()
        for task in self.worker_tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self.worker_tasks.clear()

    def _publish_from_thread(self, event: dict[str, Any]) -> None:
        if self.loop:
            self.loop.call_soon_threadsafe(self.events.publish, event)

    async def _worker(self) -> None:
        while True:
            job_id = await self.queue.get()
            try:
                await asyncio.to_thread(self._run_job, job_id)
            finally:
                self.queue.task_done()

    def _run_job(self, job_id: str) -> None:
        with self._control_lock:
            job = self.db.claim_job(job_id)
            if not job:
                return
        self._publish_from_thread({"type": "job.started", "job_id": job_id, "status": "running"})

        reconciled = {"done": False}

        def on_event(payload: dict) -> None:
            progress = payload.get("progress")
            update = {"phase": payload.get("phase", "running")}
            if progress is not None:
                update["progress"] = progress
            if payload.get("run_dir"):
                update["run_dir"] = payload["run_dir"]
            with self._control_lock:
                current = self.db.get_job(job_id)
                if current and current["status"] == "running":
                    self.db.update_job(job_id, **update)
                    self._publish_from_thread({"type": "job.progress", "job_id": job_id, **payload})
                    # 拿到真实时长后，把提交时的估算冻结校正为实际预估（只做一次）
                    duration = payload.get("duration_sec")
                    if duration and not reconciled["done"]:
                        reconciled["done"] = True
                        self._reconcile_freeze(job_id, float(duration))

        def cancelled() -> bool:
            current = self.db.get_job(job_id)
            return not current or bool(current.get("cancel_requested"))

        try:
            local_file, subtitle_file = _local_inputs(job)
            result = run_pipeline(
                job["source_text"], event=on_event, cancel_check=cancelled,
                resume_run_dir=Path(job["run_dir"]) if job.get("run_dir") else None,
                analysis_goal=job.get("analysis_goal", ""),
                local_file=local_file, subtitle_file=subtitle_file,
                # 上传任务的文件在磁盘上被重命名过，标题用用户原始文件名
                display_title=job.get("source_text") if job.get("source_kind") == "upload" else None,
            )
            with self._control_lock:
                if cancelled():
                    raise PipelineCancelled("任务已停止")
                self._complete_job(job, result)
        except Exception as exc:
            with self._control_lock:
                current = self.db.get_job(job_id)
                if not current:
                    return
                if current["status"] == "deleted":
                    # A delete is a terminal tombstone. The worker may still
                    # unwind after observing cancel_requested; never turn it
                    # back into a visible cancelled task.
                    self._publish_from_thread({"type": "job.deleted", "job_id": job_id, "status": "deleted"})
                    return
                if current["status"] == "pausing":
                    status, error = "paused", None
                elif cancelled() or isinstance(exc, PipelineCancelled):
                    status, error = "cancelled", None
                else:
                    status, error = "failed", _redact_error(exc)
                # 失败/取消/暂停：退还冻结额度（暂停保留冻结，等 resume 再结算）
                if status in {"failed", "cancelled"}:
                    self.db.refund_credits(
                        float(job.get("credit_frozen") or 0) or self.db.frozen_for_job(job_id),
                        job_id, reason=f"{status}: {str(error or '')[:80]}",
                    )
                self.db.update_job(job_id, status=status, error=error, cancel_requested=0,
                                   finished_at=None if status == "paused" else now_iso())
                if status == "failed" and self._should_auto_retry(job, exc):
                    self._schedule_auto_retry(job, error)
                if job.get("library_item_id"):
                    self.db.update_library_item(job["library_item_id"], analysis_status=status)
                self._publish_from_thread({"type": f"job.{status}", "job_id": job_id, "status": status, "error": error})

    def _reconcile_freeze(self, job_id: str, duration_sec: float) -> None:
        """真实时长到手后校正冻结额度。

        提交时按时长未知的兜底值估算；这里换成精确估算。追冻失败（余额不足）
        说明用户负担不起这个视频，直接失败并退款，避免处理完才发现扣不动。
        """
        from .config import estimate_credits

        estimate = estimate_credits(duration_sec)
        job = self.db.get_job(job_id)
        if not job:
            return
        current = float(job.get("credit_frozen") or 0)
        adjusted = self.db.adjust_freeze(
            job_id, estimate["freeze"],
            {"duration_sec": duration_sec, "reason": "duration_known"},
        )
        if adjusted is None:
            self.db.refund_credits(current, job_id, reason="insufficient_for_actual_duration")
            self.db.update_job(job_id, credit_frozen=0)
            minutes = int(duration_sec) // 60
            raise RuntimeError(
                f"额度不足：该视频 {minutes} 分 {int(duration_sec) % 60:02d} 秒，"
                f"预计需要 {estimate['low']}–{estimate['high']} 点，请充值后重试"
            )
        self.db.update_job(job_id, credit_estimate=estimate["credits"])
        self._publish_from_thread({
            "type": "job.estimate", "job_id": job_id,
            "credit_frozen": adjusted, "estimate": estimate,
        })

    @classmethod
    def _should_auto_retry(cls, job: dict, exc: Exception) -> bool:
        if int(job.get("retry_count") or 0) >= cls.MAX_AUTO_RETRIES:
            return False
        text = str(exc).lower()
        transient = ("llm", "zgci", "json", "timeout", "timed out", "超时", "连接", "网络",
                     "http 5", "502", "503", "504", "temporarily", "暂时未响应", "转写失败")
        return any(token in text for token in transient)

    def _schedule_auto_retry(self, job: dict, error: str) -> None:
        if not self.loop:
            return
        count = int(job.get("retry_count") or 0) + 1
        delay = self.AUTO_RETRY_DELAYS[min(count - 1, len(self.AUTO_RETRY_DELAYS) - 1)]
        message = f"自动重试中（第 {count}/{self.MAX_AUTO_RETRIES} 次）：{error}"
        self.db.update_job(job["id"], error=message, finished_at=None)
        self._publish_from_thread({"type": "job.retrying", "job_id": job["id"], "retry_count": count, "delay": delay, "error": message})

        async def retry_later() -> None:
            await asyncio.sleep(delay)
            current = self.db.get_job(job["id"])
            if current and current.get("status") == "failed":
                await self.retry(job["id"], automatic=True)

        asyncio.run_coroutine_threadsafe(retry_later(), self.loop)

    def _complete_job(self, job: dict, result: dict) -> None:
            job_id = job["id"]
            category = None
            category_confidence = None
            if job.get("library_item_id"):
                item = next((x for x in self.db.list_library_items(limit=500)
                             if x.get("id") == job["library_item_id"]), None)
                if item:
                    category = item.get("category")
                    category_confidence = item.get("category_confidence")
            report_stub = self.db.upsert_report(
                job_id,
                result["meta"],
                Path(result["report"]),
                Path(result["run_dir"]) / "manifest.json",
                source_kind=job.get("source_kind"),
                category=category,
                category_confidence=category_confidence,
            )
            # 真实用量 → 按实结算：释放冻结，扣实际，退还差额
            from .config import credits_from_usage
            usage = result.get("usage") or {}
            billing = credits_from_usage(usage)
            frozen = float(job.get("credit_frozen") or 0) or self.db.frozen_for_job(job_id)
            actual = self.db.settle_credits(
                frozen, billing["total_credits"], job_id,
                {"llm_tokens": billing["llm_tokens"], "asr_seconds": billing["asr_seconds"]},
            )
            manifest_path = _add_manifest_fields(
                Path(result["run_dir"]), job, report_id=report_stub["id"],
                usage=usage, billing={**billing, "frozen": frozen, "settled": actual},
            )
            self.db.update_job(
                job_id,
                status="succeeded",
                phase="complete",
                progress=100,
                run_dir=str(result["run_dir"]),
                finished_at=now_iso(),
                error=None,
                credit_settled=actual,
                usage_json=json.dumps(usage, ensure_ascii=False),
            )
            if job.get("library_item_id"):
                self.db.update_library_item(
                    job["library_item_id"], analysis_status="completed", report_id=report_stub["id"]
                )
                from .sources.library import refresh_groups  # 采集链: 商业构建不含
                refresh_groups(self.db)
            self._publish_from_thread({
                "type": "job.completed",
                "job_id": job_id,
                "status": "succeeded",
                "report_id": report_stub["id"],
                "report_path": str(result["report"]),
                "manifest_path": str(manifest_path),
            })

    def control(self, job_id: str, action: str) -> Optional[dict]:
        with self._control_lock:
            job = self.db.get_job(job_id)
            if not job:
                raise KeyError(job_id)
            status = job["status"]
            if action == "cancel":
                result = self.db.cancel_job(job_id)
            elif action == "pause":
                if status not in {"queued", "running", "failed", "cancelled", "paused", "pausing"}:
                    raise ValueError("已完成的任务不能暂停")
                next_status = "pausing" if status in {"running", "pausing"} else "paused"
                result = self.db.update_job(job_id, status=next_status, cancel_requested=int(next_status == "pausing"))
            elif action == "resume":
                if status != "paused":
                    raise ValueError("任务暂停完成后才能继续")
                result = self.db.update_job(job_id, status="queued", cancel_requested=0, error=None, finished_at=None)
            elif action == "delete":
                if status == "succeeded":
                    raise ValueError("已完成任务关联知识库报告，不能在任务列表删除")
                # 删除未结算任务：退还冻结额度（幂等，按 credit_frozen 是否已被结算判断）
                if not job.get("credit_settled") and float(job.get("credit_frozen") or 0) > 0:
                    self.db.refund_credits(float(job["credit_frozen"]), job_id, reason="delete")
                    self.db.update_job(job_id, credit_frozen=0)
                # Keep the run directory and a tombstone, preventing startup re-indexing.
                result = self.db.update_job(job_id, status="deleted", cancel_requested=1, finished_at=now_iso())
                if result is None:
                    result = {**job, "status": "deleted", "cancel_requested": True, "finished_at": now_iso()}
            else:
                raise ValueError("不支持的任务操作")
            if job.get("library_item_id"):
                self.db.update_library_item(job["library_item_id"], analysis_status="candidate" if action == "delete" else result["status"])
            self.events.publish({"type": f"job.{action}", "job_id": job_id})
            return result

    async def resume(self, job_id: str) -> dict:
        job = self.control(job_id, "resume")
        await self.enqueue(job_id)
        return job

    async def enqueue(self, job_id: str) -> dict[str, Any]:
        job = self.db.get_job(job_id)
        if not job:
            raise KeyError(job_id)
        await self.queue.put(job_id)
        self.events.publish({"type": "job.queued", "job_id": job_id, "status": "queued"})
        return job

    async def retry(self, job_id: str, *, automatic: bool = False) -> dict[str, Any]:
        job = self.db.get_job(job_id)
        if not job:
            raise KeyError(job_id)
        if job["status"] not in {"failed", "cancelled"}:
            raise ValueError("只有失败或已取消的任务可以重试")
        retried = self.db.create_job(
            job["source_text"], job["source_url"], job["platform"],
            source_kind=job["source_kind"], library_item_id=job.get("library_item_id"), retry_of=job_id,
            retry_count=int(job.get("retry_count") or 0) + 1,
            analysis_goal=job.get("analysis_goal", ""),
        )
        if job.get("run_dir"):
            retried = self.db.update_job(retried["id"], run_dir=job["run_dir"])
        if job.get("library_item_id"):
            self.db.update_library_item(job["library_item_id"], analysis_status="queued")
        await self.enqueue(retried["id"])
        return retried
