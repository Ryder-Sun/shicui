# -*- coding: utf-8 -*-
"""Small SQLite repository for the local Media Video Analyzer service."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from .config import DATABASE_PATH
from .titles import clean_title


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json(value: Any) -> str:
    return json.dumps(value if value is not None else {}, ensure_ascii=False)


class Database:
    """Thread-safe, connection-per-operation SQLite repository.

    The API worker runs the pipeline in a background thread, while FastAPI
    handlers read the same database from the event loop.  Opening a short
    lived connection for each operation keeps both sides safe without adding a
    database dependency.
    """

    def __init__(self, path: Path = DATABASE_PATH):
        self.path = Path(path)
        self._init_lock = threading.Lock()
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def initialize(self) -> None:
        with self._init_lock, self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL DEFAULT 'video',
                    source_text TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    phase TEXT NOT NULL DEFAULT 'queued',
                    progress INTEGER NOT NULL DEFAULT 0,
                    run_dir TEXT,
                    error TEXT,
                    source_kind TEXT NOT NULL DEFAULT 'manual',
                    library_item_id TEXT,
                    retry_of TEXT,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    finished_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status, created_at);

                CREATE TABLE IF NOT EXISTS reports (
                    id TEXT PRIMARY KEY,
                    job_id TEXT UNIQUE NOT NULL,
                    run_dir TEXT NOT NULL,
                    report_path TEXT NOT NULL,
                    manifest_path TEXT NOT NULL,
                    title TEXT,
                    author TEXT,
                    platform TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    source_kind TEXT NOT NULL DEFAULT 'manual',
                    category TEXT,
                    category_confidence REAL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(job_id) REFERENCES jobs(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_reports_created ON reports(created_at DESC);

                CREATE TABLE IF NOT EXISTS library_items (
                    id TEXT PRIMARY KEY,
                    platform TEXT NOT NULL,
                    platform_item_id TEXT NOT NULL,
                    source_flags TEXT NOT NULL DEFAULT '[]',
                    url TEXT NOT NULL,
                    title TEXT,
                    author TEXT,
                    duration_sec REAL,
                    cover_url TEXT,
                    published_at TEXT,
                    category TEXT,
                    category_confidence REAL,
                    category_reason TEXT,
                    selected INTEGER NOT NULL DEFAULT 0,
                    analysis_status TEXT NOT NULL DEFAULT 'candidate',
                    report_id TEXT,
                    raw_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(platform, platform_item_id)
                );
                CREATE INDEX IF NOT EXISTS idx_library_category ON library_items(category, analysis_status);

                CREATE TABLE IF NOT EXISTS groups (
                    key TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    summary_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'empty',
                    source_report_ids TEXT NOT NULL DEFAULT '[]',
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute("CREATE TABLE IF NOT EXISTS report_groups (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE)")
            report_columns = {row[1] for row in conn.execute("PRAGMA table_info(reports)")}
            if "group_id" not in report_columns:
                conn.execute("ALTER TABLE reports ADD COLUMN group_id TEXT REFERENCES report_groups(id) ON DELETE SET NULL")
            if "deleted_at" not in report_columns:
                conn.execute("ALTER TABLE reports ADD COLUMN deleted_at TEXT")
            conn.execute("INSERT OR IGNORE INTO report_groups(id, name) VALUES (?, ?)", ("builtin-self-media", "自媒体"))
            columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
            if "retry_count" not in columns:
                conn.execute("ALTER TABLE jobs ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0")
            if "analysis_goal" not in columns:
                conn.execute("ALTER TABLE jobs ADD COLUMN analysis_goal TEXT NOT NULL DEFAULT ''")
            for key, name in (("education", "教育"), ("cognition", "认知"), ("business", "商业"), ("self_media", "自媒体"), ("other", "其他")):
                conn.execute(
                    "INSERT OR IGNORE INTO groups(key, name, updated_at) VALUES (?, ?, ?)",
                    (key, name, now_iso()),
                )

    @staticmethod
    def _row(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
        return dict(row) if row else None

    @staticmethod
    def _rows(rows: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
        return [dict(row) for row in rows]

    def create_job(
        self,
        source_text: str,
        source_url: str,
        platform: str,
        *,
        source_kind: str = "manual",
        library_item_id: Optional[str] = None,
        retry_of: Optional[str] = None,
        retry_count: int = 0,
        analysis_goal: str = "",
    ) -> dict[str, Any]:
        job_id = uuid.uuid4().hex
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO jobs
                (id, source_text, source_url, platform, source_kind, library_item_id,
                 retry_of, retry_count, created_at, updated_at, analysis_goal)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (job_id, source_text, source_url, platform, source_kind, library_item_id,
                 retry_of, max(0, int(retry_count or 0)), timestamp, timestamp, analysis_goal.strip()),
            )
        return self.get_job(job_id)  # type: ignore[return-value]

    def get_job(self, job_id: str) -> Optional[dict[str, Any]]:
        with self.connect() as conn:
            return self._row(conn.execute("SELECT * FROM jobs WHERE id = ? AND status != 'deleted'", (job_id,)).fetchone())

    def list_jobs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM jobs AS j
                   WHERE j.status != 'deleted'
                     AND NOT EXISTS (SELECT 1 FROM jobs AS child WHERE child.retry_of = j.id)
                   ORDER BY j.created_at DESC LIMIT ?""",
                (max(1, min(limit, 500)),)
            ).fetchall()
        return self._rows(rows)

    def queued_job_ids(self) -> list[str]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM jobs WHERE status = 'queued' ORDER BY created_at"
            ).fetchall()
        return [str(row["id"]) for row in rows]

    def recover_running_jobs(self) -> int:
        timestamp = now_iso()
        with self.connect() as conn:
            conn.execute("UPDATE jobs SET status='paused', cancel_requested=0, updated_at=? WHERE status='pausing'", (timestamp,))
            conn.execute("UPDATE jobs SET status='cancelled', cancel_requested=0, updated_at=? WHERE status='cancelling'", (timestamp,))
            cur = conn.execute(
                """UPDATE jobs SET status='queued', phase='queued', progress=0,
                   error='服务重启后重新排队', updated_at=?, cancel_requested=0
                   WHERE status = 'running'""",
                (timestamp,),
            )
        return cur.rowcount

    def update_job(self, job_id: str, **fields: Any) -> Optional[dict[str, Any]]:
        allowed = {
            "status", "phase", "progress", "run_dir", "error", "cancel_requested", "finished_at",
        }
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return self.get_job(job_id)
        updates["updated_at"] = now_iso()
        assignments = ", ".join(f"{key} = ?" for key in updates)
        values = list(updates.values()) + [job_id]
        with self.connect() as conn:
            conn.execute(f"UPDATE jobs SET {assignments} WHERE id = ? AND status != 'deleted'", values)
        return self.get_job(job_id)

    def claim_job(self, job_id: str) -> Optional[dict[str, Any]]:
        with self.connect() as conn:
            changed = conn.execute(
                "UPDATE jobs SET status='running', error=NULL, updated_at=? WHERE id=? AND status='queued'",
                (now_iso(), job_id),
            ).rowcount
        return self.get_job(job_id) if changed else None

    def cancel_job(self, job_id: str) -> Optional[dict[str, Any]]:
        job = self.get_job(job_id)
        if not job:
            return None
        if job["status"] == "queued":
            return self.update_job(job_id, status="cancelled", phase="cancelled", progress=0,
                                   finished_at=now_iso())
        if job["status"] == "running":
            return self.update_job(job_id, status="cancelling", cancel_requested=1)
        return job

    def upsert_report(self, job_id: str, meta: dict, report_path: Path, manifest_path: Path,
                      *, source_kind: Optional[str] = None, category: Optional[str] = None,
                      category_confidence: Optional[float] = None) -> dict[str, Any]:
        meta = {**meta, "title": clean_title(meta.get("title"))}
        job = self.get_job(job_id)
        if not job:
            raise KeyError(job_id)
        report_id = uuid.uuid4().hex
        timestamp = now_iso()
        with self.connect() as conn:
            existing = conn.execute("SELECT id FROM reports WHERE job_id = ?", (job_id,)).fetchone()
            if existing:
                report_id = str(existing["id"])
                conn.execute(
                    """UPDATE reports SET run_dir=?, report_path=?, manifest_path=?, title=?, author=?,
                       platform=?, source_url=?, source_kind=?, category=?, category_confidence=?, created_at=?, deleted_at=NULL
                       WHERE job_id=?""",
                    (str(Path(report_path).parent), str(report_path), str(manifest_path), meta.get("title"),
                     meta.get("author"), meta.get("platform", job["platform"]), meta.get("source_url", job["source_url"]),
                     source_kind or job["source_kind"], category, category_confidence, timestamp, job_id),
                )
            else:
                conn.execute(
                    """INSERT INTO reports
                    (id, job_id, run_dir, report_path, manifest_path, title, author, platform,
                     source_url, source_kind, category, category_confidence, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (report_id, job_id, str(Path(report_path).parent), str(report_path), str(manifest_path),
                     meta.get("title"), meta.get("author"), meta.get("platform", job["platform"]),
                     meta.get("source_url", job["source_url"]), source_kind or job["source_kind"], category,
                     category_confidence, timestamp),
                )
        return self.get_report(report_id)  # type: ignore[return-value]

    def get_report(self, report_id: str) -> Optional[dict[str, Any]]:
        with self.connect() as conn:
            return self._row(conn.execute("SELECT * FROM reports WHERE id = ? AND deleted_at IS NULL", (report_id,)).fetchone())

    def list_reports(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM reports WHERE deleted_at IS NULL ORDER BY created_at DESC, id DESC LIMIT ?", (max(1, min(limit, 500)),)
            ).fetchall()
        return self._rows(rows)

    def delete_reports(self, report_ids: list[str]) -> int:
        report_ids = list(dict.fromkeys(report_ids))
        timestamp = now_iso()
        with self.connect() as conn:
            for report_id in report_ids:
                if not conn.execute("UPDATE reports SET deleted_at=? WHERE id=? AND deleted_at IS NULL", (timestamp, report_id)).rowcount:
                    raise KeyError("报告不存在或已删除")
                conn.execute("UPDATE library_items SET report_id=NULL, analysis_status='candidate', updated_at=? WHERE report_id=?", (timestamp, report_id))
        return len(report_ids)

    def list_report_groups(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            return self._rows(conn.execute("SELECT g.id, g.name, COUNT(r.id) AS report_count FROM report_groups g LEFT JOIN reports r ON r.group_id=g.id AND r.deleted_at IS NULL GROUP BY g.id ORDER BY g.name").fetchall())

    def reports_in_group(self, group_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            return self._rows(conn.execute("SELECT * FROM reports WHERE group_id=? AND deleted_at IS NULL ORDER BY created_at, id", (group_id,)).fetchall())

    def save_report_group(self, name: str, group_id: Optional[str] = None) -> str:
        name = name.strip()
        if not name or len(name) > 50:
            raise ValueError("分组名称须为 1 至 50 个字符")
        with self.connect() as conn:
            if group_id:
                if not conn.execute("SELECT id FROM report_groups WHERE id=?", (group_id,)).fetchone():
                    raise KeyError("分组不存在")
                conn.execute("UPDATE report_groups SET name=? WHERE id=?", (name, group_id))
            else:
                group_id = uuid.uuid4().hex
                conn.execute("INSERT INTO report_groups(id, name) VALUES (?, ?)", (group_id, name))
        return group_id

    def delete_report_group(self, group_id: str) -> None:
        with self.connect() as conn:
            if not conn.execute("DELETE FROM report_groups WHERE id=?", (group_id,)).rowcount:
                raise KeyError("分组不存在")

    def move_reports(self, report_ids: list[str], group_id: Optional[str]) -> None:
        with self.connect() as conn:
            if group_id and not conn.execute("SELECT id FROM report_groups WHERE id=?", (group_id,)).fetchone():
                raise KeyError("分组不存在")
            for report_id in dict.fromkeys(report_ids):
                if not conn.execute("UPDATE reports SET group_id=? WHERE id=? AND deleted_at IS NULL", (group_id, report_id)).rowcount:
                    raise KeyError("报告不存在")

    def auto_group_reports(self) -> int:
        from .sources.titles_util import CATEGORY_NAMES, classify_title
        with self.connect() as conn:
            reports = conn.execute("SELECT id, title, category FROM reports WHERE group_id IS NULL AND deleted_at IS NULL").fetchall()
            for report in reports:
                detected = classify_title(report["title"])[0]
                category = report["category"] if report["category"] in CATEGORY_NAMES else detected
                if detected == "self_media":
                    category = "self_media"
                name = CATEGORY_NAMES[category]
                conn.execute("INSERT OR IGNORE INTO report_groups(id, name) VALUES (?, ?)", (uuid.uuid4().hex, name))
                group_id = conn.execute("SELECT id FROM report_groups WHERE name=?", (name,)).fetchone()[0]
                conn.execute("UPDATE reports SET group_id=? WHERE id=? AND deleted_at IS NULL", (group_id, report["id"]))
        return len(reports)

    def upsert_library_item(self, item: dict[str, Any]) -> dict[str, Any]:
        timestamp = now_iso()
        item_id = str(item.get("id") or uuid.uuid4().hex)
        values = (
            item_id, item.get("platform", "douyin"), str(item.get("platform_item_id") or item_id),
            _json(item.get("source_flags", [])), item.get("url", ""), item.get("title"), item.get("author"),
            item.get("duration_sec"), item.get("cover_url"), item.get("published_at"), item.get("category"),
            item.get("category_confidence"), item.get("category_reason"), int(bool(item.get("selected"))),
            item.get("analysis_status", "candidate"), item.get("report_id"), _json(item.get("raw_json", {})),
            timestamp, timestamp,
        )
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO library_items
                (id, platform, platform_item_id, source_flags, url, title, author, duration_sec,
                 cover_url, published_at, category, category_confidence, category_reason, selected,
                 analysis_status, report_id, raw_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(platform, platform_item_id) DO UPDATE SET
                  source_flags=excluded.source_flags, url=excluded.url, title=excluded.title,
                  author=excluded.author, duration_sec=excluded.duration_sec, cover_url=excluded.cover_url,
                  published_at=excluded.published_at, category=excluded.category,
                  category_confidence=excluded.category_confidence, category_reason=excluded.category_reason,
                  updated_at=excluded.updated_at""",
                values,
            )
            row = conn.execute(
                "SELECT * FROM library_items WHERE platform=? AND platform_item_id=?",
                (item.get("platform", "douyin"), str(item.get("platform_item_id") or item_id)),
            ).fetchone()
        return self._row(row)  # type: ignore[return-value]

    def list_library_items(self, *, category: Optional[str] = None, limit: int = 200) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if category:
                rows = conn.execute(
                    "SELECT * FROM library_items WHERE category=? ORDER BY updated_at DESC LIMIT ?",
                    (category, max(1, min(limit, 500))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM library_items ORDER BY updated_at DESC LIMIT ?",
                    (max(1, min(limit, 500)),),
                ).fetchall()
        return self._rows(rows)

    def update_library_item(self, item_id: str, **fields: Any) -> Optional[dict[str, Any]]:
        allowed = {"category", "category_confidence", "category_reason", "selected", "analysis_status", "report_id"}
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            with self.connect() as conn:
                return self._row(conn.execute("SELECT * FROM library_items WHERE id=?", (item_id,)).fetchone())
        updates["updated_at"] = now_iso()
        assignments = ", ".join(f"{key}=?" for key in updates)
        with self.connect() as conn:
            conn.execute(f"UPDATE library_items SET {assignments} WHERE id=?", (*updates.values(), item_id))
            return self._row(conn.execute("SELECT * FROM library_items WHERE id=?", (item_id,)).fetchone())

    def update_group(self, key: str, *, summary: dict, report_ids: list[str], status: str) -> dict[str, Any]:
        with self.connect() as conn:
            conn.execute(
                """UPDATE groups SET summary_json=?, source_report_ids=?, status=?, updated_at=? WHERE key=?""",
                (_json(summary), _json(report_ids), status, now_iso(), key),
            )
            row = conn.execute("SELECT * FROM groups WHERE key=?", (key,)).fetchone()
        return self._row(row)  # type: ignore[return-value]

    def list_groups(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM groups ORDER BY key").fetchall()
        return self._rows(rows)
