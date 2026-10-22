# -*- coding: utf-8 -*-
"""续渲染: 默认跳过采集/转写/分析；加 --reanalyze 只重跑三轮知识分析。"""
import argparse
import json
from pathlib import Path

from . import analyze as analyze_mod
from . import render

try:  # 采集链: 商业构建不含 app/sources，续渲退化为直接读 manifest
    from .sources import crawl, parse_meta
except ImportError:
    crawl = None
    parse_meta = None
from .config import ASR_MODEL, LLM_MODEL, ZGCI_BASE, zgci_api_key
from .pptx_export import export_pptx
from .zgci import ZGCI


def main():
    ap = argparse.ArgumentParser(prog="mva-resume")
    ap.add_argument("run_dir", help="之前的运行目录 (含 manifest.json)")
    ap.add_argument("--reanalyze", action="store_true", help="保留采集和转写，重新跑知识分析")
    args = ap.parse_args()
    rd = Path(args.run_dir)

    man = json.loads((rd / "manifest.json").read_text())
    analysis = man.get("analysis", {})
    models = man.get("models", {})
    platform = man["meta"]["platform"]
    transcript_lines = (rd / "transcript.txt").read_text(encoding="utf-8").splitlines()
    # transcript.txt 为了便于打开会带标题和 URL；分析时只把时间戳正文送入模型。
    if len(transcript_lines) >= 3 and (transcript_lines[1].startswith("http") or transcript_lines[1] == man["meta"].get("source_url")):
        transcript = "\n".join(transcript_lines[3:])
    else:
        transcript = "\n".join(transcript_lines)

    # 元数据从 crawl jsonl 重新解析 (parse_meta 修过映射后拿最新结果)
    if crawl is not None and (rd / "crawl").is_dir():
        from .sources import parse_meta
        contents, comments_raw = crawl.read_all_jsonl(rd / "crawl")
        rec = parse_meta.pick_content_record(contents, platform)
        if rec:
            meta = parse_meta.parse_meta(rec, platform)
            if not meta.get("duration_sec"):
                meta["duration_sec"] = man["meta"].get("duration_sec")
        else:
            meta = man["meta"]
        comments = parse_meta.parse_comments(comments_raw, platform)
    else:
        meta = man["meta"]
        comments = []
    if not meta.get("duration_sec") and (rd / "audio.wav").exists():
        from .audio import probe_duration
        meta["duration_sec"] = probe_duration(rd / "audio.wav")
    if not comments:
        print("(评论为空 — 可跳过采集或登录态缺评论权限)")

    cover = next((rd / "crawl").rglob("cover*"), None) if (rd / "crawl").is_dir() else None
    if args.reanalyze:
        print("重新运行三轮知识分析 …")
        zgci = ZGCI(ZGCI_BASE, zgci_api_key(), LLM_MODEL, ASR_MODEL)
        analysis = analyze_mod.analyze(
            zgci, meta, transcript, comments,
            analysis_goal=analysis.get("analysis_goal", man.get("analysis_goal", "")),
        )
        models = {"llm": LLM_MODEL, "asr": ASR_MODEL}
        render.write_outputs(meta, analysis, transcript, rd, models, man.get("source_text", ""))
    report = render.render_report(meta, analysis, transcript, comments,
                                  cover, rd, models)
    pptx = export_pptx(analysis["slides"], meta, rd / "slides.pptx")
    print(f"✓ report: {report}")
    print(f"✓ pptx:   {pptx}")


if __name__ == "__main__":
    main()
