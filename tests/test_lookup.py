# -*- coding: utf-8 -*-
"""去重查询与报告列表的消耗额度：避免同一个视频被重复扣费。"""
import asyncio
import json
from pathlib import Path

import httpx

from app import server
from app.db import Database


def _seed(tmp_path: Path) -> tuple[Database, dict]:
    db = Database(tmp_path / "lookup.sqlite3")
    db.topup_credits(500, {"method": "test"})
    job = db.create_job("https://v/1", "https://v/1", "douyin")
    db.update_job(job["id"], credit_settled=12.5)
    run = tmp_path / "run"
    run.mkdir()
    report_path = run / "report.html"
    report_path.write_text("<html></html>", encoding="utf-8")
    manifest_path = run / "manifest.json"
    manifest_path.write_text(json.dumps({
        "meta": {"title": "测试视频", "duration_sec": 120},
        "analysis": {"one_liner": "一句话"},
    }, ensure_ascii=False), encoding="utf-8")
    db.upsert_report(
        job["id"],
        {"title": "测试视频", "platform": "douyin", "source_url": "https://v/1", "author": "作者"},
        report_path, manifest_path,
    )
    return db, job


def _client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test")


def test_lookup_hits_existing_report_with_spend(monkeypatch, tmp_path):
    db, job = _seed(tmp_path)
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "PROJECT_ROOT", tmp_path)

    async def run():
        async with _client() as client:
            return await client.get("/api/v1/reports/lookup", params={"url": "https://v/1"})

    payload = asyncio.run(run()).json()
    assert payload["found"] is True
    report = payload["report"]
    assert report["title"] == "测试视频"
    assert report["credit_settled"] == 12.5
    assert report["duration_sec"] == 120
    assert report["one_liner"] == "一句话"


def test_lookup_misses_unknown_url(monkeypatch, tmp_path):
    db, _ = _seed(tmp_path)
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "PROJECT_ROOT", tmp_path)

    async def run():
        async with _client() as client:
            return await client.get("/api/v1/reports/lookup", params={"url": "https://v/other"})

    payload = asyncio.run(run()).json()
    assert payload["found"] is False
    assert payload["report"] is None


def test_lookup_route_is_not_shadowed_by_report_id(monkeypatch, tmp_path):
    """lookup 必须注册在 /reports/{report_id} 之前，否则会被当成报告 ID。"""
    db, _ = _seed(tmp_path)
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "PROJECT_ROOT", tmp_path)

    async def run():
        async with _client() as client:
            return await client.get("/api/v1/reports/lookup", params={"url": "https://v/1"})

    response = asyncio.run(run())
    assert response.status_code == 200
    assert "found" in response.json()


def test_report_list_exposes_credit_settled(monkeypatch, tmp_path):
    db, _ = _seed(tmp_path)
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "PROJECT_ROOT", tmp_path)

    async def run():
        async with _client() as client:
            return await client.get("/api/v1/reports", params={"limit": 10})

    reports = asyncio.run(run()).json()["reports"]
    assert reports and reports[0]["credit_settled"] == 12.5


def test_deleted_report_is_not_reused(monkeypatch, tmp_path):
    db, _ = _seed(tmp_path)
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "PROJECT_ROOT", tmp_path)
    reports = db.list_reports(10)
    db.delete_reports([reports[0]["id"]])

    async def run():
        async with _client() as client:
            return await client.get("/api/v1/reports/lookup", params={"url": "https://v/1"})

    assert asyncio.run(run()).json()["found"] is False
