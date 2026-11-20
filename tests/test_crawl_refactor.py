# -*- coding: utf-8 -*-
"""重构回归：运行时不再依赖已删除的 MediaCrawler，且 yt-dlp 元数据可归一。"""
from app import config
from app.sources import crawl, parse_meta

YTDLP_RECORD = {
    "id": "BV1xx411c7mD",
    "title": "从零理解注意力机制",
    "uploader": "某UP主",
    "uploader_id": "12345",
    "timestamp": 1735689600,
    "duration": 642,
    "like_count": 1200,
    "comment_count": 88,
    "view_count": 30000,
    "thumbnail": "https://example.com/cover.jpg",
    "webpage_url": "https://www.bilibili.com/video/BV1xx411c7mD",
}


def test_runtime_has_no_mediacrawler_paths():
    assert not hasattr(config, "MEDIACRAWLER_DIR")
    assert not hasattr(config, "VENV_PYTHON")
    assert not hasattr(config, "PLATFORM_CODE")
    for path in list(config.BROWSER_PROFILE_DIRS.values()) + list(config.YTDLP_COOKIE_PATHS.values()):
        assert "MediaCrawler" not in str(path)
        assert str(path).startswith(str(config.PROJECT_ROOT))


def test_all_four_platforms_use_ytdlp():
    assert set(config.YTDLP_PLATFORMS) == set(config.AUTH_PLATFORMS)
    assert crawl.cdp_enabled() is False
    assert len(crawl._ytdlp_base()) >= 1


def test_ytdlp_record_maps_to_each_platform():
    for platform in ("douyin", "bilibili", "xhs"):
        meta = parse_meta.parse_meta(dict(YTDLP_RECORD), platform)
        assert meta["platform"] == platform
        assert "注意力机制" in meta["title"]
        assert meta["duration_sec"] in (642, None)  # 小红书原生记录没有时长
        assert meta["stats"]["likes"] == 1200
        assert meta["cover_url"] == "https://example.com/cover.jpg"


def test_legacy_native_record_is_untouched():
    legacy = {"bvid": "BVlegacy", "title": "旧采集链缓存", "duration": 90,
              "stat": {"like": 10, "view": 100}}
    meta = parse_meta.parse_meta(legacy, "bilibili")
    assert meta["content_id"] == "BVlegacy"
    assert meta["duration_sec"] == 90
    assert meta["stats"]["views"] == 100
