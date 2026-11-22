# -*- coding: utf-8 -*-
"""单视频知识包：zip 结构、README 可执行性、字段完整性。"""
import io
import json
import zipfile
from pathlib import Path

from app.report_package import build_readme, build_report_package


def _fixture_run(tmp_path: Path) -> tuple[Path, dict, dict]:
    run = tmp_path / "run"
    run.mkdir()
    (run / "report.html").write_text("<html>report</html>", encoding="utf-8")
    (run / "summary.md").write_text("# 摘要", encoding="utf-8")
    (run / "mindmap.md").write_text("# 主题\n## 分支\n- 叶子", encoding="utf-8")
    (run / "transcript.txt").write_text(
        "标题\nhttps://example.com/v\n\n[0:00] 第一句原文\n[0:30] 第二句原文\n", encoding="utf-8")
    (run / "transcript.srt").write_text(
        "1\n00:00:00,000 --> 00:00:30,000\n第一句原文\n", encoding="utf-8")
    manifest = {
        "meta": {"title": "测试视频", "author": "作者", "platform": "douyin", "duration_sec": 90, "source_url": "https://example.com/v"},
        "analysis": {
            "one_liner": "一句话结论",
            "conclusion": "最终结论",
            "knowledge": {
                "core_thesis": "核心主张内容",
                "viewpoints": [{"title": "观点一", "claim": "观点内容", "evidence_ids": ["e1"]}],
                "evidence": [{"id": "e1", "time": "0:30", "quote": "第二句原文"}],
                "timeline": [{"start": "0:00", "end": "0:30", "title": "开场", "summary": "铺垫"}],
                "limitations": ["样本单一"],
            },
        },
        "models": {"llm": "glm", "asr": "qwen-asr"},
        "billing": {"llm_calls": 1, "llm_tokens": 1000, "asr_seconds": 90, "settled": 3.2},
    }
    report = {
        "title": "测试视频", "author": "作者", "platform": "douyin",
        "source_url": "https://example.com/v", "created_at": "2026-11-21", "category": "education",
    }
    return run, report, manifest


def test_package_contains_readme_first_and_expected_files(tmp_path):
    run, report, manifest = _fixture_run(tmp_path)
    filename, payload = build_report_package(report, run, manifest)
    assert filename.endswith("知识包.zip")
    archive = zipfile.ZipFile(io.BytesIO(payload))
    names = archive.namelist()
    assert names[0].endswith("/README.md"), "README 必须排在最前，解压第一眼能看到"
    for expected in ("report.html", "summary.md", "mindmap.md", "transcript.srt", "analysis.json"):
        assert any(name.endswith("/" + expected) for name in names), expected


def test_readme_carries_agent_instructions_and_provenance(tmp_path):
    run, report, manifest = _fixture_run(tmp_path)
    _, payload = build_report_package(report, run, manifest)
    archive = zipfile.ZipFile(io.BytesIO(payload))
    readme = archive.read(next(n for n in archive.namelist() if n.endswith("README.md"))).decode()
    # 给 Agent 的硬约束与提炼结构必须在
    assert "给 Agent 的使用说明" in readme
    assert "提炼为 Skill" in readme
    assert "适用场景" in readme and "方法步骤" in readme
    assert "不要把后两者说成作者原话" in readme
    # 来源与时间锚点
    assert "https://example.com/v" in readme
    assert "`0:30`" in readme
    assert "时间锚点" in readme
    # 内容类型影响提炼建议
    assert "教育" in readme


def test_analysis_json_is_structured_entrypoint(tmp_path):
    run, report, manifest = _fixture_run(tmp_path)
    _, payload = build_report_package(report, run, manifest)
    archive = zipfile.ZipFile(io.BytesIO(payload))
    data = json.loads(archive.read(next(n for n in archive.namelist() if n.endswith("analysis.json"))))
    assert data["one_liner"] == "一句话结论"
    assert data["core_thesis"] == "核心主张内容"
    assert data["viewpoints"][0]["title"] == "观点一"
    assert data["evidence"][0]["time"] == "0:30"
    assert data["source"]["url"] == "https://example.com/v"


def test_missing_optional_files_are_skipped_not_faked(tmp_path):
    run, report, manifest = _fixture_run(tmp_path)
    (run / "mindmap.md").unlink()
    (run / "summary.md").unlink()
    _, payload = build_report_package(report, run, manifest)
    archive = zipfile.ZipFile(io.BytesIO(payload))
    names = archive.namelist()
    assert not any(n.endswith("mindmap.md") for n in names)
    readme = archive.read(next(n for n in names if n.endswith("README.md"))).decode()
    assert "mindmap.md" not in readme


def test_readme_without_knowledge_still_valid(tmp_path):
    run, report, _ = _fixture_run(tmp_path)
    manifest = {"meta": {"title": "空报告"}}
    readme = build_readme(report, manifest, {"analysis.json": "{}"}, [])
    assert "# 测试视频" in readme
    assert "给 Agent 的使用说明" in readme
