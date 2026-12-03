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


def test_video_share_links_keep_each_platforms_video_identity():
    from app.sources.links import parse_input

    examples = (
        ("抖音分享 https://www.douyin.com/video/123", "douyin", "https://www.douyin.com/video/123"),
        ("https://www.bilibili.com/video/BV1xx411c7mD?p=2", "bilibili",
         "https://www.bilibili.com/video/BV1xx411c7mD?p=2"),
        ("小红书 https://www.xiaohongshu.com/explore/abc?xsec_source=pc_share", "xhs",
         "https://www.xiaohongshu.com/explore/abc?xsec_source=pc_share"),
        ("YouTube https://youtu.be/abcdefghijk?si=example", "youtube",
         "https://www.youtube.com/watch?v=abcdefghijk"),
        ("https://www.youtube.com/shorts/abcdefghijk", "youtube",
         "https://www.youtube.com/watch?v=abcdefghijk"),
        ("https://www.youtube.com/live/abcdefghijk", "youtube",
         "https://www.youtube.com/watch?v=abcdefghijk"),
    )
    for source, platform, canonical in examples:
        detected, _, normalized = parse_input(source)
        assert (detected, normalized) == (platform, canonical)


def test_share_links_only_request_supported_hosts(monkeypatch):
    import pytest
    from app.sources import links

    calls = []

    class Redirect:
        is_redirect = True
        headers = {"Location": "https://www.bilibili.com/video/BV1xx411c7mD?p=2"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    def redirect(url, **kwargs):
        assert kwargs["allow_redirects"] is False
        calls.append(url)
        return Redirect()

    monkeypatch.setattr(links.requests, "get", redirect)
    assert links.parse_input("https://b23.tv/share")[2].endswith("?p=2")
    Redirect.headers = {"Location": "http://127.0.0.1/test"}
    with pytest.raises(ValueError, match="其他站点"):
        links.parse_input("https://xhslink.com/share")
    for url in ("https://example.org/?q=youtube.com", "https://bilibili.com.example.org/video/BV1",
                "https://xhslink.com@example.org/", "https://www.youtube.com/playlist?list=abc"):
        with pytest.raises(ValueError):
            links.parse_input(url)
    assert calls == ["https://b23.tv/share", "https://xhslink.com/share"]


def test_youtube_login_checks_and_exports_only_youtube_cookies(monkeypatch):
    from app.sources import auth

    saved = {}
    monkeypatch.setattr(auth, "write_private_cookie", lambda path, value: saved.update({path.name: value}))
    assert not auth._check_youtube({"__Secure-3PAPISID": "dummy-google"}, {})
    assert auth._check_youtube({"LOGIN_INFO": "dummy-youtube"}, {})
    auth.PlatformAuthManager("youtube")._save_cookies([
        {"domain": ".youtube.com", "name": "LOGIN_INFO", "value": "dummy-youtube"},
        {"domain": ".google.com", "name": "SID", "value": "dummy-google"},
        {"domain": "youtube.com.example.org", "name": "SID", "value": "dummy-other"},
    ])
    assert len(saved) == 2
    assert all("dummy-youtube" in value for value in saved.values())
    assert all("dummy-google" not in value and "dummy-other" not in value for value in saved.values())
