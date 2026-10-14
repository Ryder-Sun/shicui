# -*- coding: utf-8 -*-
"""slides JSON -> slides.pptx (python-pptx, 16:9 简洁风格)。"""
from pathlib import Path
from typing import List, Optional

ACCENT = "7C3AED"  # violet
DARK = "1F2937"
GRAY = "6B7280"


def export_pptx(
    slides: List[dict],
    meta: dict,
    out_path: Path,
) -> Optional[Path]:
    """导出 pptx。python-pptx 不可用时跳过并返回 None。"""
    try:
        from pptx import Presentation
        from pptx.util import Inches, Pt
        from pptx.dml.color import RGBColor
    except ImportError:
        print("  [pptx] python-pptx 未安装, 跳过 pptx 导出 (不影响 HTML 报告)")
        return None

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]

    accent = RGBColor.from_string(ACCENT)
    dark = RGBColor.from_string(DARK)
    gray = RGBColor.from_string(GRAY)

    def add_text(slide, text, left, top, width, height, size, color,
                 bold=False, font="PingFang SC"):
        box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
        tf = box.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = text
        for run in p.runs:
            run.font.name = font
            run.font.size = Pt(size)
            run.font.color.rgb = color
            run.font.bold = bold
        return box

    # 首页
    s0 = prs.slides.add_slide(blank)
    add_text(s0, "视频结构化拆解", 0.9, 1.8, 11.5, 1.2, 28, gray)
    title = meta.get("title") or "视频"
    if len(title) > 60:
        title = title[:60] + "…"
    add_text(s0, title, 0.9, 2.5, 11.5, 2.4, 40, dark, bold=True)
    sub = " · ".join(x for x in [
        {"douyin": "抖音", "bilibili": "B站", "xhs": "小红书"}.get(meta.get("platform"), ""),
        meta.get("author", ""),
        (f"{int(meta.get('duration_sec') or 0) // 60}分钟" if meta.get("duration_sec") else ""),
        meta.get("create_time", ""),
    ] if x)
    add_text(s0, sub, 0.9, 5.0, 11.5, 0.8, 20, gray)
    bar = s0.shapes.add_shape(1, Inches(0.9), Inches(4.7), Inches(1.6), Inches(0.08))
    bar.fill.solid()
    bar.fill.fore_color.rgb = accent
    bar.line.fill.background()

    for i, sl in enumerate(slides, 1):
        s = prs.slides.add_slide(blank)
        add_text(s, sl["title"], 0.9, 0.6, 11.5, 1.1, 32, dark, bold=True)
        for j, b in enumerate(sl["bullets"]):
            add_text(s, f"•  {b}", 1.1, 1.9 + j * 0.95, 11.1, 0.9, 20, RGBColor.from_string("374151"))
        add_text(s, f"{i} / {len(slides)}", 12.0, 7.0, 1.0, 0.4, 12, gray)

    prs.save(str(out_path))
    return out_path
