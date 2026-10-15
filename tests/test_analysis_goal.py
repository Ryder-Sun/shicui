import asyncio
import json
import sqlite3
import sys

import pytest

from app import analyze, resume
from app.db import Database
from app.jobs import JobManager
from app.render import write_outputs


class FakeModel:
    def __init__(self, fail_outline=False):
        self.messages = []
        self.fail_outline = fail_outline

    def chat(self, messages, **kwargs):
        self.messages.append(messages)
        if self.fail_outline and len(self.messages) == 1:
            raise RuntimeError("模拟大纲失败")
        return json.dumps({"one_liner": "提炼步骤", "slides": []})


@pytest.mark.parametrize("fail_outline", [False, True])
def test_goal_reaches_every_analysis_stage_and_output(fail_outline, tmp_path):
    goal = "我是新手，整理能照做的步骤"
    model = FakeModel(fail_outline)
    result = analyze.analyze(model, {"title": "测试"}, "[0:00] 先收集资料", [], analysis_goal=goal)
    assert len(model.messages) == (2 if fail_outline else 3)
    for messages in model.messages:
        assert goal in messages[-1]["content"]
        assert "不能替代原文证据" in messages[-1]["content"]
    assert result["analysis_goal"] == goal
    write_outputs({"title": "测试"}, result, "[0:00] 先收集资料", tmp_path, {}, "链接")
    saved = json.loads((tmp_path / "manifest.json").read_text())
    assert saved["analysis"]["analysis_goal"] == goal
    default = analyze.analyze(FakeModel(), {}, "[0:00] 原文", [])
    assert default["analysis_goal"] == ""


def test_existing_database_gets_goal_column_and_retry_preserves_it(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite3"
    db = Database(path)
    old = db.create_job("旧链接", "https://example.com/old", "douyin")
    with sqlite3.connect(path) as conn:
        conn.execute("ALTER TABLE jobs DROP COLUMN analysis_goal")
    db = Database(path)
    assert db.get_job(old["id"])["analysis_goal"] == ""
    goal = "准备团队分享"
    job = db.create_job("链接", "https://example.com/video", "douyin", analysis_goal=goal)
    received = []

    def failing_pipeline(source, **kwargs):
        received.append(kwargs["analysis_goal"])
        raise RuntimeError("模拟任务失败")

    monkeypatch.setattr("app.jobs.run_pipeline", failing_pipeline)
    manager = JobManager(db)
    manager._run_job(job["id"])
    retried = asyncio.run(manager.retry(job["id"]))
    assert retried["analysis_goal"] == goal
    manager._run_job(retried["id"])
    assert received == [goal, goal]


@pytest.mark.parametrize("goal", ["整理适用条件", ""])
def test_resume_reanalysis_preserves_original_goal(tmp_path, monkeypatch, goal):
    meta = {"platform": "douyin", "title": "测试", "duration_sec": 10}
    analysis = {"slides": []}
    if goal:
        analysis["analysis_goal"] = goal
    (tmp_path / "manifest.json").write_text(json.dumps({"meta": meta, "analysis": analysis}))
    (tmp_path / "transcript.txt").write_text("[0:00] 原文")
    (tmp_path / "crawl").mkdir()
    monkeypatch.setattr(sys, "argv", ["resume", str(tmp_path), "--reanalyze"])
    monkeypatch.setattr(resume.crawl, "read_all_jsonl", lambda *args: ([], []))
    monkeypatch.setattr(resume.parse_meta, "pick_content_record", lambda *args: None)
    monkeypatch.setattr(resume.parse_meta, "parse_comments", lambda *args: [])
    monkeypatch.setattr(resume, "ZGCI", lambda *args: object())
    monkeypatch.setattr(resume, "zgci_api_key", lambda: "模拟密钥")

    def fake_analyze(*args, **kwargs):
        assert kwargs["analysis_goal"] == goal
        return {"slides": [], "analysis_goal": goal}

    monkeypatch.setattr(resume.analyze_mod, "analyze", fake_analyze)
    monkeypatch.setattr(resume.render, "render_report", lambda *args: tmp_path / "report.html")
    monkeypatch.setattr(resume, "export_pptx", lambda *args: None)
    resume.main()
    saved = json.loads((tmp_path / "manifest.json").read_text())
    assert saved["analysis"]["analysis_goal"] == goal


def test_missing_evidence_time_does_not_claim_video_start():
    result = analyze.validate({"knowledge": {"evidence": [{"id": "e1", "quote": "原文"}]}}, {}, "[1:30] 原文")
    assert result["knowledge"]["evidence"][0]["time"] == ""
