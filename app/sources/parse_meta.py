# -*- coding: utf-8 -*-
"""把各平台原始 jsonl 记录统一成标准元数据 dict。全部防御式取值。"""
import datetime as _dt
from typing import List, Optional
from ..titles import clean_title


def _get(d, *keys, default=None):
    """按路径嵌套取值(支持 dict 键 + list 整数下标), 任一级失败返回 default。"""
    cur = d
    for k in keys:
        if isinstance(cur, dict):
            if k not in cur:
                return default
            cur = cur[k]
        elif isinstance(cur, (list, tuple)) and isinstance(k, int):
            if k >= len(cur):
                return default
            cur = cur[k]
        else:
            return default
    return cur if cur is not None else default


def _num(v, default=0):
    try:
        if isinstance(v, str):
            s = v.strip().lower().replace(",", "")
            multiplier = 1
            if s.endswith(("万", "w")):
                multiplier, s = 10000, s[:-1]
            elif s.endswith(("千", "k")):
                multiplier, s = 1000, s[:-1]
            return int(float(s) * multiplier)
        return int(v)
    except (TypeError, ValueError):
        return default


def _ts2str(v, unit="s"):
    try:
        v = int(v)
    except (TypeError, ValueError):
        return ""
    if unit == "ms":
        v = v / 1000
    try:
        return _dt.datetime.fromtimestamp(v).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return ""


def parse_meta(rec: dict, platform: str) -> dict:
    parsers = {"douyin": _douyin, "bilibili": _bilibili, "xhs": _xhs}
    if platform not in parsers:
        raise ValueError(f"未知平台: {platform}")
    meta = parsers[platform](rec)
    meta["original_title"] = meta["title"]
    meta["title"] = clean_title(meta["title"])
    return meta


def _stats(raw: dict, mapping: dict) -> dict:
    """mapping: 统一字段 -> 候选路径列表。"""
    out = {}
    for key, paths in mapping.items():
        for p in paths:
            v = raw
            ok = True
            for k in p:
                if not isinstance(v, dict) or k not in v:
                    ok = False
                    break
                v = v[k]
            if ok and isinstance(v, (int, float, str)):
                out[key] = _num(v)
                break
        else:
            out[key] = None
    return out


def _douyin(r: dict) -> dict:
    stats = _stats(r, {
        "likes": [("liked_count",), ("statistics", "digg_count"), ("statistics", "like_count")],
        "comments": [("comment_count",), ("statistics", "comment_count")],
        "shares": [("share_count",), ("statistics", "share_count")],
        "collects": [("collected_count",), ("statistics", "collect_count")],
        "views": [("statistics", "play_count"), ("video", "play_addr", "statistics", "play_value")],
    })
    dur_ms = _get(r, "video", "duration") or _get(r, "duration")
    try:
        duration = int(dur_ms) / 1000 if int(dur_ms) > 10000 else int(dur_ms)
    except (TypeError, ValueError):
        duration = None
    cover = (
        _get(r, "cover_url")
        or _get(r, "video", "cover", "url_list", 0)
        or _get(r, "video", "origin_cover", "url_list", 0)
        or _get(r, "video", "dynamic_cover", "url_list", 0)
    )
    return {
        "platform": "douyin",
        "content_id": str(_get(r, "aweme_id", default="")),
        "title": (_get(r, "desc") or "").strip(),
        "author": _get(r, "author", "nickname", default="") or _get(r, "nickname", default=""),
        "author_id": str(_get(r, "author", "sec_uid", default="") or _get(r, "creator_hash", default="")),
        "create_time": _ts2str(_get(r, "create_time")),
        "duration_sec": duration,
        "stats": stats,
        "cover_url": cover or "",
        "source_url": f"https://www.douyin.com/video/{_get(r, 'aweme_id', default='')}",
    }


def _bilibili(r: dict) -> dict:
    stats = _stats(r, {
        "likes": [("stat", "like"), ("stats", "like"), ("like_count",)],
        "comments": [("stat", "reply"), ("stats", "reply"), ("comment_count",)],
        "shares": [("stat", "share"), ("stats", "share")],
        "collects": [("stat", "favorite"), ("stats", "favorite")],
        "views": [("stat", "view"), ("stats", "view"), ("play_count",), ("play_info", "play_count")],
    })
    try:
        duration = int(_get(r, "duration", default=0))
    except (TypeError, ValueError):
        duration = None
    bvid = _get(r, "bvid", default="") or _get(r, "video_id", default="")
    return {
        "platform": "bilibili",
        "content_id": str(bvid),
        "title": (_get(r, "title") or _get(r, "desc") or "").strip(),
        "author": _get(r, "owner", "name", default="") or _get(r, "author", "name", default=""),
        "author_id": str(_get(r, "owner", "mid", default="")),
        "create_time": _ts2str(_get(r, "pubdate") or _get(r, "created_time")),
        "duration_sec": duration if duration and duration > 0 else None,
        "stats": stats,
        "cover_url": _get(r, "pic", default="") or _get(r, "cover", default=""),
        "source_url": f"https://www.bilibili.com/video/{bvid}" if bvid else "",
    }


def _xhs(r: dict) -> dict:
    inter = _get(r, "interact_info") or {}
    stats = _stats(r, {
        "likes": [("interact_info", "liked_count"), ("liked_count"), ("like_count")],
        "comments": [("interact_info", "comment_count"), ("comment_count")],
        "collects": [("interact_info", "collected_count"), ("collected_count")],
        "views": [],
    })
    if not stats.get("likes") and inter:
        stats["likes"] = _num(inter.get("liked_count"))
    note_id = str(_get(r, "note_id", default="") or _get(r, "id", default=""))
    t = _get(r, "time") or _get(r, "last_update_time")
    return {
        "platform": "xhs",
        "content_id": note_id,
        "title": (_get(r, "title") or _get(r, "desc") or "").strip()[:80],
        "author": _get(r, "user", "nickname", default=""),
        "author_id": str(_get(r, "user", "user_id", default="")),
        "create_time": _ts2str(t, unit="ms"),
        "duration_sec": None,
        "stats": stats,
        "cover_url": (
            _get(r, "image_list", 0, "url_default")
            or _get(r, "image_list", 0, "url")
            or _get(r, "cover", "url_default")
            or ""
        ),
        "source_url": f"https://www.xiaohongshu.com/explore/{note_id}" if note_id else "",
    }


def pick_content_record(records: List[dict], platform: str, content_id: str = "") -> Optional[dict]:
    """从 jsonl 内容记录中挑出目标视频那条(字段最全/匹配 id 的)。"""
    if not records:
        return None
    if content_id:
        for rec in records:
            rid = _get(rec, "aweme_id") or _get(rec, "bvid") or _get(rec, "note_id") or _get(rec, "id")
            if str(rid) == str(content_id):
                return rec
    # 没匹配上就取信息最全的一条
    def richness(r):
        return sum(1 for v in r.values() if v not in (None, "", {}, []))
    return max(records, key=richness)


def parse_comments(records: List[dict], platform: str, limit: int = 20) -> List[dict]:
    """统一评论: [{text, user, likes}] 按 likes 降序取前 limit。"""
    out = []
    for r in records:
        if not isinstance(r, dict):
            continue
        text = r.get("text") or r.get("content") or ""
        if not text or not isinstance(text, str):
            continue
        user = (
            _get(r, "user", "nickname")
            or _get(r, "user", "name")
            or _get(r, "member", "uname")
            or _get(r, "author", "nickname")
            or "匿名"
        )
        likes = _num(
            r.get("digg_count") or r.get("like_count") or r.get("like") or 0
        )
        out.append({"text": text.strip(), "user": str(user), "likes": likes})
    out.sort(key=lambda x: x["likes"], reverse=True)
    return out[:limit]


def extract_play_url(rec: dict, platform: str):
    """从原始记录里直取播放地址(媒体下载失败时的兜底)。"""
    if platform == "douyin":
        for key in ("play_addr", "download_addr"):
            u = _get(rec, "video", key, "url_list", 0)
            if u:
                return u
        return None
    if platform == "bilibili":
        return _get(rec, "video_url") or _get(rec, "play_url") or _get(rec, "video", "play_url")
    if platform == "xhs":
        return (
            _get(rec, "video", "media", "stream", 0, "master_url")
            or _get(rec, "video", "url")
            or _get(rec, "video_url")
        )
    return None
