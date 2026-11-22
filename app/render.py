# -*- coding: utf-8 -*-
"""单文件离线知识报告与 Markdown 产出物渲染。"""
import html as _html
import json
import re
import base64
import mimetypes
import unicodedata
from pathlib import Path
from typing import List

from .config import PLATFORM_LABEL
from .titles import clean_title

REPORT_TEMPLATE = Path(__file__).with_name("templates") / "report.html"



def _e(value) -> str:
    return _html.escape(str(value if value is not None else ""))




def _cover_html(path) -> str:
    """Embed the cover so the report stays usable when opened offline."""
    if not path:
        return ""
    try:
        raw = Path(path).read_bytes()
    except (OSError, TypeError):
        return ""
    mime = mimetypes.guess_type(str(path))[0] or "image/jpeg"
    return f'<img src="data:{mime};base64,{base64.b64encode(raw).decode("ascii")}" alt="视频封面">'


def _video_html(meta: dict, cover_path, run_dir=None) -> str:
    """Render the source as a playable media element when a source URL exists."""
    source_url = str(meta.get("source_url") or "")
    poster = ""
    cover = _cover_html(cover_path)
    cover_html = ""
    if cover:
        match = re.search(r'src="([^"]+)"', cover)
        if match:
            poster = f' poster="{_e(match.group(1))}"'
            cover_html = cover.replace("<img ", '<img class="video-poster" ', 1)
    local_src = ""
    if run_dir:
        try:
            media_files = [path for path in Path(run_dir).rglob("video*") if path.is_file() and path.suffix.lower() in {".mp4", ".webm", ".mov", ".m4v"}]
            media_files.sort(key=lambda path: path.name)
            if media_files:
                local_src = media_files[0].relative_to(Path(run_dir)).as_posix()
        except (OSError, ValueError, TypeError):
            local_src = ""
    playable_src = local_src or source_url
    src = f' src="{_e(playable_src)}"' if playable_src.startswith(("https://", "http://")) or local_src else ""
    if not src:
        # 纯字幕导入没有可播放媒体：给出说明而不是一个空的黑框
        return ('<div class="video-stage is-failed">'
                '<p class="no-media-hint">本次导入不含视频或音频，'
                '可以直接阅读下方的章节、观点与原文。</p></div>')
    return f'<div class="video-stage">{cover_html}<video class="source-video" controls playsinline preload="metadata"{poster}{src} aria-label="原视频播放器"></video></div>'



def _time_sec(value: str):
    match = re.search(r"(?<!\d)(?:(\d+):)?(\d+):(\d{2})(?!\d)", str(value or ""))
    if not match:
        return None
    return int(match.group(1) or 0) * 3600 + int(match.group(2)) * 60 + int(match.group(3))


def _time_anchor(value: str, available=None) -> str:
    sec = _time_sec(value)
    return f"#ts-{sec}" if sec is not None and (available is None or sec in available) else "#transcript"



def _one_sentence(text: str, max_len: int = 58) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if not text:
        return ""
    parts = re.split(r"[。！？；]", text, maxsplit=1)
    text = parts[0].strip()
    if len(text) > max_len:
        text = text[:max_len].rstrip("，、：； ") + "…"
    return text


def _ensure_analysis(meta, analysis, transcript):
    """把旧 manifest 投影到新知识字段，并保留未知字段。"""
    from .analyze import validate
    drafts = analysis.get("analysis_drafts", []) if isinstance(analysis, dict) else []
    normalized = validate(analysis or {}, meta, transcript)
    if isinstance(analysis, dict):
        for key, value in analysis.items():
            if key not in normalized:
                normalized[key] = value
    normalized["analysis_drafts"] = drafts
    return normalized


def _fmt_time(sec) -> str:
    """秒 → 0:00 / 1:02:03。"""
    if sec is None:
        return ""
    sec = int(sec)
    hours, minutes, seconds = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def _section(index: str, title: str, body: str, note: str = "") -> str:
    """统一的章节壳：标题 + 右侧注记 + 正文。"""
    if not body.strip():
        return ""
    note_html = f'<span class="section-note">{_e(note)}</span>' if note else ""
    return (f'<section id="{_e(index)}"><div class="section-head">'
            f'<h2>{_e(title)}</h2>{note_html}</div>{body}</section>')


def _summary_html(analysis: dict, knowledge: dict) -> str:
    one_liner = analysis.get("one_liner") or knowledge.get("core_thesis") or ""
    thesis = knowledge.get("core_thesis") or analysis.get("conclusion") or ""
    viewpoints = knowledge.get("viewpoints") or analysis.get("core_points") or []
    insights = []
    for item in viewpoints[:4]:
        claim = str(item.get("claim") or item.get("detail") or "").strip()
        if claim and claim not in insights:
            insights.append(claim)
    body = f'<p class="lede">{_e(one_liner)}</p>'
    if insights:
        items = "".join(f'<li>{_e(item)}</li>' for item in insights)
        body += f'<div class="takeaways"><h3>可带走的洞察</h3><ol>{items}</ol></div>'
    tags = "".join(f'<span class="tag">{_e(tag)}</span>' for tag in analysis.get("tags", []))
    if tags:
        body += f'<div class="tags">{tags}</div>'
    goal = analysis.get("analysis_goal")
    return _section("summary", "核心概括", body, note=f"阅读目标：{goal}" if goal else "")


def _knowledge_parts(knowledge: dict):
    evidence = knowledge.get("evidence") or []
    by_id = {item.get("id"): item for item in evidence}
    viewpoints = knowledge.get("viewpoints") or []
    return viewpoints, by_id


def _quote_key(text: str) -> str:
    return "".join(char for char in str(text or "") if not char.isspace() and not unicodedata.category(char).startswith("P"))


def _transcript_segments(transcript: str) -> list:
    segments, used = [], set()
    for line in (transcript or "").splitlines():
        line = line.strip()
        if not line:
            continue
        match = re.match(r"^\[((?:\d+:)?\d+:\d{2})\]\s*(.*)", line)
        time = match.group(1) if match else ""
        sec = _time_sec(time)
        anchor = f"ts-{sec}" if sec is not None and sec not in used else f"source-{len(segments) + 1}"
        used.add(sec)
        segments.append({"id": anchor, "text": match.group(2) if match else line, "time": time, "sec": sec})
    return segments


def _evidence_segment(evidence: dict, segments: list):
    quote = _quote_key(evidence.get("quote"))
    if not quote or evidence.get("kind") == "comment":
        return None, "原文未定位"
    matches = [segment for segment in segments if quote in _quote_key(segment["text"])]
    if len(matches) == 1:
        return matches[0], ""
    if len(matches) > 1:
        sec = _time_sec(evidence.get("time"))
        timed = [segment for segment in matches if sec is not None and segment["sec"] == sec]
        if len(timed) == 1:
            return timed[0], ""
        return None, "原文多处出现"
    return None, "原文未定位"


def _evidence_sentence(evidence: dict, sentences: list):
    """把引文定位到句级（比 30 秒块更准）。

    整段引文落在单句内才算命中；跨句引用退回块级定位，避免给出错误的时间点。
    """
    quote = _quote_key(evidence.get("quote"))
    if not quote or evidence.get("kind") == "comment":
        return None, "原文未定位"
    matches = [row for row in sentences if row.get("sec") is not None and quote in _quote_key(row["text"])]
    if len(matches) == 1:
        return matches[0], ""
    if len(matches) > 1:
        sec = _time_sec(evidence.get("time"))
        timed = [row for row in matches if sec is not None and abs(row["sec"] - sec) < 30]
        if len(timed) >= 1:
            return timed[0], ""
        return None, "原文多处出现"
    return None, ""  # 交回块级定位


def _points_html(knowledge: dict, legacy_points: list, segments=None, sentences=None) -> str:
    viewpoints, evidence_by_id = _knowledge_parts(knowledge)
    if not viewpoints:
        viewpoints = [{"title": item.get("title"), "claim": item.get("detail"), "evidence_ids": []} for item in legacy_points]
    rows = []
    for index, item in enumerate(viewpoints, 1):
        proofs = []
        first_seek = None
        for evidence_id in item.get("evidence_ids", [])[:2]:
            evidence = evidence_by_id.get(evidence_id)
            if not evidence:
                continue
            quote = _e(evidence.get("quote"))
            # 先试句级定位（更准），落不到单句再退回块级
            hit, status = _evidence_sentence(evidence, sentences or [])
            if hit is None and status == "":
                hit, status = _evidence_segment(evidence, segments or [])
            if hit is not None and hit.get("sec") is not None:
                if first_seek is None:
                    first_seek = hit["sec"]
                at = _fmt_time(hit["sec"])
                proofs.append(
                    f'<button type="button" class="proof" data-seek="{hit["sec"]}"'
                    f' aria-label="播放到 {_e(at)} 核对原文">'
                    f'<span class="proof-mark">原文 · {_e(at)}</span>'
                    f'<span class="proof-quote">{quote}</span></button>'
                )
            elif hit is not None:
                # 匹配到了原文，但该段没有时间戳：可读不可跳，诚实标注
                proofs.append(
                    f'<div class="proof is-orphan">'
                    f'<span class="proof-mark muted">原文 · 无时间戳</span>'
                    f'<span class="proof-quote">{quote}</span></div>'
                )
            else:
                proofs.append(
                    f'<div class="proof is-orphan">'
                    f'<span class="proof-mark muted">{_e(status)}</span>'
                    f'<span class="proof-quote">{quote}</span></div>'
                )
        proof_html = "".join(proofs)
        jump = (f'<button type="button" class="jump" data-seek="{first_seek}">'
                f'{_e(_fmt_time(first_seek))} 播放</button>') if first_seek is not None else ""
        rows.append(
            f'<article class="claim">'
            f'<div class="claim-head"><span class="claim-no">{index:02d}</span>'
            f'<h3>{_e(item.get("title") or "核心观点")}</h3>{jump}</div>'
            f'<p class="claim-text">{_e(item.get("claim"))}</p>'
            f'{proof_html}</article>'
        )
    return _section("points", "核心观点", '<div class="claims">' + "".join(rows) + '</div>',
                    note="点引文可跳到对应画面")


def _chapter_items(knowledge: dict, structure: list) -> list:
    """把时间轴整理成可点击章节：{sec, time, title, summary}。"""
    items = knowledge.get("timeline") or structure
    rows = []
    for item in items:
        summary = str(item.get("summary") or "")
        start = item.get("start") or item.get("range") or ""
        title = item.get("title") or item.get("purpose") or ""
        if title in ("未知", "内容片段") or re.fullmatch(r"片段\d+", title):
            title = ""
        if not summary and not title:
            continue
        sec = _time_sec(start)
        rows.append({
            "sec": sec,
            "time": start,
            "title": title or _one_sentence(summary, 22),
            "summary": summary,
        })
    return rows


def _chapters_html(knowledge: dict, structure: list) -> str:
    rows = []
    for index, item in enumerate(_chapter_items(knowledge, structure), 1):
        seek = f' data-seek="{item["sec"]}"' if item["sec"] is not None else ""
        rows.append(
            f'<button type="button" class="chapter" id="ch-{index}"{seek}>'
            f'<span class="chapter-no">{index:02d}</span>'
            f'<span class="chapter-time">{_e(item["time"])}</span>'
            f'<span class="chapter-body"><strong>{_e(item["title"])}</strong>'
            f'<span class="chapter-sum">{_e(item["summary"])}</span></span>'
            f'</button>'
        )
    if not rows:
        return ""
    return _section("chapters", "章节大纲", '<div class="chapters">' + "".join(rows) + '</div>',
                    note="点任一章跳到该段")


def _side_toc_html(knowledge: dict, structure: list) -> str:
    """左栏的紧凑章节目录：既填满侧栏，也提供快速定位。"""
    items = _chapter_items(knowledge, structure)
    if not items:
        return ""
    rows = []
    for index, item in enumerate(items, 1):
        seek = f' data-seek="{item["sec"]}"' if item["sec"] is not None else ""
        rows.append(
            f'<button type="button" class="toc-item" data-toc="{index}"{seek}>'
            f'<span class="toc-time">{_e(item["time"])}</span>'
            f'<span class="toc-title">{_e(item["title"])}</span></button>'
        )
    return (f'<nav class="side-toc" aria-label="章节快速定位"><span class="toc-label">章节 · {len(items)}</span>'
            + "".join(rows) + '</nav>')


def _progress_html(knowledge: dict, structure: list, duration) -> str:
    """顶部章节进度条：按时间比例分段，点击跳转。"""
    items = _chapter_items(knowledge, structure)
    if not items or not duration:
        return ""
    total = float(duration) or 0
    if total <= 0:
        return ""
    bars = []
    for index, item in enumerate(items):
        sec = item["sec"] or 0
        nxt = items[index + 1]["sec"] if index + 1 < len(items) else total
        width = max(1.0, (float(nxt or total) - sec) / total * 100)
        bars.append(
            f'<button type="button" class="prog-seg" data-seek="{sec}" style="flex:{width:.3f}"'
            f' title="{_e(item["time"])} {_e(item["title"])}" aria-label="跳到 {_e(item["time"])} {_e(item["title"])}"></button>'
        )
    return f'<div class="progress-bar" role="group" aria-label="章节进度">{"".join(bars)}</div>'


def _structured_html(analysis: dict, knowledge: dict) -> str:
    one_liner = str(analysis.get("one_liner") or "").strip()
    values = [("主张", knowledge.get("core_thesis")), ("结论", analysis.get("conclusion"))]
    blocks = []
    for label, value in values:
        if not value:
            continue
        value = re.sub(r"^作者最终落点\s*[:：]\s*", "", str(value)).strip()
        if not value or value == one_liner:
            continue  # 与核心概括重复，不再罗列一遍
        blocks.append(f'<div><h3>{label}</h3><p>{_e(value)}</p></div>')
    return _section("structured", "结构化摘要", '<div class="structured">' + "".join(blocks) + '</div>' if blocks else "")





def _parse_mindmap(md_text: str):
    root = {"text": "知识地图", "depth": 0, "children": []}
    stack = [(-1, root)]
    heading_depth = 0
    for raw_line in (md_text or "").splitlines():
        line = raw_line.strip()
        heading = re.match(r"^(#{1,6})\s+(.*)", line)
        bullet = re.match(r"^[-*+]\s+(.*)", line)
        if heading:
            depth = len(heading.group(1)) - 1
            heading_depth = depth
            text = heading.group(2).strip()
        elif bullet:
            indent = len(raw_line.expandtabs(2)) - len(raw_line.expandtabs(2).lstrip())
            depth = heading_depth + 1 + indent // 2
            text = bullet.group(1).strip()
        else:
            continue
        # Strip outline numbering for display; retain numbers within the content.
        text = re.sub(r"^(?:[一二三四五六七八九十百]+、|\d+、|\d+\.\s+)", "", text).strip()
        while len(stack) > 1 and stack[-1][0] >= depth:
            stack.pop()
        node = {"text": text, "depth": depth, "children": []}
        stack[-1][1]["children"].append(node)
        stack.append((depth, node))
    if len(root["children"]) == 1:
        root = root["children"][0]
    return root if root["children"] else None


def _svg_wrap(text: str, max_chars: int = 13):
    text = str(text or "")
    return [text[i:i + max_chars] for i in range(0, len(text), max_chars)] or [""]


def _mindmap_svg(root: dict) -> str:
    nodes, edges = [], []
    max_depth = [0]
    child_gap = 10

    def measure(node):
        node["lines"] = _svg_wrap(node.get("text"))
        node["box_h"] = 24 + 18 * len(node["lines"])
        children = node.get("children", [])
        children_height = sum(measure(child) for child in children) + max(0, len(children) - 1) * child_gap
        node["height"] = max(node["box_h"], children_height)
        return node["height"]

    def layout(node, depth, top):
        max_depth[0] = max(max_depth[0], depth)
        node["x"], node["y"], node["depth"] = 110 + depth * 250, top + node["height"] / 2, depth
        nodes.append(node)
        children = node.get("children", [])
        children_total = sum(child["height"] for child in children) + max(0, len(children) - 1) * child_gap
        cursor = top + (node["height"] - children_total) / 2
        for child in children:
            layout(child, depth + 1, cursor)
            edges.append((node, child))
            cursor += child["height"] + child_gap

    height = measure(root) + 32
    layout(root, 0, 16)
    width = (max_depth[0] + 1) * 250
    edge_html = []
    for parent, child in edges:
        start, end = parent["x"] + 90, child["x"] - 90
        mid = (start + end) / 2
        edge_html.append(f'<path class="mm-edge" d="M {start:.1f} {parent["y"]:.1f} C {mid:.1f} {parent["y"]:.1f}, {mid:.1f} {child["y"]:.1f}, {end:.1f} {child["y"]:.1f}"/>')
    node_html = []
    for node in nodes:
        lines, box_h = node["lines"], node["box_h"]
        x, y = node["x"] - 90, node["y"] - box_h / 2
        role = "root" if node["depth"] == 0 else "branch" if node["depth"] == 1 else "leaf"
        tspans = "".join(f'<tspan x="{node["x"]}" dy="{0 if index == 0 else 18}">{_e(line)}</tspan>' for index, line in enumerate(lines))
        node_html.append(f'<g class="mm-node {role}"><rect x="{x:.1f}" y="{y:.1f}" width="180" height="{box_h}" rx="4"/><text x="{node["x"]}" y="{node["y"] - (len(lines) - 1) * 9:.1f}" text-anchor="middle" dominant-baseline="middle">{tspans}</text></g>')
    return f'<svg class="mindmap-svg" style="min-width:{width}px" viewBox="0 0 {width} {height}" role="img" aria-label="视频内容思维导图">{"".join(edge_html)}{"".join(node_html)}</svg>'


def _mindmap_text(node: dict) -> str:
    lines = []
    def visit(item, depth):
        lines.append("  " * depth + "- " + str(item.get("text")))
        for child in item.get("children", []):
            visit(child, depth + 1)
    visit(node, 0)
    return "\n".join(lines)


def _mindmap_html(md_text: str) -> str:
    root = _parse_mindmap(md_text)
    if not root:
        return ""
    return (f'<div class="mindmap-shell">{_mindmap_svg(root)}<details class="mm-a11y">'
            f'<summary>展开文本结构</summary><pre>{_e(_mindmap_text(root))}</pre></details></div>'
            f'<p class="mindmap-hint">可横向拖动查看完整分支</p>')





_SENTENCE_END = "。！？；!?;…"


def _split_sentences(text: str, max_len: int = 120) -> list:
    """把 ASR 长块切成句子，过短的并入前句，过长的再按逗号切。"""
    text = str(text or "").strip()
    if not text:
        return []
    parts, buf = [], ""
    for char in text:
        buf += char
        if char in _SENTENCE_END:
            parts.append(buf.strip())
            buf = ""
    if buf.strip():
        parts.append(buf.strip())
    merged = []
    for part in parts:
        if merged and len(part) < 12:
            merged[-1] += part
        else:
            merged.append(part)
    # 单句过长时按逗号二次切分，保证每行可读
    out = []
    for part in merged:
        if len(part) <= max_len:
            out.append(part)
            continue
        chunk = ""
        for piece in re.split(r"(?<=[，、：,])", part):
            if len(chunk) + len(piece) > max_len and chunk:
                out.append(chunk.strip())
                chunk = piece
            else:
                chunk += piece
        if chunk.strip():
            out.append(chunk.strip())
    return [item for item in out if item]


def _transcript_sentences(transcript: str) -> list:
    """句级切分 + 块内按字数插值出句级时间，用于精确 seek。"""
    segments = _transcript_segments(transcript)
    rows = []
    for index, segment in enumerate(segments):
        start = segment.get("sec")
        raw = segment.get("text") or ""
        sentences = _split_sentences(raw)
        if not sentences:
            continue
        if start is None:
            for sentence in sentences:
                rows.append({"text": sentence, "sec": None, "time": "", "is_head": False})
            continue
        nxt = None
        if index + 1 < len(segments) and segments[index + 1].get("sec") is not None:
            nxt = segments[index + 1]["sec"]
        span = (nxt - start) if (nxt is not None and nxt > start) else 30
        total_chars = sum(len(item) for item in sentences) or 1
        cursor = 0
        for offset, sentence in enumerate(sentences):
            ratio = cursor / total_chars
            sec = int(start + ratio * span)
            rows.append({
                "text": sentence,
                "sec": sec,
                "time": _fmt_time(sec),
                "is_head": offset == 0,
            })
            cursor += len(sentence)
    return rows


def _transcript_html(transcript: str) -> str:
    if not transcript.strip():
        return ""
    rows = []
    for row in _transcript_sentences(transcript):
        seek = f' data-seek="{row["sec"]}"' if row["sec"] is not None else ""
        stamp = (f'<span class="ts">{_e(row["time"])}</span>' if row["is_head"]
                 else '<span class="ts ts-dot" aria-hidden="true">·</span>')
        rows.append(f'<button type="button" class="line"{seek}>{stamp}{_e(row["text"])}</button>')
    if not rows:
        return ""
    body = (f'<details class="transcript-wrap"><summary>展开全文 · 共 {len(rows)} 句</summary>'
            f'<div class="transcript">{"".join(rows)}</div></details>')
    return _section("transcript", "原文回查", body, note="点任一句跳到该处")


def render_report(meta, analysis, transcript, comments, cover_path, run_dir, models) -> Path:
    meta = {**meta, "title": clean_title(meta.get("title"))}
    analysis = _ensure_analysis(meta, analysis, transcript)
    knowledge = analysis.get("knowledge") or {}
    duration = meta.get("duration_sec")
    if duration:
        seconds = int(duration)
        dur_s = f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else f"{seconds // 60}:{seconds % 60:02d}"
    else:
        dur_s = "时长未记录"
    available = {_time_sec(match.group(1)) for match in re.finditer(r"^[ \t]*\[((?:\d+:)?\d+:\d{2})\]", transcript or "", re.M)}
    source_url = str(meta.get("source_url") or "")
    source_link = f'<a class="source-link" href="{_e(source_url)}" target="_blank" rel="noopener noreferrer">查看原视频 ↗</a>' if source_url.startswith(("https://", "http://")) else ""
    title = meta.get("title") or "无标题"
    display_title = title
    source_title = ""
    if len(title) > 100:
        display_title = _one_sentence(title, 80)
        source_title = f'<details class="source-title"><summary>完整视频标题</summary><p>{_e(title)}</p></details>'
    replacements = {
        "__TITLE__": _e(display_title),
        "__SOURCE_TITLE__": source_title,
        "__PLATFORM__": _e(PLATFORM_LABEL.get(meta.get("platform"), "视频")),
        "__AUTHOR__": _e(meta.get("author") or "作者未记录"),
        "__DATE__": _e(meta.get("create_time") or "发布时间未记录"),
        "__DURATION__": dur_s,
        "__SOURCE_LINK__": source_link,
        "__COVER__": _cover_html(cover_path),
        "__VIDEO__": _video_html(meta, cover_path, run_dir),
        "__PROGRESS__": _progress_html(knowledge, analysis.get("structure", []), duration),
        "__SIDE_TOC__": _side_toc_html(knowledge, analysis.get("structure", [])),
        "__SUMMARY_SECTION__": _summary_html(analysis, knowledge),
        "__STRUCTURED_SECTION__": _structured_html(analysis, knowledge),
        "__CHAPTERS_SECTION__": _chapters_html(knowledge, analysis.get("structure", [])),
        "__POINTS_SECTION__": _points_html(knowledge, analysis.get("core_points", []), _transcript_segments(transcript), _transcript_sentences(transcript)),
        "__MINDMAP_SECTION__": _section("mindmap", "思维导图", _mindmap_html(analysis.get("mindmap_md", ""))),
        "__TRANSCRIPT_SECTION__": _transcript_html(transcript),
        "__FOOTER_META__": _e(f"{PLATFORM_LABEL.get(meta.get('platform'), '视频')} · 由视萃生成 · 观点与原文均可回查"),
        "__REPORT_EXPORTS__": "",
    }
    # Substitute once so source text containing template tokens remains literal.
    html_out = re.sub("|".join(re.escape(key) for key in replacements), lambda match: replacements[match.group()], REPORT_TEMPLATE.read_text(encoding="utf-8"))
    out = Path(run_dir) / "report.html"
    out.write_text(html_out, encoding="utf-8")
    return out


# ---------------------------------------------------------------- Markdown 产出物


def _md_summary(meta, analysis) -> str:
    knowledge = analysis.get("knowledge") or {}
    lines = [f"# {meta.get('title', '')}", ""]
    if analysis.get("one_liner"):
        lines += [f"> **一句话:** {analysis['one_liner']}", ""]
    if knowledge.get("core_thesis"):
        lines += [f"**作者主张:** {knowledge['core_thesis']}", ""]
    if knowledge.get("viewpoints"):
        lines += ["## 核心主张", ""]
        lines += [f"- **{item.get('title', '')}**（{item.get('confidence', '未标注')}）：{item.get('claim', '')}" for item in knowledge["viewpoints"]]
        lines.append("")
    if knowledge.get("timeline"):
        lines += ["## 内容时间线", "", "| 时间 | 分段结论 |", "|---|---|"]
        lines += [f"| {item.get('start', '')} 至 {item.get('end', '')} | {_one_sentence(item.get('summary'))} |" for item in knowledge["timeline"]]
        lines.append("")
    if knowledge.get("derivations") or knowledge.get("extensions"):
        lines += ["## 推导洞察", ""]
        lines += [f"- **{item.get('claim', '')}**：{item.get('reasoning', '')}" for item in knowledge.get("derivations", [])]
        lines += [f"- **{item.get('insight', '')}**（{item.get('status', '模型推导')}）：{item.get('derivation', '')}" for item in knowledge.get("extensions", [])]
        lines.append("")
    if knowledge.get("limitations"):
        lines += ["## 边界与待验证", *[f"- {item}" for item in knowledge["limitations"]], ""]
    return "\n".join(lines)


def _slides_md(analysis) -> str:
    parts = ["---", "marp: true", "paginate: true", "---", "", f"# {analysis.get('one_liner') or '视频知识提纲'}", ""]
    for slide in analysis.get("slides", []):
        parts += ["---", f"## {slide['title']}", *[f"- {bullet}" for bullet in slide["bullets"]], ""]
    return "\n".join(parts)


def _srt(transcript: str) -> str:
    def ts(sec):
        return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d},000"
    marks = []
    for line in (transcript or "").splitlines():
        match = re.match(r"^\[(\d+):(\d{2})\]\s*(.*)", line.strip())
        if match:
            marks.append((int(match.group(1)) * 60 + int(match.group(2)), match.group(3)))
    blocks = []
    for index, (start, text) in enumerate(marks):
        end = marks[index + 1][0] if index + 1 < len(marks) else start + 30
        blocks.append(f"{index + 1}\n{ts(start)} --> {ts(end)}\n{text}\n")
    return "\n".join(blocks)


def write_outputs(meta, analysis, transcript, run_dir, models, source_text="") -> dict:
    meta = {**meta, "title": clean_title(meta.get("title"))}
    analysis = _ensure_analysis(meta, analysis, transcript)
    out_dir = Path(run_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {}
    summary_path = out_dir / "summary.md"
    summary_path.write_text(_md_summary(meta, analysis), encoding="utf-8")
    files["summary.md"] = summary_path
    mindmap_path = out_dir / "mindmap.md"
    mindmap_path.write_text(analysis.get("mindmap_md", ""), encoding="utf-8")
    files["mindmap.md"] = mindmap_path
    slides_path = out_dir / "slides.md"
    slides_path.write_text(_slides_md(analysis), encoding="utf-8")
    files["slides.md"] = slides_path
    transcript_path = out_dir / "transcript.txt"
    transcript_path.write_text(f"{meta.get('title', '')}\n{meta.get('source_url', '')}\n\n{transcript}", encoding="utf-8")
    files["transcript.txt"] = transcript_path
    if re.search(r"\[\d+:\d{2}\]", transcript or ""):
        srt_path = out_dir / "transcript.srt"
        srt_path.write_text(_srt(transcript), encoding="utf-8")
        files["transcript.srt"] = srt_path
    manifest_path = out_dir / "manifest.json"
    drafts = analysis.get("analysis_drafts", [])
    analysis_for_manifest = dict(analysis)
    analysis_for_manifest.pop("analysis_drafts", None)
    manifest = {}
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            manifest = {}
    manifest.update({"meta": meta, "analysis": analysis_for_manifest, "analysis_drafts": drafts, "models": models, "source_text": source_text})
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    files["manifest.json"] = manifest_path
    return files
