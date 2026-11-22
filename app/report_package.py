# -*- coding: utf-8 -*-
"""单视频知识包：README + 报告 + 原文 + 结构化 JSON 打成 zip。

定位：这不是"给用户下载报告"，而是"给 Agent 的一份可执行说明书"。
README.md 描述包内有什么、Agent 该怎么读、怎么把方法论提炼成 skill，
让用户把 zip 丢给任意 Agent 就能复用，不需要额外解释。
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

_CATEGORY_LABEL = {
    "education": "教育",
    "cognition": "认知",
    "business": "商业",
    "self_media": "自媒体",
    "other": "其他",
}


def _safe_filename(value: str, fallback: str = "video-report") -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "-", str(value or "")).strip(" -.")
    name = re.sub(r"\s+", " ", name)
    return (name[:80] or fallback)


def _fmt_duration(seconds: Any) -> str:
    try:
        total = int(float(seconds or 0))
    except (TypeError, ValueError):
        return "未记录"
    if total <= 0:
        return "未记录"
    hours, minutes, secs = total // 3600, total % 3600 // 60, total % 60
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def _quote_key(text: str) -> str:
    import unicodedata
    return "".join(ch for ch in str(text or "") if not ch.isspace() and not unicodedata.category(ch).startswith("P"))


def _srt_segments(transcript: str) -> list[tuple[int, str]]:
    """从 [m:ss] 文本解析出 (秒, 内容) 列表，用于把引文校正到句级时间。"""
    rows: list[tuple[int, str]] = []
    for line in (transcript or "").splitlines():
        match = re.match(r"^\[(?:(\d+):)?(\d+):(\d{2})\]\s*(.*)$", line.strip())
        if not match:
            continue
        sec = int(match.group(1) or 0) * 3600 + int(match.group(2)) * 60 + int(match.group(3))
        rows.append((sec, match.group(4)))
    return rows


def _locate_quote(quote: str, segments: list[tuple[int, str]]) -> str:
    """把引文定位到最精确的时间点；定位不到返回空串。"""
    key = _quote_key(quote)
    if not key or not segments:
        return ""
    hits = [sec for sec, text in segments if key and key in _quote_key(text)]
    if len(hits) == 1:
        return _fmt_duration(hits[0])
    return ""


def _viewpoints_md(knowledge: dict, segments: list[tuple[int, str]] | None = None) -> list[str]:
    """把观点与证据整理成 Agent 最好用的紧凑格式。"""
    lines: list[str] = []
    evidence_by_id = {item.get("id"): item for item in (knowledge.get("evidence") or [])}
    for index, item in enumerate(knowledge.get("viewpoints") or [], 1):
        title = str(item.get("title") or f"观点 {index}").strip()
        claim = str(item.get("claim") or "").strip()
        lines.append(f"### {index}. {title}")
        if claim:
            lines.append(claim)
        proofs = []
        for evidence_id in (item.get("evidence_ids") or [])[:2]:
            evidence = evidence_by_id.get(evidence_id)
            if not evidence or not evidence.get("quote"):
                continue
            raw_quote = str(evidence.get("quote")).strip()
            # 优先用逐字稿校正出的句级时间，校验不到才回落到模型给出的时间
            at = _locate_quote(raw_quote, segments or []) or str(evidence.get("time") or "").strip()
            proofs.append(f"> `{at}` {raw_quote}" if at else f"> {raw_quote}")
        if proofs:
            lines.append("")
            lines.append("证据：")
            lines.extend(proofs)
        lines.append("")
    return lines


def build_readme(report: dict[str, Any], manifest: dict[str, Any], files: dict[str, str],
                 segments: list[tuple[int, str]] | None = None) -> str:
    """生成给 Agent 读的 README。"""
    meta = manifest.get("meta") or {}
    analysis = manifest.get("analysis") or {}
    knowledge = analysis.get("knowledge") or {}
    billing = manifest.get("billing") or {}
    title = report.get("title") or meta.get("title") or "未命名视频"
    category = _CATEGORY_LABEL.get(str(report.get("category") or ""), "未分类")
    one_liner = analysis.get("one_liner") or ""
    thesis = knowledge.get("core_thesis") or ""

    lines = [
        f"# {title}",
        "",
        "这是一份**单视频知识包**，由视萃（ShiCui）从视频内容生成。它同时面向人和 Agent：",
        "人打开 `report.html` 阅读，Agent 读本 README + `analysis.json` + `transcript.srt` 做推理与提炼。",
        "",
        "## 元信息",
        "",
        "| 字段 | 值 |",
        "| --- | --- |",
        f"| 标题 | {title} |",
        f"| 作者 | {report.get('author') or meta.get('author') or '未记录'} |",
        f"| 平台 | {meta.get('platform') or report.get('platform') or '未记录'} |",
        f"| 时长 | {_fmt_duration(meta.get('duration_sec'))} |",
        f"| 内容类型 | {category} |",
        f"| 来源链接 | {report.get('source_url') or meta.get('source_url') or '本地上传'} |",
        f"| 生成时间 | {report.get('created_at') or datetime.now().isoformat(timespec='seconds')} |",
        f"| 模型 | {(manifest.get('models') or {}).get('llm', '未记录')} / ASR {(manifest.get('models') or {}).get('asr', '未记录')} |",
        "",
    ]
    if one_liner:
        lines += ["## 一句话结论", "", one_liner, ""]
    if thesis:
        lines += ["## 核心主张", "", thesis, ""]

    lines += ["## 包内文件", "", "| 文件 | 内容 | 用法 |", "| --- | --- | --- |"]
    descriptors = {
        "report.html": ("可视化报告（离线可开，含原文跳转）", "给人读；也可解析其中的结构与原文锚点"),
        "summary.md": ("精炼摘要（结论/观点/时间线）", "需要快速了解主题时先读这个"),
        "analysis.json": ("结构化知识（观点+证据+时间轴+边界）", "**Agent 主入口**，字段化、带时间锚点"),
        "transcript.srt": ("带时间戳的逐字稿（SRT）", "核对原话、引用原文时用"),
        "transcript.txt": ("纯文本逐字稿", "全文检索、长文本分析"),
        "mindmap.md": ("大纲式思维导图（Markdown 层级）", "提炼框架、重组成技能结构"),
        "slides.md": ("可演示提纲（Marp 格式）", "需要对外分享时"),
    }
    for name in sorted(files):
        summary, usage = descriptors.get(name, ("附加产物", ""))
        lines.append(f"| `{name}` | {summary} | {usage} |")
    lines.append("")

    viewpoints = _viewpoints_md(knowledge, segments)
    if viewpoints:
        lines += ["## 观点与证据", "", *viewpoints]

    timeline = knowledge.get("timeline") or analysis.get("structure") or []
    if timeline:
        lines += ["## 时间轴", "", "| 时间 | 章节 | 结论 |", "| --- | --- | --- |"]
        for row in timeline:
            start = row.get("start") or row.get("range") or ""
            end = row.get("end") or ""
            at = f"{start}–{end}" if start and end and start != end else start
            lines.append(f"| {at} | {row.get('title') or ''} | {row.get('summary') or ''} |")
        lines.append("")

    limits = knowledge.get("limitations") or []
    if limits:
        lines += ["## 边界与待验证", "", *[f"- {item}" for item in limits], ""]

    lines += [
        "## 给 Agent 的使用说明",
        "",
        "读这个包的顺序：`summary.md` → `analysis.json` → 需要核对原话时查 `transcript.srt`。",
        "",
        "**硬约束**",
        "",
        "1. 时间锚点（`time` / `start` 字段）对应原视频的真实位置，引用观点时带上锚点，便于回溯。",
        "   粒度说明：语音转写路径约 30 秒（块起点），字幕直通路径为句级。锚点用于快速定位，不保证逐字对齐。",
        "2. 区分三类内容：视频作者的观点、原报告模型的推导、你新生成的建议。不要把后两者说成作者原话。",
        "3. `transcript.srt` 里的文本来自语音转写，可能有错别字；不确定时以上下文语义为准，不要凭空补全。",
        "4. 包里没有的信息不要编造；信息不足就明确说明缺口。",
        "",
        "**按需执行的任务**",
        "",
        "| 用户诉求 | 动作 |",
        "| --- | --- |",
        "| 了解这个视频讲了什么 | 用 `summary.md` + 时间轴回答，控制在 5 句内 |",
        "| 找某个观点怎么说的 | 在 `analysis.json.viewpoints` 检索，附证据原文与时间点 |",
        "| 把方法论提炼成 Skill | 见下方「提炼为 Skill」 |",
        "| 与其他视频对比 | 只比较同一维度，注明各自来源与时间锚点 |",
        "",
        "## 提炼为 Skill（可选）",
        "",
        "当用户要求「把这个视频的方法沉淀成技能」时，按以下结构产出 `SKILL.md`：",
        "",
        "```markdown",
        "---",
        "name: <kebab-case 技能名，体现方法论而非视频标题>",
        "description: <一句话说明什么时候该用这个技能，包含触发场景关键词>",
        "---",
        "",
        "# <技能名>",
        "",
        "## 适用场景",
        "<什么情况下用它；什么情况下不适用>",
        "",
        "## 方法步骤",
        "<把视频里的流程拆成可执行步骤，每步写清输入、动作、产出>",
        "",
        "## 检查点",
        "<怎么判断做对了；常见失败模式>",
        "",
        "## 来源",
        "<视频标题 + 作者 + 来源链接 + 关键时间锚点>",
        "```",
        "",
        "提炼要求：",
        "",
        "- **只提炼方法，不搬运结论**。视频里的事实性内容属于原视频，技能里只保留可复用的操作路径。",
        f"- 本视频内容类型为「{category}」，技能结构按这个类型组织（例如教育类重步骤、商业类重判断条件）。",
        "- 技能名不要用视频标题，要用方法论本身的能力命名。",
        "- 无法确认的步骤标注「原视频未说明」，不要补齐。",
        "",
        "## 合规提示",
        "",
        "本包内容由 AI 从视频内容生成，可能包含转写错误或模型推断。引用他人观点请注明来源与作者；",
        "涉及商业决策、医疗、法律等内容时不得直接作为专业建议使用。",
        "",
    ]
    if billing:
        lines += [
            "## 生成用量",
            "",
            f"- 模型调用：{billing.get('llm_calls', 0)} 次 / {billing.get('llm_tokens', 0)} tokens",
            f"- 音频转写：{billing.get('asr_seconds', 0)} 秒",
            f"- 消耗额度：{billing.get('settled', billing.get('total_credits', 0))} 点",
            "",
        ]
    return "\n".join(lines)


def build_report_package(report: dict[str, Any], run_dir: Path, manifest: dict[str, Any]) -> tuple[str, bytes]:
    """打包单视频知识包，返回 (文件名, zip 字节)。"""
    title = report.get("title") or (manifest.get("meta") or {}).get("title") or "视频知识包"
    folder = _safe_filename(title)
    files: dict[str, str] = {}

    candidates = ["report.html", "summary.md", "mindmap.md", "slides.md", "transcript.txt", "transcript.srt"]
    for name in candidates:
        path = run_dir / name
        if not path.is_file():
            continue
        try:
            files[name] = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

    analysis = manifest.get("analysis") or {}
    knowledge = analysis.get("knowledge")
    payload = {
        "meta": manifest.get("meta") or {},
        "one_liner": analysis.get("one_liner") or "",
        "core_thesis": (knowledge or {}).get("core_thesis") or "",
        "conclusion": analysis.get("conclusion") or "",
        "viewpoints": (knowledge or {}).get("viewpoints") or analysis.get("core_points") or [],
        "evidence": (knowledge or {}).get("evidence") or [],
        "timeline": (knowledge or {}).get("timeline") or analysis.get("structure") or [],
        "limitations": (knowledge or {}).get("limitations") or [],
        "models": manifest.get("models") or {},
        "source": {
            "platform": report.get("platform"),
            "author": report.get("author"),
            "url": report.get("source_url"),
        },
    }
    files["analysis.json"] = json.dumps(payload, ensure_ascii=False, indent=2)
    segments = _srt_segments(files.get("transcript.srt") or files.get("transcript.txt") or "")
    files["README.md"] = build_readme(report, manifest, files, segments)

    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        # README 放最前，方便解压后第一眼看到
        bundle.writestr(f"{folder}/README.md", files.pop("README.md"))
        for name, content in files.items():
            bundle.writestr(f"{folder}/{name}", content)
    return f"{folder}-知识包.zip", archive.getvalue()
