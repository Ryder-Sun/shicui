# -*- coding: utf-8 -*-
"""把视频转写整理成可复习、可追溯、可迁移的知识记录。"""
import json
import re
from datetime import datetime
from difflib import SequenceMatcher
from typing import List

from .config import PLATFORM_LABEL

SYSTEM_PROMPT = (
    "你是一名知识库编辑和论证审计员，服务一个希望把长视频沉淀为个人知识资产的人。"
    "你的任务是区分作者原话、视频中的证据、模型推导和待验证假设，帮助用户快速复习并迁移。"
    "不要使用自媒体运营、竞品对标或营销报告口吻。所有输出必须是合法 JSON，"
    "不带解释文字、markdown 代码块标记。"
)


def _meta_block(meta: dict) -> str:
    s = meta.get("stats") or {}
    return "\n".join([
        f"平台: {PLATFORM_LABEL.get(meta.get('platform'), meta.get('platform', ''))}",
        f"标题: {meta.get('title', '')}",
        f"作者: {meta.get('author', '')}",
        f"时长: {int(meta.get('duration_sec') or 0)}秒",
        f"数据: 赞{s.get('likes') or '-'} 评{s.get('comments') or '-'} "
        f"藏{s.get('collects') or '-'} 转发{s.get('shares') or '-'} 播放{s.get('views') or '-'}",
    ])


def _comments_block(comments: List[dict]) -> str:
    if not comments:
        return "(无评论数据)"
    lines = ["(观众反馈信号，只能说明观众反应，不能证明视频事实)"]
    for c in comments[:12]:
        lines.append(f"- [{c.get('likes', 0)}赞] {c.get('user', '')}: {c.get('text', '')[:80]}")
    return "\n".join(lines)


SCHEMA_DOC = """{
  "one_liner": "一句话本质, <=40字",
  "tags": ["3~6个主题标签"],
  "hook": "开头如何引出问题，若无则空字符串",
  "core_points": [{"title": "可验证的核心主张", "detail": "解释", "evidence": "证据概述", "implication": "对理解或行动的意义", "confidence": "高|中|低"}],
  "structure": [{"range": "0:00-1:30", "summary": "这一段讲了什么", "purpose": "引入|论证|案例|实操|总结", "start_sec": 0, "end_sec": 90}],
  "cases": ["视频真实提到的案例/数据，不能补造"],
  "quotes": [{"time": "m:ss", "text": "转写原文金句, 必须逐字来自转写稿"}],
  "conclusion": "作者明确落到什么结论",
  "mindmap_md": "以知识关系组织的 markdown 导图，至少15个节点，根下至少3个主分支，每个主分支至少2个子分支，叶子为3-12字短语",
  "slides": [{"title": "复习卡片标题", "bullets": ["主张", "证据", "推导或行动"]}],
  "reusable": {"hooks": [], "framings": [], "expressions": []},
  "knowledge": {
    "central_question": "视频试图解决的具体问题",
    "core_thesis": "作者最终主张",
    "viewpoints": [{"id": "v1", "title": "", "claim": "", "role": "前提|机制|结论|方法", "evidence_ids": ["e1"], "conditions": ["适用条件或边界"], "confidence": "高|中|低"}],
    "evidence": [{"id": "e1", "kind": "transcript|case|data|comment", "time": "m:ss", "quote": "不超过40字的转写原文", "source": "视频原述|热门评论|元数据", "supports": ["v1"], "verbatim": true}],
    "derivations": [{"id": "d1", "from": ["v1", "v2"], "claim": "A+B推出的中间结论", "reasoning": "逐步说明为什么能推出", "confidence": "中|低"}],
    "extensions": [{"id": "x1", "from_viewpoints": ["v1"], "from_derivations": ["d1"], "insight": "视频未明说、由其逻辑推出的新洞察", "derivation": "推导链", "application": "对个人知识库或行动的用法", "risk": "需验证的假设", "status": "模型推导|待验证假设", "confidence": "假设|中"}],
    "knowledge_cards": [{"id": "k1", "title": "", "question": "什么时候用？", "answer": "1-3句", "source_ids": ["e1"], "takeaway": "一句可记忆结论", "action": "下一步动作", "when_to_apply": "适用场景", "why_it_matters": "重要性", "tags": ["..."]}],
    "timeline": [{"start": "0:00", "end": "1:30", "start_sec": 0, "end_sec": 90, "title": "", "purpose": "引入|论证|案例|实操|总结", "viewpoint_ids": ["v1"], "summary": ""}],
    "graph": {"nodes": [{"id": "v1", "type": "viewpoint|evidence|case|derivation|extension|concept|card", "label": ""}], "edges": [{"source": "e1", "target": "v1", "relation": "支持|举例|推导|应用于", "evidence_ids": ["e1"]}]},
    "limitations": ["视频没有提供的关键数据、反例或适用边界"]
  }
}"""


def _final_requirements() -> str:
    return f"""硬约束:
1. core_points 4~8个；每个观点都要有 evidence 说明、适用条件和置信度。
2. structure/timeline 覆盖全片；若能判断时间，填写 start_sec/end_sec。
3. evidence 的 quote 必须逐字来自转写稿并带时间，最多40字；评论只能作为观众信号。
4. derivations 1~4条，必须明确从哪些观点组合推出什么，不把推导伪装成作者原话。
5. extensions 2~5条，必须是视频没有直接说出的模型推导，写清应用、风险和“模型推导/待验证假设”。
6. knowledge_cards 4~8张，服务复习和迁移，不写爆款、钩子或竞品分析。
7. graph 只引用已定义的 ID；mindmap_md 至少15个节点、至少3个主分支。
8. 对绝对化结论给出限制或待验证问题。只输出一个合法 JSON 对象，字段如下:
{SCHEMA_DOC}"""


def _goal_block(analysis_goal: str) -> str:
    goal = _norm_str(analysis_goal)
    if not goal:
        return ""
    return ("\n【用户学习目的】\n" + goal +
            "\n请围绕该目的组织摘要、观点的应用意义和知识卡片，给出视频支持的步骤与适用条件。"
            "目的只决定内容侧重，不能替代原文证据；视频未覆盖的需求请明确说明。\n")


def build_messages(meta: dict, transcript: str, comments: List[dict], analysis_goal: str = "") -> List[dict]:
    user = f"""请把下面的视频整理成一份个人知识库记录。

【元数据】
{_meta_block(meta)}

【转写稿】
{transcript}

【热门评论】
{_comments_block(comments)}

{_final_requirements()}"""
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user + _goal_block(analysis_goal)}]


def build_outline_messages(meta: dict, transcript: str, comments: List[dict], analysis_goal: str = "") -> List[dict]:
    user = f"""先只做大纲和证据锚点，不要写营销分析。根据元数据、转写和评论，输出一个 JSON 对象，包含 knowledge.central_question/core_thesis/viewpoints/evidence/timeline/graph/mindmap_md，以及旧字段 core_points/structure。观点先写候选主张，证据 quote 必须逐字摘自转写并带时间；评论不能证明视频事实。mindmap 至少15个节点。

【元数据】\n{_meta_block(meta)}\n\n【转写稿】\n{transcript}\n\n【热门评论】\n{_comments_block(comments)}"""
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user + _goal_block(analysis_goal)}]


def build_expansion_messages(meta: dict, transcript: str, outline: dict, analysis_goal: str = "") -> List[dict]:
    user = f"""请根据转写稿和下面的大纲，补全一份完整的个人知识库记录。保留大纲中已有且有效的 ID。重点补齐 evidence、derivations（A+B→C）、extensions（视频未明说的新洞察）、knowledge_cards、limitations，并保留旧字段兼容。所有证据要能在转写中定位，推导必须明确标注。

【元数据】\n{_meta_block(meta)}\n\n【转写稿】\n{transcript}\n\n【大纲 JSON】\n{json.dumps(outline, ensure_ascii=False)}\n\n{_final_requirements()}"""
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user + _goal_block(analysis_goal)}]


def build_validation_messages(transcript: str, candidate: dict, analysis_goal: str = "") -> List[dict]:
    user = f"""你是最后一道证据校验。检查下面候选 JSON：每个 evidence.quote 是否逐字出现在转写稿；时间是否合理；观点、推导、扩展、卡片的 ID 是否有效；哪些结论只是作者口述，哪些是模型推导。输出修订后的完整 JSON，保留所有有效字段。找不到原文的证据不要编造，保留条目但将 support_status 设为 not_found、对应观点 confidence 降为低，并在 limitations 说明。不得新增转写之外的事实。

【转写稿】\n{transcript}\n\n【候选 JSON】\n{json.dumps(candidate, ensure_ascii=False)}\n\n{_final_requirements()}"""
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user + _goal_block(analysis_goal)}]


def _extract_json(text: str) -> dict:
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.MULTILINE).strip()
    if not t.startswith("{"):
        s, e = t.find("{"), t.rfind("}")
        if s == -1 or e <= s:
            raise ValueError("输出里找不到 JSON 对象")
        t = t[s:e + 1]
    return json.loads(t)


def _chat_json(zgci, messages: List[dict]) -> dict:
    content = zgci.chat(messages, temperature=0.2, max_tokens=32768)
    try:
        return _extract_json(content)
    except (ValueError, json.JSONDecodeError) as e:
        raise RuntimeError(f"LLM 输出无法解析为合法 JSON: {e}") from e


def _norm_str(v, default="") -> str:
    return v.strip() if isinstance(v, str) else default


def _norm_list(v) -> list:
    return v if isinstance(v, list) else []


def _norm_id(v, fallback: str) -> str:
    value = _norm_str(v, fallback)
    return re.sub(r"[^A-Za-z0-9_-]", "_", value)[:40] or fallback


def _norm_slides(v) -> List[dict]:
    out = []
    for s in _norm_list(v)[:14]:
        if not isinstance(s, dict):
            continue
        title = _norm_str(s.get("title"))
        bullets = [str(b).strip() for b in _norm_list(s.get("bullets")) if str(b).strip()]
        if title and bullets:
            out.append({"title": title, "bullets": bullets[:6]})
    return out


def _default_mindmap(meta: dict, points: List[dict]) -> str:
    lines = [f"# {meta.get('title', '视频') or '视频'}", "## 核心问题", "- 主题与目标", "- 关键概念"]
    for p in points:
        lines += [f"## {p.get('title', '')}", "- 主张", "- 证据", "- 适用边界"]
    lines += ["## 推导与行动", "- 新洞察", "- 下一步行动"]
    return "\n".join(lines)


def _time_parts(value: str):
    m = re.search(r"(\d+):(\d{2})", value or "")
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def _quote_supported(quote: str, transcript: str) -> bool:
    q = re.sub(r"\s+", "", quote)
    t = re.sub(r"\s+", "", transcript)
    if not q or q in t:
        return bool(q)
    width = max(len(q), 20)
    step = max(1, width // 3)
    return any(SequenceMatcher(None, q, t[i:i + width]).ratio() >= 0.88 for i in range(0, max(1, len(t) - width + 1), step))


def _norm_knowledge(raw: dict, meta: dict, old_points: List[dict], old_structure: List[dict], old_quotes: List[dict], transcript: str, thesis_fallback: str = "") -> dict:
    src = raw if isinstance(raw, dict) else {}
    vp = []
    for i, item in enumerate(_norm_list(src.get("viewpoints")), 1):
        if not isinstance(item, dict) or (not _norm_str(item.get("claim")) and not _norm_str(item.get("title"))):
            continue
        vp.append({"id": _norm_id(item.get("id"), f"v{i}"), "title": _norm_str(item.get("title"), f"观点{i}"), "claim": _norm_str(item.get("claim"), _norm_str(item.get("detail"))), "role": _norm_str(item.get("role"), "观点"), "evidence_ids": [_norm_id(x, "") for x in _norm_list(item.get("evidence_ids")) if _norm_str(x)], "conditions": [str(x).strip() for x in _norm_list(item.get("conditions")) if str(x).strip()][:6], "confidence": _norm_str(item.get("confidence"), "低")})
    if not vp:
        vp = [{"id": f"v{i}", "title": p["title"], "claim": p["detail"], "role": "观点", "evidence_ids": [], "conditions": [], "confidence": "低"} for i, p in enumerate(old_points, 1)]
    vp_ids = {x["id"] for x in vp}

    evidence = []
    for i, item in enumerate(_norm_list(src.get("evidence")), 1):
        if not isinstance(item, dict) or not _norm_str(item.get("quote")):
            continue
        eid = _norm_id(item.get("id"), f"e{i}")
        evidence.append({"id": eid, "kind": _norm_str(item.get("kind"), "transcript"), "time": _norm_str(item.get("time")), "quote": _norm_str(item.get("quote"))[:240], "source": _norm_str(item.get("source"), "视频原述"), "supports": [_norm_id(x, "") for x in _norm_list(item.get("supports")) if _norm_str(x)], "verbatim": bool(item.get("verbatim", True)), "support_status": _norm_str(item.get("support_status"), "supported")})
    if not evidence:
        for i, q in enumerate(old_quotes, 1):
            evidence.append({"id": f"e{i}", "kind": "transcript", "time": q["time"], "quote": q["text"][:240], "source": "视频原述", "supports": [], "verbatim": True, "support_status": "supported"})
    evidence_ids = {x["id"] for x in evidence}
    for item in vp:
        item["evidence_ids"] = [x for x in item["evidence_ids"] if x in evidence_ids]
    for item in evidence:
        item["supports"] = [x for x in item["supports"] if x in vp_ids]
        if transcript and item["quote"] and not _quote_supported(item["quote"], transcript):
            item["support_status"] = "not_found"

    derivations = []
    for i, item in enumerate(_norm_list(src.get("derivations")), 1):
        if not isinstance(item, dict) or not _norm_str(item.get("claim")):
            continue
        derivations.append({"id": _norm_id(item.get("id"), f"d{i}"), "from": [_norm_id(x, "") for x in _norm_list(item.get("from")) if _norm_id(x, "") in vp_ids], "claim": _norm_str(item.get("claim")), "reasoning": _norm_str(item.get("reasoning")), "confidence": _norm_str(item.get("confidence"), "低")})
    derivation_ids = {x["id"] for x in derivations}
    extensions = []
    for i, item in enumerate(_norm_list(src.get("extensions")), 1):
        if not isinstance(item, dict) or not _norm_str(item.get("insight")):
            continue
        extensions.append({"id": _norm_id(item.get("id"), f"x{i}"), "from_viewpoints": [_norm_id(x, "") for x in _norm_list(item.get("from_viewpoints")) if _norm_id(x, "") in vp_ids], "from_derivations": [_norm_id(x, "") for x in _norm_list(item.get("from_derivations")) if _norm_id(x, "") in derivation_ids], "insight": _norm_str(item.get("insight")), "derivation": _norm_str(item.get("derivation")), "application": _norm_str(item.get("application")), "risk": _norm_str(item.get("risk"), "需验证"), "status": _norm_str(item.get("status"), "模型推导"), "confidence": _norm_str(item.get("confidence"), "假设")})
    extension_ids = {x["id"] for x in extensions}

    cards = []
    for i, item in enumerate(_norm_list(src.get("knowledge_cards")), 1):
        if not isinstance(item, dict) or not _norm_str(item.get("title")):
            continue
        cards.append({"id": _norm_id(item.get("id"), f"k{i}"), "title": _norm_str(item.get("title")), "question": _norm_str(item.get("question")), "answer": _norm_str(item.get("answer")), "source_ids": [_norm_id(x, "") for x in _norm_list(item.get("source_ids")) if _norm_id(x, "") in evidence_ids], "takeaway": _norm_str(item.get("takeaway")), "action": _norm_str(item.get("action")), "when_to_apply": _norm_str(item.get("when_to_apply")), "why_it_matters": _norm_str(item.get("why_it_matters")), "tags": [str(x) for x in _norm_list(item.get("tags")) if str(x).strip()][:6]})
    card_ids = {x["id"] for x in cards}

    timeline = []
    for i, item in enumerate(_norm_list(src.get("timeline")), 1):
        if not isinstance(item, dict) or (not _norm_str(item.get("summary")) and not _norm_str(item.get("title"))):
            continue
        start = _norm_str(item.get("start"), "0:00")
        end = _norm_str(item.get("end"), start)
        timeline.append({"start": start, "end": end, "start_sec": item.get("start_sec") if isinstance(item.get("start_sec"), (int, float)) else _time_parts(start), "end_sec": item.get("end_sec") if isinstance(item.get("end_sec"), (int, float)) else _time_parts(end), "title": _norm_str(item.get("title"), f"片段{i}"), "purpose": _norm_str(item.get("purpose"), "未知"), "viewpoint_ids": [_norm_id(x, "") for x in _norm_list(item.get("viewpoint_ids")) if _norm_id(x, "") in vp_ids], "summary": _norm_str(item.get("summary"))})
    if not timeline:
        for s in old_structure:
            bits = s["range"].split("-", 1)
            start, end = bits[0], bits[-1]
            timeline.append({"start": start, "end": end, "start_sec": _time_parts(start), "end_sec": _time_parts(end), "title": "内容片段", "purpose": "未知", "viewpoint_ids": [], "summary": s["summary"]})

    graph = src.get("graph") if isinstance(src.get("graph"), dict) else {}
    valid_nodes = vp_ids | evidence_ids | derivation_ids | extension_ids | card_ids
    nodes = [{"id": _norm_id(n.get("id"), ""), "type": _norm_str(n.get("type"), "concept"), "label": _norm_str(n.get("label"))} for n in _norm_list(graph.get("nodes")) if isinstance(n, dict) and _norm_id(n.get("id"), "") in valid_nodes and _norm_str(n.get("label"))]
    if not nodes:
        nodes = ([{"id": x["id"], "type": "viewpoint", "label": x["title"]} for x in vp]
                 + [{"id": x["id"], "type": "evidence", "label": x["quote"][:24]} for x in evidence]
                 + [{"id": x["id"], "type": "derivation", "label": x["claim"]} for x in derivations]
                 + [{"id": x["id"], "type": "extension", "label": x["insight"]} for x in extensions]
                 + [{"id": x["id"], "type": "card", "label": x["title"]} for x in cards])
    node_ids = {n["id"] for n in nodes}
    edges = [{"source": _norm_id(e.get("source"), ""), "target": _norm_id(e.get("target"), ""), "relation": _norm_str(e.get("relation"), "关联"), "evidence_ids": [_norm_id(x, "") for x in _norm_list(e.get("evidence_ids")) if _norm_id(x, "") in evidence_ids]} for e in _norm_list(graph.get("edges")) if isinstance(e, dict) and _norm_id(e.get("source"), "") in node_ids and _norm_id(e.get("target"), "") in node_ids]
    if not edges:
        edges = []
        for item in evidence:
            edges.extend({"source": item["id"], "target": target, "relation": "支持", "evidence_ids": [item["id"]]} for target in item["supports"] if target in node_ids)
        for item in derivations:
            edges.extend({"source": source, "target": item["id"], "relation": "组合推导", "evidence_ids": []} for source in item["from"] if source in node_ids)
        for item in extensions:
            sources = item["from_viewpoints"] + item["from_derivations"]
            edges.extend({"source": source, "target": item["id"], "relation": "产生", "evidence_ids": []} for source in sources if source in node_ids)
        for item in cards:
            edges.extend({"source": source, "target": item["id"], "relation": "复习卡片", "evidence_ids": [source]} for source in item["source_ids"] if source in node_ids)
    limitations = [str(x).strip() for x in _norm_list(src.get("limitations")) if str(x).strip()][:8]
    core_thesis = _norm_str(src.get("core_thesis"))
    if not core_thesis or core_thesis == _norm_str(meta.get("title")):
        core_thesis = thesis_fallback
    return {"central_question": _norm_str(src.get("central_question"), "这条视频试图解决什么问题？"), "core_thesis": core_thesis, "viewpoints": vp, "evidence": evidence, "derivations": derivations, "extensions": extensions, "knowledge_cards": cards, "timeline": timeline, "graph": {"nodes": nodes, "edges": edges}, "limitations": limitations}


def validate(raw: dict, meta: dict, transcript: str = "") -> dict:
    raw = raw.get("analysis") if isinstance(raw, dict) and isinstance(raw.get("analysis"), dict) else (raw if isinstance(raw, dict) else {})
    points = []
    for p in _norm_list(raw.get("core_points")):
        if isinstance(p, dict) and _norm_str(p.get("title")):
            points.append({"title": _norm_str(p.get("title")), "detail": _norm_str(p.get("detail")), "evidence": _norm_str(p.get("evidence")), "implication": _norm_str(p.get("implication")), "confidence": _norm_str(p.get("confidence"), "低")})
    quotes = [{"time": _norm_str(q.get("time"), "0:00"), "text": _norm_str(q.get("text"))} for q in _norm_list(raw.get("quotes")) if isinstance(q, dict) and _norm_str(q.get("text"))]
    structure = []
    for s in _norm_list(raw.get("structure")):
        if isinstance(s, dict) and _norm_str(s.get("summary")):
            structure.append({"range": _norm_str(s.get("range"), ""), "summary": _norm_str(s.get("summary")), "purpose": _norm_str(s.get("purpose"), "未知"), "start_sec": s.get("start_sec"), "end_sec": s.get("end_sec")})
    mindmap = _norm_str(raw.get("mindmap_md"))
    if not mindmap.startswith("#"):
        mindmap = _default_mindmap(meta, points)
    reusable_raw = raw.get("reusable") if isinstance(raw.get("reusable"), dict) else {}
    conclusion = _norm_str(raw.get("conclusion"))
    return {"one_liner": _norm_str(raw.get("one_liner")), "tags": [str(t) for t in _norm_list(raw.get("tags"))][:6], "hook": _norm_str(raw.get("hook")), "core_points": points, "structure": structure, "cases": [str(c) for c in _norm_list(raw.get("cases")) if str(c).strip()], "quotes": quotes, "conclusion": conclusion, "mindmap_md": mindmap, "slides": _norm_slides(raw.get("slides")), "reusable": {"hooks": [str(x) for x in _norm_list(reusable_raw.get("hooks"))][:5], "framings": [str(x) for x in _norm_list(reusable_raw.get("framings"))][:5], "expressions": [str(x) for x in _norm_list(reusable_raw.get("expressions"))][:5]}, "knowledge": _norm_knowledge(raw.get("knowledge"), meta, points, structure, quotes, transcript, conclusion or _norm_str(raw.get("one_liner")))}


def analyze(zgci, meta: dict, transcript: str, comments: List[dict], analysis_goal: str = "") -> dict:
    """三轮分析：大纲锚点、知识扩写、证据校验；失败时保留可用的上一步结果。"""
    drafts = []
    candidate = None
    try:
        candidate = _chat_json(zgci, build_outline_messages(meta, transcript, comments, analysis_goal))
        drafts.append({"stage": "outline", "created_at": datetime.now().isoformat(timespec="seconds"), "result": candidate})
    except Exception as e:
        drafts.append({"stage": "outline", "created_at": datetime.now().isoformat(timespec="seconds"), "error": str(e)[:300]})
    if candidate is not None:
        try:
            candidate = _chat_json(zgci, build_expansion_messages(meta, transcript, candidate, analysis_goal))
            drafts.append({"stage": "expansion", "created_at": datetime.now().isoformat(timespec="seconds"), "result": candidate})
        except Exception as e:
            drafts.append({"stage": "expansion", "created_at": datetime.now().isoformat(timespec="seconds"), "error": str(e)[:300]})
        try:
            candidate = _chat_json(zgci, build_validation_messages(transcript, candidate, analysis_goal))
            drafts.append({"stage": "validation", "created_at": datetime.now().isoformat(timespec="seconds"), "result": candidate})
        except Exception as e:
            drafts.append({"stage": "validation", "created_at": datetime.now().isoformat(timespec="seconds"), "error": str(e)[:300]})
    else:
        candidate = _chat_json(zgci, build_messages(meta, transcript, comments, analysis_goal))
        drafts.append({"stage": "single_pass_fallback", "created_at": datetime.now().isoformat(timespec="seconds"), "result": candidate})
    result = validate(candidate, meta, transcript)
    result["analysis_goal"] = _norm_str(analysis_goal)
    result["analysis_drafts"] = drafts
    return result
