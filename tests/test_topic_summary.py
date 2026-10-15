import json

import pytest

from app import topic_summary as topic


@pytest.fixture
def sources():
    return [{"report": {"id": f"r{i}", "title": f"视频{i}", "source_url": f"https://example.com/{i}"},
             "analysis": {"one_liner": "通过练习学习", "core_points": [{"title": "重复练习"}]}}
            for i in (1, 2)]


@pytest.fixture
def model(monkeypatch):
    calls = []
    response = {"common_themes": [{"text": "练习方法", "source_ids": ["r1", "r2"]}],
                "consensus": [{"text": "需要练习", "source_ids": ["r1", "r2"]}],
                "differences": [], "actions": [{"text": "安排一次练习", "source_ids": ["r1"]}]}
    class FakeClient:
        def __init__(self, *args):
            pass
        def chat(self, messages, **kwargs):
            calls.append((messages, kwargs))
            return json.dumps(response, ensure_ascii=False)
    monkeypatch.setattr(topic, "ZGCI", FakeClient)
    monkeypatch.setattr(topic, "zgci_api_key", lambda: "test-key")
    return response, calls


def test_synthesis_keeps_real_sources_and_marks_inference(sources, model):
    result = topic.generate_topic_summary({"id": "g1", "name": "学习"}, sources)
    assert result["consensus"][0]["source_ids"] == ["r1", "r2"]
    assert result["consensus"][0]["kind"] == "模型综合"
    assert result["actions"][0]["kind"] == "模型建议"
    assert [s["report_id"] for s in result["sources"]] == ["r1", "r2"]
    assert "/api/v1/reports/r1/view" in result["markdown"]
    assert "https://example.com/2" in result["markdown"]
    assert "未支持明确分歧" in result["limitations"][0]
    assert len(model[1]) == 1
    assert model[1][0][1]["retries"] == 1


@pytest.mark.parametrize("count", [0, 1, 41])
def test_insufficient_or_oversize_group_does_not_call_model(count, sources, model):
    with pytest.raises(ValueError):
        topic.generate_topic_summary({"id": "g", "name": "学习"}, (sources * 21)[:count])
    assert not model[1]


def test_missing_analysis_is_explicit(sources, model):
    sources[1]["analysis"] = {}
    with pytest.raises(ValueError, match="缺少"):
        topic.generate_topic_summary({"id": "g", "name": "学习"}, sources)
    assert not model[1]


@pytest.mark.parametrize("refs", [["fabricated"], [], ["r1", "r1"], [{"id": "r1"}]])
def test_invalid_citations_rejected(sources, model, refs):
    model[0]["consensus"][0]["source_ids"] = refs
    with pytest.raises(topic.TopicSummaryError):
        topic.generate_topic_summary({"id": "g", "name": "学习"}, sources)


def test_bounded_input_preserves_every_source(sources, model):
    sources[0]["analysis"]["core_points"] = ["大" * 90000]
    result = topic.generate_topic_summary({"id": "g", "name": "学习"}, sources)
    payload = json.loads(model[1][0][0][1]["content"])
    assert len(payload["sources"]) == 2
    assert sum(len(s["analysis_excerpt"]) for s in payload["sources"]) <= 48000
    assert result["sources"][0]["input_truncated"] is True
    assert "截取" in result["limitations"][0]


def test_markdown_escapes_html_and_unsafe_links(sources, model):
    sources[0]["report"].update(title="<img src=x onerror=alert(1)>[标题]", source_url="javascript:alert(1)")
    model[0]["actions"][0]["text"] = "<script>alert(1)</script>"
    result = topic.generate_topic_summary({"id": "g", "name": "学习"}, sources)
    assert result["sources"][0]["source_url"] == ""
    assert "<script>" not in result["markdown"]
    assert "<img" not in result["markdown"]
    assert "javascript:" not in result["markdown"]


def test_empty_model_conclusions_rejected(sources, model):
    for key in model[0]:
        model[0][key] = []
    with pytest.raises(topic.TopicSummaryError, match="资料不足"):
        topic.generate_topic_summary({"id": "g", "name": "学习"}, sources)


def test_fenced_model_json_is_accepted(sources, model, monkeypatch):
    payload = "```json\n" + json.dumps(model[0], ensure_ascii=False) + "\n```"
    monkeypatch.setattr(topic.ZGCI, "chat", lambda *args, **kwargs: payload)
    result = topic.generate_topic_summary({"id": "g", "name": "学习"}, sources)
    assert result["consensus"][0]["source_ids"] == ["r1", "r2"]


@pytest.mark.parametrize("knowledge", [[], "错误格式", 3, False])
def test_malformed_knowledge_is_explicit(sources, model, knowledge):
    sources[0]["analysis"]["knowledge"] = knowledge
    with pytest.raises(ValueError, match="知识分析格式"):
        topic.generate_topic_summary({"id": "g", "name": "学习"}, sources)
    assert not model[1]
