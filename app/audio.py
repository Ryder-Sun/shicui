# -*- coding: utf-8 -*-
"""ffmpeg: 探测时长 / 提取音频 / 切段。"""
import subprocess
from pathlib import Path
from typing import List, Optional

from .config import ffmpeg_path, ffprobe_path


def _run(cmd: List[str], timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, timeout=timeout
    )


def probe_duration(path: Path) -> Optional[float]:
    """返回媒体时长（秒）。"""
    r = _run([
        ffprobe_path(), "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(path),
    ], timeout=60)
    if r.returncode == 0:
        try:
            return float(r.stdout.strip())
        except ValueError:
            return None
    return None


def extract_audio(video: Path, out_wav: Path, sample_rate: int = 16000) -> Path:
    """视频 -> 16k 单声道 PCM wav。"""
    cmd = [
        ffmpeg_path(), "-y", "-i", str(video),
        "-vn", "-ac", "1", "-ar", str(sample_rate),
        "-acodec", "pcm_s16le", str(out_wav),
    ]
    r = _run(cmd)
    if r.returncode != 0 or not out_wav.exists():
        raise RuntimeError(f"ffmpeg 提取音频失败: {r.stderr[-800:]}")
    return out_wav


def chunk_audio(wav: Path, out_dir: Path, seg_sec: int) -> List[Path]:
    """把 wav 按固定秒数物理切片（pcm 可直接 copy 切）。返回按序文件列表。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = out_dir / "chunk_%04d.wav"
    cmd = [
        ffmpeg_path(), "-y", "-i", str(wav),
        "-f", "segment", "-segment_time", str(seg_sec),
        "-c", "copy", str(pattern),
    ]
    r = _run(cmd)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg 切段失败: {r.stderr[-800:]}")
    return sorted(out_dir.glob("chunk_*.wav"))


def fmt_ts(sec: float) -> str:
    """秒 -> m:ss。"""
    sec = int(sec)
    return f"{sec // 60}:{sec % 60:02d}"
