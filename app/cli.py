# -*- coding: utf-8 -*-
"""命令行入口与可复用的视频分析流水线。"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from . import analyze as analyze_mod
from . import render

try:  # 采集链: 商业构建不含 app/sources，链接入口随之不可用
    from .sources import links, crawl, parse_meta
    _COLLECT_AVAILABLE = True
except ImportError:
    _COLLECT_AVAILABLE = False
from .audio import extract_audio, probe_duration
from .config import ASR_MODEL, LLM_MODEL, OUTPUT_DIR, PLATFORM_LABEL, ZGCI_BASE, zgci_api_key
from .zgci import ZGCI
from .report_directories import move_to_title, moved_path


class PipelineCancelled(RuntimeError):
    """Raised when a queued/running job has been cancelled."""


_SUBTITLE_TS = re.compile(r"^(\d{1,2}):(\d{2}):(\d{2})[.,]\d{1,3}\s*-->\s*")


def parse_subtitle(path: Path) -> str:
    """把 srt / vtt 转成流水线统一的 ``[m:ss] 文本`` 逐句格式。

    字幕路径是"证据回查"的完全体：句级时间戳来自人工/工具校对，
    比 ASR 的 30 秒块精度高，且不产生 ASR 费用。
    """
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise RuntimeError(f"字幕文件无法读取：{exc}") from exc
    rows: list[tuple[int, str]] = []
    current: Optional[int] = None
    seen_text: set[str] = set()
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.upper().startswith(("WEBVTT", "NOTE", "STYLE")):
            continue
        if line.isdigit():
            continue
        match = _SUBTITLE_TS.match(line)
        if match:
            current = int(match.group(1)) * 3600 + int(match.group(2)) * 60 + int(match.group(3))
            continue
        if current is None:
            continue
        text = re.sub(r"<[^>]+>", "", line)
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            continue
        # 自动字幕常有连续重复行
        key = text
        if key in seen_text:
            current = None
            continue
        seen_text.add(key)
        rows.append((current, text))
        current = None
    if not rows:
        return ""
    lines = []
    for seconds, text in rows:
        minutes, secs = seconds // 60, seconds % 60
        lines.append(f"[{minutes}:{secs:02d}] {text}")
    return "\n".join(lines)


EventCallback = Callable[[dict], None]


def log(step: str, total: int, msg: str):
    print(f"[{step}/{total}] {msg}", flush=True)


def run_pipeline(
    source_text: str,
    *,
    out_root: Path = OUTPUT_DIR,
    force_login: bool = False,
    no_comments: bool = False,
    analysis_goal: str = "",
    resume_run_dir: Optional[Path] = None,
    event: Optional[EventCallback] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    local_file: Optional[Path] = None,
    subtitle_file: Optional[Path] = None,
    display_title: Optional[str] = None,
) -> dict:
    """Run the complete pipeline and return its generated artifacts.

    ``event`` is deliberately a small callback instead of an API-specific
    object, so the CLI, the FastAPI worker, and future desktop clients can all
    use the same orchestration code.

    ``local_file`` / ``subtitle_file`` 走本地上传路径：不抓取平台，直接从磁盘
    取音视频；有字幕时直通转写（零 ASR 成本，且拿到句级时间戳）。
    """

    total = 8
    started = time.time()

    def emit(step: int, phase: str, message: str, progress: Optional[int] = None, **fields):
        payload = {"step": step, "total": total, "phase": phase, "message": message}
        payload.update(fields)
        if progress is not None:
            payload["progress"] = max(0, min(100, int(progress)))
        if event:
            event(payload)
        else:
            log(str(step), total, message)

    def check_cancel():
        if cancel_check and cancel_check():
            raise PipelineCancelled("任务已取消")

    text = (source_text or "").strip()
    if not text and not local_file and not subtitle_file:
        raise ValueError("输入内容为空")

    if not local_file and not subtitle_file and not _COLLECT_AVAILABLE:
        raise RuntimeError("本版本不含平台采集功能，请使用本地上传")

    cached = None
    cover = None
    comments_raw: list = []
    video = None

    if local_file or subtitle_file:
        # ---------------- 本地上传：跳过平台采集 ----------------
        source_path = Path(local_file or subtitle_file).resolve()
        if not source_path.is_file():
            raise ValueError(f"本地文件不存在：{source_path}")
        platform, orig_url, final_url = "local", "", ""
        emit(1, "parse", f"本地{('文件' if local_file else '字幕')}：{source_path.name}", 8)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        run_dir = Path(out_root) / f"local_{stamp}"
        run_dir.mkdir(parents=True, exist_ok=True)
        emit(1, "parse", "任务输出目录已准备", 8, run_dir=str(run_dir))
        if local_file:
            video = run_dir / f"video{source_path.suffix.lower()}"
            shutil.copy2(source_path, video)
            duration = probe_duration(video) or 0
        else:
            # 只有字幕：用最后一条时间戳推算时长，避免报告显示「时长未记录」
            marks = re.findall(r"^\[(\d+):(\d{2})\]", parse_subtitle(Path(subtitle_file)), re.M)
            duration = float(max(int(minute) * 60 + int(second) for minute, second in marks)) if marks else 0.0
        meta = {
            "title": (display_title or "").strip() or source_path.stem,
            "platform": "local",
            "author": "本地上传",
            "source_url": "",
            "create_time": datetime.now().isoformat(timespec="seconds"),
            "duration_sec": duration,
            "stats": {},
        }
        emit(
            3,
            "metadata",
            f"《{str(meta['title'])[:40]}》 本地上传 · {int(duration) // 60}分{int(duration) % 60:02d}秒",
            30,
            duration_sec=float(duration or 0),
        )
    else:
        check_cancel()
        emit(1, "parse", f"解析输入: {text[:80]}{'…' if len(text) > 80 else ''}", 3)
        platform, orig_url, final_url = links.parse_input(text)
        emit(1, "parse", f"平台: {PLATFORM_LABEL[platform]} · {final_url[:100]}", 8)

        if resume_run_dir:
            candidate = Path(resume_run_dir).resolve()
            if not candidate.is_relative_to(Path(out_root).resolve()):
                raise ValueError("任务缓存目录不在输出目录内")
            try:
                contents, comments_raw = crawl.read_all_jsonl(candidate / "crawl")
                rec = parse_meta.pick_content_record(contents, platform)
                with (candidate / "audio.wav").open("rb") as audio_file:
                    if rec and audio_file.read(1):
                        cached = (candidate, rec, comments_raw)
            except OSError:
                pass
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        run_dir = cached[0] if cached else Path(out_root) / f"{platform}_{stamp}"
        run_dir.mkdir(parents=True, exist_ok=True)
        emit(1, "parse", "任务输出目录已准备", 8, run_dir=str(run_dir))

        check_cancel()
        if not cached and crawl.cdp_enabled() and not crawl.cdp_port_open():
            emit(2, "crawl", "等待本机 Chrome 调试端口 …", 10)
            if not crawl.wait_cdp_port(300):
                raise RuntimeError("没等到 Chrome 调试端口，请先启动远程调试后重试")
        if not cached:
            need_login = force_login or not crawl.has_login_state(platform)
            # 重构后四个平台统一由 yt-dlp 采集；公开视频无需登录，登录态只影响可见范围。
            emit(2, "crawl", "yt-dlp 采集元数据、视频和评论 …", 12)
            rc, logpath = crawl.run_crawler(
                platform,
                final_url,
                run_dir / "crawl",
                headless=not (need_login or crawl.cdp_enabled()),
                get_comments=not no_comments,
                timeout=900,
            )
            check_cancel()
            if rc != 0:
                raise RuntimeError(f"yt-dlp 退出码 {rc}: {crawl.tail_log(logpath)}")

        emit(3, "metadata", "解析元数据 …", 24)
        if cached:
            _, rec, comments_raw = cached
        else:
            contents, comments_raw = crawl.read_all_jsonl(run_dir / "crawl")
            rec = parse_meta.pick_content_record(contents, platform)
            if not rec:
                raise RuntimeError(f"没有拿到内容记录: {crawl.tail_log(logpath)}")
        meta = parse_meta.parse_meta(rec, platform)

        video, cover = crawl.find_media_files(run_dir / "crawl")
        if not cached and video is None:
            emit(3, "metadata", "媒体目录没有视频，尝试从播放地址下载 …", 27)
            play_url = parse_meta.extract_play_url(rec, platform)
            if play_url:
                video = crawl.download_video_url(play_url, run_dir / "video.mp4", platform)
        if cover is None and meta.get("cover_url"):
            cover = crawl.fetch_cover(meta["cover_url"], run_dir)
        if not cached and video is None:
            raise RuntimeError("视频文件下载失败，无法继续转写")

        duration = probe_duration(run_dir / "audio.wav" if cached else video) or meta.get("duration_sec") or 0
        meta["duration_sec"] = duration
        stats = meta.get("stats") or {}
        emit(
            3,
            "metadata",
            f"《{meta.get('title', '')[:40]}》 {meta.get('author', '')} · "
            f"{int(duration) // 60}分{int(duration) % 60:02d}秒 · 赞{stats.get('likes') or 0}",
            30,
            # 真实时长回传给调度层，用于把提交时的估算冻结校正为实际额度
            duration_sec=float(duration or 0),
        )

    check_cancel()
    wav = None
    if cached:
        emit(4, "audio", "复用已采集的音频", 38)
        wav = run_dir / "audio.wav"
    elif video is not None:
        emit(4, "audio", "ffmpeg 提取音频 …", 38)
        wav = extract_audio(video, run_dir / "audio.wav")
    else:
        emit(4, "audio", "仅上传字幕，跳过音频提取", 38)

    check_cancel()
    zgci = ZGCI(ZGCI_BASE, zgci_api_key(), LLM_MODEL, ASR_MODEL)
    if subtitle_file:
        emit(5, "transcribe", "读取上传字幕，跳过 ASR …", 50)
        transcript = parse_subtitle(Path(subtitle_file))
        if not transcript.strip():
            raise RuntimeError("字幕文件解析为空，请确认是 srt 或 vtt 格式")
        asr_mode = "字幕直通"
        emit(5, "transcribe", f"字幕导入完成: {len(transcript.replace(chr(10), ''))} 字 · 句级时间戳", 58)
    else:
        if wav is None:
            raise RuntimeError("既没有可转写的音视频，也没有字幕文件")
        emit(5, "transcribe", f"ZGCI qwen-asr 转写 ({int(duration)}s) …", 45)

        def transcribe_progress(done, count):
            check_cancel()
            emit(5, "transcribe", f"音频转写 {done}/{count} 段", 45 + int(13 * done / count))

        transcript, asr_mode = zgci.transcribe_adaptive(wav, duration, progress=transcribe_progress)
        chars = len(transcript.replace("\n", ""))
        emit(5, "transcribe", f"转写完成: {chars} 字 · 模式: {asr_mode}", 58)

    check_cancel()
    emit(6, "analyze", f"ZGCI {LLM_MODEL} 结构化分析 …", 65)
    comments = parse_meta.parse_comments(comments_raw, platform) if (_COLLECT_AVAILABLE and comments_raw) else []
    analysis = analyze_mod.analyze(zgci, meta, transcript, comments, analysis_goal)
    emit(
        6,
        "analyze",
        f"分析完成: 观点{len(analysis.get('core_points', []))} · "
        f"结构{len(analysis.get('structure', []))} · 金句{len(analysis.get('quotes', []))}",
        78,
    )

    check_cancel()
    emit(7, "render", "渲染报告和 Markdown 产物 …", 84)
    models = {"llm": LLM_MODEL, "asr": ASR_MODEL}
    files = render.write_outputs(meta, analysis, transcript, run_dir, models, text)
    report = render.render_report(meta, analysis, transcript, comments, cover, run_dir, models)

    from .pptx_export import export_pptx

    pptx_path = export_pptx(analysis.get("slides", []), meta, run_dir / "slides.pptx")
    if pptx_path:
        files["slides.pptx"] = pptx_path

    previous_dir = run_dir
    run_dir = move_to_title(run_dir, meta.get("title"))
    report = moved_path(report, previous_dir, run_dir)
    files = {name: moved_path(path, previous_dir, run_dir) for name, path in files.items()}
    emit(8, "complete", f"全部完成, 耗时 {time.time() - started:.0f}s", 100, run_dir=str(run_dir))
    return {
        "platform": platform,
        "original_url": orig_url,
        "final_url": final_url,
        "run_dir": run_dir,
        "report": report,
        "files": files,
        "meta": meta,
        "analysis": analysis,
        "transcript": transcript,
        "models": models,
        # 真实用量：ZGCI 累积的 token/ASR 秒数，供计费层按实结算。
        "usage": dict(zgci.usage),
    }


def main():
    parser = argparse.ArgumentParser(
        prog="视萃", description="视频链接 -> 结构化分析产出物 (yt-dlp + ZGCI)"
    )
    parser.add_argument("text", help="视频链接或平台分享文本 (抖音/B站/小红书)")
    parser.add_argument("--login", action="store_true", help="强制打开可见浏览器窗口")
    parser.add_argument("--no-comments", action="store_true", help="不采集评论")
    parser.add_argument("--analysis-goal", default="", help="希望从视频中获得什么（可选）")
    parser.add_argument("--out", default=str(OUTPUT_DIR), help="输出根目录")
    args = parser.parse_args()

    try:
        result = run_pipeline(
            args.text,
            out_root=Path(args.out),
            force_login=args.login,
            no_comments=args.no_comments,
            analysis_goal=args.analysis_goal,
        )
    except (ValueError, RuntimeError, PipelineCancelled) as exc:
        print(f"✗ {exc}")
        sys.exit(1)

    run_dir = result["run_dir"]
    print()
    print(f"📁 {run_dir}")
    print("   └─ report.html   ← 浏览器打开, 全部内容在这一个文件里")
    for name in (
        "summary.md", "mindmap.md", "slides.md", "slides.pptx",
        "transcript.txt", "transcript.srt", "manifest.json",
    ):
        if name in result["files"]:
            print(f"   └─ {name}")
    print()
    print(f"打开报告: open \"{result['report']}\"")


if __name__ == "__main__":
    main()
