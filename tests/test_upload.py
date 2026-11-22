# -*- coding: utf-8 -*-
"""本地上传与字幕直通：入口、预估、额度冻结、字幕解析。"""
import asyncio

import httpx
import pytest

from app import server
from app.cli import parse_subtitle
from app.db import Database

SRT = """1
00:00:01,000 --> 00:00:03,500
第一句原文内容

2
00:02:00,000 --> 00:02:03,000
中间的一句话

3
00:05:00,000 --> 00:05:04,000
最后一句原文内容
"""


def test_parse_subtitle_turns_cues_into_time_anchors(tmp_path):
    path = tmp_path / "demo.srt"
    path.write_text(SRT, encoding="utf-8")
    transcript = parse_subtitle(path)
    lines = transcript.splitlines()
    assert lines[0] == "[0:01] 第一句原文内容"
    assert "[2:00] 中间的一句话" in lines
    assert lines[-1] == "[5:00] 最后一句原文内容"


def test_parse_subtitle_strips_markup_and_dedupes(tmp_path):
    path = tmp_path / "auto.vtt"
    path.write_text(
        "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v 说话人>重复的一句</v>\n\n"
        "00:00:02.000 --> 00:00:03.000\n重复的一句\n",
        encoding="utf-8",
    )
    transcript = parse_subtitle(path)
    assert transcript.count("重复的一句") == 1
    assert "<v" not in transcript


def test_upload_subtitle_creates_job_with_estimate(monkeypatch, tmp_path):
    db = Database(tmp_path / "upload.sqlite3")
    db.topup_credits(2000, {"method": "test"})
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "OUTPUT_DIR", tmp_path / "output")
    queued: list[str] = []

    async def enqueue(job_id):
        queued.append(job_id)

    monkeypatch.setattr(server.job_manager, "enqueue", enqueue)

    async def run():
        transport = httpx.ASGITransport(app=server.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/v1/uploads",
                files={"file": ("讲座字幕.srt", SRT.encode("utf-8"), "text/plain")},
                data={"analysis_goal": "整理要点"},
            )
            return response

    response = asyncio.run(run())
    assert response.status_code == 202, response.text
    payload = response.json()
    estimate = payload["estimate"]
    # 最后一条字幕在 5:00，时长应据此推算而不是落回默认 15 分钟
    assert 4.5 <= estimate["minutes"] <= 5.5
    assert estimate["freeze"] > 0
    job = db.get_job(payload["job"]["id"])
    assert job["source_kind"] == "upload"
    assert job["platform"] == "local"
    assert job["source_url"].startswith("local://")
    assert job["credit_frozen"] == pytest.approx(estimate["freeze"])
    assert job["credit_estimate"] == pytest.approx(estimate["credits"])
    assert queued == [job["id"]]


def test_upload_rejects_unknown_extension(monkeypatch, tmp_path):
    db = Database(tmp_path / "reject.sqlite3")
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "OUTPUT_DIR", tmp_path / "output")

    async def run():
        transport = httpx.ASGITransport(app=server.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post("/api/v1/uploads", files={"file": ("x.exe", b"MZ", "application/octet-stream")})

    assert asyncio.run(run()).status_code == 422


def test_upload_blocks_on_insufficient_credits(monkeypatch, tmp_path):
    db = Database(tmp_path / "poor.sqlite3")
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "OUTPUT_DIR", tmp_path / "output")
    # 把余额清空，模拟新账户刚好不够
    with db.connect() as conn:
        conn.execute("UPDATE wallet SET available=0 WHERE id='default'")

    async def run():
        transport = httpx.ASGITransport(app=server.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post("/api/v1/uploads", files={"file": ("a.srt", SRT.encode("utf-8"), "text/plain")})

    response = asyncio.run(run())
    assert response.status_code == 402
