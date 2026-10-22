# -*- coding: utf-8 -*-
"""标题分类工具（与采集无关，知识库分组共用）。"""
from __future__ import annotations

CATEGORY_NAMES = {"education": "教育", "cognition": "认知", "business": "商业", "self_media": "自媒体", "other": "其他"}
CATEGORY_KEYWORDS = {
    "self_media": ("自媒体", "内容创作", "短视频运营", "短视频经验", "短视频创作", "视频创作", "视频号", "涨粉", "账号运营", "直播带货", "个人IP", "个人ip", "创作者", "选题", "爆款", "小红书运营", "抖音运营"),
    "education": ("教育", "学习", "课程", "老师", "学生", "读书", "知识", "教学", "方法论"),
    "cognition": ("认知", "思维", "心理", "成长", "人生", "逻辑", "意识", "决策", "底层"),
    "business": ("商业", "创业", "公司", "管理", "营销", "销售", "投资", "赚钱", "职场", "产品"),
}


def classify_title(title: str) -> tuple[str, float, str]:
    text = (title or "").strip()
    if any(word in text for word in CATEGORY_KEYWORDS["self_media"]):
        return "self_media", 0.85, "标题命中自媒体关键词"
    scores = {key: sum(text.count(word) for word in words) for key, words in CATEGORY_KEYWORDS.items()}
    category = max(scores, key=scores.get) if scores else "other"
    score = scores.get(category, 0)
    if score <= 0:
        return "other", 0.2, "标题没有命中分类关键词"
    confidence = min(0.95, 0.55 + score * 0.1)
    return category, confidence, f"标题命中 {CATEGORY_NAMES[category]} 关键词"


def group_key(category: str) -> str:
    return category if category in CATEGORY_NAMES else "other"
