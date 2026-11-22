# -*- coding: utf-8 -*-
"""视萃知识库 MCP server（stdio transport）。

用途：把已沉淀的视频知识库以 MCP 工具的形式暴露给外部 Agent（Hermes、
Claude Code 等），让它们能检索观点、读取时间轴、回查原文并拿到可溯源的时间锚点。

设计约束：
- 只读。不写库、不触发任务、不消耗额度。
- 不依赖 FastAPI / uvicorn，直接读 SQLite + manifest.json，可独立进程运行。
- 零第三方依赖，手写 MCP JSON-RPC（stdio 为按行分隔的 JSON）。

启动：
    .venv/bin/python -m app.mcp_server

在 MCP 客户端里配置（示例 .mcp.json）：
    {
      "mcpServers": {
        "shicui": {
          "command": "/path/to/shicui/.venv/bin/python",
          "args": ["-m", "app.mcp_server"],
          "cwd": "/path/to/shicui"
        }
      }
    }
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from .db import DATABASE_PATH, Database

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "shicui-knowledge", "version": "1.0.0"}


def _time_sec(value: str) -> int | None:
    match = re.match(r"^(?:(\d+):)?(\d+):(\d{2})$", str(value or "").strip())
    if not match:
        return None
    return int(match.group(1) or 0) * 3600 + int(match.group(2)) * 60 + int(match.group(3))


def _fmt_time(seconds: int | None) -> str:
    if seconds is None:
        return ""
    seconds = int(seconds)
    hours, minutes, secs = seconds // 3600, seconds % 3600 // 60, seconds % 60
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


class KnowledgeBase:
    """报告库的只读视图。"""

    def __init__(self, db_path: Path | str = DATABASE_PATH) -> None:
        self.db = Database(Path(db_path))

    # ------------------------------------------------------------ 读取
    def manifest(self, report: dict[str, Any]) -> dict[str, Any]:
        try:
            return json.loads(Path(report["manifest_path"]).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError):
            return {}

    def transcript_lines(self, report: dict[str, Any]) -> list[dict[str, Any]]:
        path = Path(report.get("run_dir") or "") / "transcript.txt"
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            return []
        lines = raw.splitlines()
        # transcript.txt 头两行是标题与来源链接
        if len(lines) >= 3 and lines[1].startswith("http"):
            lines = lines[3:]
        out = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            match = re.match(r"^\[((?:\d+:)?\d+:\d{2})\]\s*(.*)$", line)
            if match:
                out.append({"time": match.group(1), "sec": _time_sec(match.group(1)), "text": match.group(2)})
            else:
                out.append({"time": "", "sec": None, "text": line})
        return out

    def reports(self, limit: int = 100) -> list[dict[str, Any]]:
        return self.db.list_reports(limit=limit)

    def find(self, report_id: str) -> dict[str, Any] | None:
        report = self.db.get_report(report_id)
        if report:
            return report
        # 允许用 id 前缀定位，方便 Agent 少抄一长串
        for item in self.reports(500):
            if str(item["id"]).startswith(report_id):
                return item
        return None

    # ------------------------------------------------------------ 工具实现
    def tool_list_reports(self, args: dict[str, Any]) -> dict[str, Any]:
        limit = max(1, min(int(args.get("limit") or 50), 200))
        rows = []
        for report in self.reports(limit):
            manifest = self.manifest(report)
            analysis = manifest.get("analysis") or {}
            knowledge = analysis.get("knowledge") or {}
            rows.append({
                "report_id": report["id"],
                "title": report.get("title") or "",
                "author": report.get("author") or "",
                "platform": report.get("platform") or "",
                "created_at": report.get("created_at") or "",
                "one_liner": analysis.get("one_liner") or "",
                "core_thesis": knowledge.get("core_thesis") or "",
                "viewpoint_count": len(knowledge.get("viewpoints") or []),
                "source_url": report.get("source_url") or "",
            })
        return {"count": len(rows), "reports": rows}

    def tool_get_report(self, args: dict[str, Any]) -> dict[str, Any]:
        report_id = str(args.get("report_id") or "").strip()
        if not report_id:
            raise ValueError("report_id 必填")
        report = self.find(report_id)
        if not report:
            raise ValueError(f"报告不存在：{report_id}")
        manifest = self.manifest(report)
        analysis = manifest.get("analysis") or {}
        knowledge = analysis.get("knowledge") or {}
        viewpoints = []
        evidence_by_id = {item.get("id"): item for item in (knowledge.get("evidence") or [])}
        for item in knowledge.get("viewpoints") or []:
            proofs = []
            for evidence_id in (item.get("evidence_ids") or [])[:2]:
                evidence = evidence_by_id.get(evidence_id)
                if evidence and evidence.get("quote"):
                    proofs.append({"time": evidence.get("time") or "", "quote": evidence["quote"]})
            viewpoints.append({
                "title": item.get("title") or "",
                "claim": item.get("claim") or "",
                "evidence": proofs,
            })
        timeline = [
            {"time": (row.get("start") or row.get("range") or ""), "title": row.get("title") or "", "summary": row.get("summary") or ""}
            for row in (knowledge.get("timeline") or analysis.get("structure") or [])
        ]
        return {
            "report_id": report["id"],
            "title": report.get("title") or "",
            "author": report.get("author") or "",
            "platform": report.get("platform") or "",
            "source_url": report.get("source_url") or "",
            "one_liner": analysis.get("one_liner") or "",
            "core_thesis": knowledge.get("core_thesis") or "",
            "one_sentence_summary": analysis.get("conclusion") or "",
            "viewpoints": viewpoints,
            "timeline": timeline,
            "limitations": knowledge.get("limitations") or [],
        }

    def tool_search_knowledge(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query") or "").strip()
        if not query:
            raise ValueError("query 必填")
        limit = max(1, min(int(args.get("limit") or 8), 30))
        terms = [term for term in re.split(r"[\s,，、；;]+", query) if term]
        if not terms:
            terms = [query]
        hits = []
        for report in self.reports(200):
            manifest = self.manifest(report)
            analysis = manifest.get("analysis") or {}
            knowledge = analysis.get("knowledge") or {}
            title = report.get("title") or ""
            fields = [
                (title, 5, "标题", ""),
                (analysis.get("one_liner") or "", 3, "一句话概括", ""),
                (knowledge.get("core_thesis") or "", 3, "核心主张", ""),
            ]
            for item in knowledge.get("viewpoints") or []:
                fields.append((f"{item.get('title') or ''} {item.get('claim') or ''}", 2, "观点", ""))
            for row in (knowledge.get("timeline") or []):
                fields.append((row.get("summary") or "", 1, "章节", row.get("start") or row.get("range") or ""))
            for field_text, weight, kind, at in fields:
                field_text = str(field_text or "")
                if not field_text:
                    continue
                matched = [term for term in terms if term in field_text]
                if not matched:
                    continue
                hits.append({
                    "report_id": report["id"],
                    "title": title,
                    "kind": kind,
                    "time": at,
                    "weight": weight * len(matched),
                    "text": field_text[:300],
                })
        hits.sort(key=lambda item: item["weight"], reverse=True)
        return {"query": query, "count": len(hits[:limit]), "hits": hits[:limit]}

    def tool_get_transcript(self, args: dict[str, Any]) -> dict[str, Any]:
        report_id = str(args.get("report_id") or "").strip()
        if not report_id:
            raise ValueError("report_id 必填")
        report = self.find(report_id)
        if not report:
            raise ValueError(f"报告不存在：{report_id}")
        lines = self.transcript_lines(report)
        keyword = str(args.get("query") or "").strip()
        start = args.get("start_sec")
        end = args.get("end_sec")
        if keyword:
            picked = [row for row in lines if keyword in row["text"]]
        elif start is not None or end is not None:
            low = int(start or 0)
            high = int(end) if end is not None else 10**9
            picked = [row for row in lines if row["sec"] is not None and low <= row["sec"] <= high]
        else:
            picked = lines[: int(args.get("limit") or 60)]
        limit = max(1, min(int(args.get("limit") or 80), 400))
        return {
            "report_id": report["id"],
            "title": report.get("title") or "",
            "total_lines": len(lines),
            "returned": len(picked[:limit]),
            "lines": picked[:limit],
        }


TOOLS = [
    {
        "name": "list_reports",
        "description": "列出知识库里已生成的视频知识报告（标题、作者、一句话概括、核心主张）。用于先了解有哪些沉淀内容。",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "description": "返回条数，默认 50"}},
        },
    },
    {
        "name": "get_report",
        "description": "读取单份报告的完整结构化知识：核心主张、观点列表（含原文证据与时间锚点）、章节时间轴、边界说明。",
        "inputSchema": {
            "type": "object",
            "properties": {"report_id": {"type": "string", "description": "报告 ID，支持前缀匹配"}},
            "required": ["report_id"],
        },
    },
    {
        "name": "search_knowledge",
        "description": "在整个知识库里按关键词检索观点、章节与主张，返回带报告 ID 和时间锚点的命中片段。适合回答「我之前存过什么关于 X 的观点」。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "关键词，多个词用空格分隔"},
                "limit": {"type": "integer", "description": "返回条数，默认 8"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_transcript",
        "description": "读取某份报告的原文稿，可按关键词或时间区间过滤。用于核对观点原话、取得可引用的原文句子。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "report_id": {"type": "string"},
                "query": {"type": "string", "description": "原文关键词，返回包含该词的句子"},
                "start_sec": {"type": "integer", "description": "起始秒数"},
                "end_sec": {"type": "integer", "description": "结束秒数"},
                "limit": {"type": "integer", "description": "返回条数上限，默认 80"},
            },
            "required": ["report_id"],
        },
    },
]


def _result(payload: Any, is_error: bool = False) -> dict[str, Any]:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=2)
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _send(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _handle(kb: KnowledgeBase, request: dict[str, Any]) -> dict[str, Any] | None:
    method = request.get("method")
    request_id = request.get("id")
    if method == "initialize":
        return {
            "jsonrpc": "2.0", "id": request_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": "视萃视频知识库：用 list_reports 了解有什么，用 search_knowledge 检索观点，用 get_transcript 回查原文。",
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = request.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        handlers = {
            "list_reports": kb.tool_list_reports,
            "get_report": kb.tool_get_report,
            "search_knowledge": kb.tool_search_knowledge,
            "get_transcript": kb.tool_get_transcript,
        }
        handler = handlers.get(str(name))
        if not handler:
            return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": f"未知工具：{name}"}}
        try:
            return {"jsonrpc": "2.0", "id": request_id, "result": _result(handler(args))}
        except Exception as exc:  # noqa: BLE001 - 工具错误要回传给客户端而不是崩溃
            return {"jsonrpc": "2.0", "id": request_id, "result": _result(f"{type(exc).__name__}: {exc}", True)}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}
    if method and method.startswith("notifications/"):
        return None
    if request_id is None:
        return None
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": f"不支持的方法：{method}"}}


def main() -> None:
    kb = KnowledgeBase()
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            request = json.loads(raw)
        except json.JSONDecodeError:
            continue
        response = _handle(kb, request)
        if response is not None:
            _send(response)


if __name__ == "__main__":
    main()
