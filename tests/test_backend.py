# -*- coding: utf-8 -*-
import asyncio
import json
from pathlib import Path

import httpx
import pytest

from app.db import Database
from app import cli
from app.jobs import JobManager
from app.jobs import _redact_error
from app.sources.titles_util import classify_title
from app.server import app


def test_database_recovers_running_jobs_and_keeps_report(tmp_path):
    db = Database(tmp_path / "mva.sqlite3")
    job = db.create_job("https://www.douyin.com/video/1", "https://www.douyin.com/video/1", "douyin")
    db.update_job(job["id"], status="running", phase="crawl", progress=20)
    assert db.recover_running_jobs() == 1
    assert db.get_job(job["id"])["status"] == "queued"

    run_dir = tmp_path / "douyin_test"
    run_dir.mkdir()
    report = run_dir / "report.html"
    manifest = run_dir / "manifest.json"
    report.write_text("<html lang='zh-CN'>报告</html>", encoding="utf-8")
    manifest.write_text(json.dumps({"meta": {"title": "测试"}}, ensure_ascii=False), encoding="utf-8")
    saved = db.upsert_report(job["id"], {"platform": "douyin", "source_url": job["source_url"], "title": "测试"}, report, manifest)
    assert saved["title"] == "测试"
    assert db.get_report(saved["id"])["job_id"] == job["id"]


def test_library_classification_and_error_redaction():
    category, confidence, reason = classify_title("商业管理中的底层认知与决策")
    assert category in {"cognition", "business"}
    assert confidence > 0
    assert reason
    assert "sessionid=<已隐藏>" in _redact_error("request sessionid=secret-value; failed")
    assert "secret-value" not in _redact_error("request sessionid=secret-value; failed")


def test_api_health_and_invalid_batch():
    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/v1/health")
            assert response.status_code == 200
            assert response.json()["status"] == "ok"
            response = await client.post("/api/v1/jobs", json={"urls": ["not-a-url"]})
            assert response.status_code == 422

    asyncio.run(run())


@pytest.mark.parametrize("cache_state", ["none", "ready", "incomplete"])
def test_run_pipeline_is_callable_without_cli(monkeypatch, tmp_path, cache_state):
    events = []
    video = tmp_path / "video.mp4"
    video.write_bytes(b"video")
    audio = tmp_path / "audio.wav"
    audio.write_bytes(b"audio")
    resume_dir = tmp_path / "failed_run"
    if cache_state != "none":
        (resume_dir / "crawl").mkdir(parents=True)
    if cache_state == "ready":
        (resume_dir / "audio.wav").write_bytes(b"cached audio")
    crawl_calls = []
    extract_calls = []

    monkeypatch.setattr(cli.links, "parse_input", lambda text: ("douyin", text, text))
    monkeypatch.setattr(cli.crawl, "cdp_enabled", lambda: False)
    monkeypatch.setattr(cli.crawl, "has_login_state", lambda platform: True)
    def run_crawler(*args, **kwargs):
        crawl_calls.append(args)
        return 0, tmp_path / "crawler.log"
    monkeypatch.setattr(cli.crawl, "run_crawler", run_crawler)
    monkeypatch.setattr(cli.crawl, "read_all_jsonl", lambda *args: ([{"id": "1"}], []))
    monkeypatch.setattr(cli.parse_meta, "pick_content_record", lambda records, platform: records[0])
    monkeypatch.setattr(cli.parse_meta, "parse_meta", lambda rec, platform: {
        "platform": platform, "title": "测试", "source_url": "https://www.douyin.com/video/1",
        "duration_sec": 10, "stats": {},
    })
    monkeypatch.setattr(cli.parse_meta, "extract_play_url", lambda rec, platform: None)
    monkeypatch.setattr(cli.parse_meta, "parse_comments", lambda records, platform: [])
    monkeypatch.setattr(cli.crawl, "find_media_files", lambda crawl_dir: (None if cache_state == "ready" else video, None))
    monkeypatch.setattr(cli.crawl, "fetch_cover", lambda *args: None)
    monkeypatch.setattr(cli, "probe_duration", lambda path: 10)
    def extract(video_path, dest):
        extract_calls.append(video_path)
        return audio
    monkeypatch.setattr(cli, "extract_audio", extract)
    class FakeZGCI:
        def __init__(self, *args):
            self.usage = {}

        def transcribe_adaptive(self, wav, duration, **kwargs):
            assert wav == (resume_dir / "audio.wav" if cache_state == "ready" else audio)
            return "[0:00] 测试", "full"

    monkeypatch.setattr(cli, "ZGCI", FakeZGCI)
    monkeypatch.setattr(cli.analyze_mod, "analyze", lambda *args: {
        "core_points": [], "structure": [], "quotes": [], "slides": [], "reusable": {},
    })
    monkeypatch.setattr(cli.render, "write_outputs", lambda meta, analysis, transcript, run_dir, models, source: {})
    monkeypatch.setattr(cli.render, "render_report", lambda *args: tmp_path / "report.html")

    result = cli.run_pipeline(
        "https://www.douyin.com/video/1", out_root=tmp_path, event=events.append,
        resume_run_dir=resume_dir if cache_state != "none" else None,
    )
    assert result["meta"]["title"] == "测试"
    assert result["run_dir"].parent == tmp_path
    assert any(event.get("phase") == "complete" for event in events)
    assert any(event.get("run_dir") == str(result["run_dir"]) for event in events)
    assert bool(crawl_calls) == (cache_state != "ready")
    assert bool(extract_calls) == (cache_state != "ready")
    if cache_state == "ready":
        assert result["run_dir"] == tmp_path / "测试"
        assert (result["run_dir"] / "audio.wav").read_bytes() == b"cached audio"


def test_pipeline_rejects_cache_outside_output(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.links, "parse_input", lambda text: ("douyin", text, text))
    with pytest.raises(ValueError, match="缓存目录"):
        cli.run_pipeline("https://www.douyin.com/video/1", out_root=tmp_path / "out", resume_run_dir=tmp_path)


def test_failed_job_retry_preserves_cache_and_failure_phase(monkeypatch, tmp_path):
    db = Database(tmp_path / "retry.sqlite3")
    manager = JobManager(db)
    run_dir = tmp_path / "failed_run"
    attempts = []

    def failing_pipeline(source_text, **kwargs):
        attempts.append(kwargs["resume_run_dir"])
        kwargs["event"]({"phase": "transcribe", "progress": 45, "run_dir": str(run_dir)})
        raise RuntimeError("语音转写连接失败")

    monkeypatch.setattr("app.jobs.run_pipeline", failing_pipeline)
    job = db.create_job("https://www.douyin.com/video/1", "https://www.douyin.com/video/1", "douyin")
    manager._run_job(job["id"])
    failed = db.get_job(job["id"])
    assert failed["status"] == "failed"
    assert failed["phase"] == "transcribe"
    assert failed["run_dir"] == str(run_dir)
    retried = asyncio.run(manager.retry(job["id"]))
    assert retried["run_dir"] == str(run_dir)
    manager._run_job(retried["id"])
    assert attempts == [None, run_dir]


def test_auto_retry_only_targets_transient_failures():
    assert JobManager._should_auto_retry({"retry_count": 0}, RuntimeError("LLM 输出无法解析为合法 JSON"))
    assert not JobManager._should_auto_retry({"retry_count": 2}, RuntimeError("连接超时"))
    assert not JobManager._should_auto_retry({"retry_count": 0}, RuntimeError("链接格式无效"))


def test_serial_job_worker_persists_report(monkeypatch, tmp_path):
    async def run():
        db = Database(tmp_path / "jobs.sqlite3")
        with db.connect() as conn:
            conn.execute("UPDATE wallet SET available=0 WHERE id='default'")
        manager = JobManager(db)

        def fake_pipeline(source_text, **kwargs):
            run_dir = tmp_path / "run"
            run_dir.mkdir(exist_ok=True)
            report = run_dir / "report.html"
            manifest = run_dir / "manifest.json"
            report.write_text("<html></html>", encoding="utf-8")
            manifest.write_text(json.dumps({"meta": {"title": "测试"}}, ensure_ascii=False), encoding="utf-8")
            kwargs["event"]({"phase": "metadata", "duration_sec": 3600, "progress": 25})
            kwargs["event"]({"phase": "complete", "progress": 100, "message": "完成"})
            return {
                "run_dir": run_dir,
                "report": report,
                "usage": {"total_tokens": 5000, "llm_calls": 1},
                "meta": {"platform": "douyin", "title": "测试", "source_url": source_text},
            }

        monkeypatch.setattr("app.jobs.run_pipeline", fake_pipeline)
        await manager.start()
        job = db.create_job("https://www.douyin.com/video/1", "https://www.douyin.com/video/1", "douyin")
        await manager.enqueue(job["id"])
        for _ in range(30):
            if db.get_job(job["id"])["status"] == "succeeded":
                break
            await asyncio.sleep(0.02)
        assert db.get_job(job["id"])["status"] == "succeeded"
        assert len(db.list_reports()) == 1
        assert db.get_wallet()["available"] == 0
        manifest = json.loads((tmp_path / "run" / "manifest.json").read_text())
        assert manifest["usage"]["total_tokens"] == 5000
        assert "billing" not in manifest
        await manager.stop()

    asyncio.run(run())


def test_self_media_category_and_group_do_not_overwrite_manual_group(tmp_path):
    db = Database(tmp_path / 'index.sqlite3')
    builtin = next(g for g in db.list_report_groups() if g['name'] == '自媒体')
    assert builtin['report_count'] == 0
    for title in ('自媒体创业', '内容创作干货', '短视频运营', '涨粉技巧'):
        assert classify_title(title)[0] == 'self_media'
    assert classify_title('商业管理')[0] == 'business'
    ids = []
    for index in range(2):
        job = db.create_job('链接', f'https://example.com/{index}', 'douyin')
        report = db.upsert_report(job['id'], {'title': '自媒体创业'}, tmp_path / f'{index}.html', tmp_path / f'{index}.json', category='business')
        ids.append(report['id'])
    manual = db.save_report_group('手动分组')
    db.move_reports([ids[1]], manual)
    assert db.auto_group_reports() == 1
    assert db.get_report(ids[0])['group_id'] == builtin['id']
    assert db.get_report(ids[1])['group_id'] == manual
    db.delete_reports([ids[0]])
    assert db.auto_group_reports() == 0
    assert next(g for g in db.list_report_groups() if g['id'] == builtin['id'])['report_count'] == 0
