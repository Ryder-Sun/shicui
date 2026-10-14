"""Shared display titles and portable download filenames."""
import re
import unicodedata


def clean_title(value: str, fallback: str = "未命名视频") -> str:
    text = str(value or "")
    # Paired Xiaohongshu topics and ordinary Douyin/Bilibili hashtags.
    text = re.sub(r"[#＃][^#＃\n]*?\[话题\][#＃]", "", text)
    text = re.sub(r"[#＃][^#＃\s，。！？；、,.!?;]+", "", text)
    text = re.sub(r"【\s*】|\[\s*\]|（\s*）|\(\s*\)", "", text)
    return re.sub(r"\s+", " ", text).strip(" \t，,；;") or fallback


def report_filename(title: str, extension: str) -> str:
    name = unicodedata.normalize("NFC", clean_title(title))
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", name).strip(" .")
    # Keep a Chinese filename below common filesystem byte limits.
    name = name.encode("utf-8")[:180].decode("utf-8", errors="ignore").rstrip(" .") or "视频报告"
    if re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", name):
        name = "视频_" + name
    return f"{name}.{extension}"
