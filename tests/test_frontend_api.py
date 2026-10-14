import asyncio
import json

import httpx

from app import server
from app.db import Database


def test_app_and_inline_report_are_served_without_exposing_outside_files(monkeypatch, tmp_path):
    project = tmp_path / "project"
    web = project / "web"
    web.mkdir(parents=True)
    (web / "index.html").write_text("<html lang='zh-CN'>视萃</html>", encoding="utf-8")
    report_path = project / "report.html"
    report_path.write_text("<html lang='zh-CN'>真实报告</html>", encoding="utf-8")
    monkeypatch.setattr(server, "PROJECT_ROOT", project)
    db = Database(tmp_path / "index.sqlite3")
    monkeypatch.setattr(server, "db", db)
    job = db.create_job("链接", "https://www.douyin.com/video/1", "douyin")
    report = db.upsert_report(job["id"], {"title": "报告"}, report_path, project / "manifest.json")

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            assert "视萃" in (await client.get("/")).text
            response = await client.get(f"/api/v1/reports/{report['id']}/view")
            assert response.status_code == 200
            assert "真实报告" in response.text
            assert "attachment" not in response.headers.get("content-disposition", "")
            assert (await client.get("/api/v1/reports/missing/view")).status_code == 404
            report_path.unlink()
            assert (await client.get(f"/api/v1/reports/{report['id']}/view")).status_code == 410
            outside = tmp_path / "outside.html"
            outside.write_text("不应提供", encoding="utf-8")
            db.upsert_report(job["id"], {}, outside, project / "manifest.json")
            assert (await client.get(f"/api/v1/reports/{report['id']}/view")).status_code == 403

    asyncio.run(run())


def test_completed_cli_reports_are_indexed_once_without_changing_manifest(monkeypatch, tmp_path):
    run_dir = tmp_path / "output" / "douyin_saved"
    run_dir.mkdir(parents=True)
    (run_dir / "report.html").write_text("旧报告", encoding="utf-8")
    (run_dir / "transcript.txt").write_text("标题\nhttps://example.com\n\n[00:08] 原文", encoding="utf-8")
    manifest = run_dir / "manifest.json"
    original = json.dumps({"meta": {"platform": "douyin", "source_url": "https://example.com", "title": "本地报告"}, "analysis": {"one_liner": "结论"}, "extra": "保留"}, ensure_ascii=False)
    manifest.write_text(original, encoding="utf-8")
    db = Database(tmp_path / "index.sqlite3")
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(server, "OUTPUT_DIR", run_dir.parent)
    calls = []

    def render(meta, analysis, transcript, comments, cover, directory, models):
        calls.append(transcript)
        path = directory / "report.html"
        path.write_text("更新后的报告", encoding="utf-8")
        return path

    monkeypatch.setattr(server, "render_report", render)
    server._index_existing_reports()
    server._index_existing_reports()
    assert len(db.list_reports()) == 1
    assert db.list_jobs()[0]["status"] == "succeeded"
    assert calls == ["[00:08] 原文"]
    assert manifest.read_text(encoding="utf-8") == original
    db.delete_reports([db.list_reports()[0]["id"]])
    server._index_existing_reports()
    assert db.list_reports() == []
    assert (run_dir / "report.html").exists()
    assert manifest.read_text(encoding="utf-8") == original


def test_report_group_management_and_batch_download(monkeypatch, tmp_path):
    import io
    import zipfile

    db = Database(tmp_path / "groups.sqlite3")
    monkeypatch.setattr(server, "db", db)
    monkeypatch.setattr(server, "PROJECT_ROOT", tmp_path)
    reports = []
    for index in range(2):
        folder = tmp_path / str(index)
        folder.mkdir()
        path = folder / "report.html"
        path.write_text(f"报告{index}", encoding="utf-8")
        job = db.create_job("链接", f"https://example.com/{index}", "douyin")
        reports.append(db.upsert_report(job["id"], {"title": "学习方法"}, path, folder / "manifest.json"))

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            assert (await client.post("/api/v1/report-groups", json={"name": "  "})).status_code == 400
            response = await client.post("/api/v1/report-groups", json={"name": "我的收藏"})
            group_id = response.json()["id"]
            assert (await client.post("/api/v1/report-groups", json={"name": "我的收藏"})).status_code == 409
            ids = [r["id"] for r in reports]
            assert (await client.post("/api/v1/report-groups/move", json={"report_ids": [ids[0], "missing"], "group_id": group_id})).status_code == 404
            assert db.get_report(ids[0])["group_id"] is None  # Failed moves roll back the entire batch.
            assert (await client.post("/api/v1/report-groups/move", json={"report_ids": [ids[0]], "group_id": group_id})).status_code == 200
            assert (await client.post("/api/v1/report-groups/auto")).json()["grouped"] == 1
            assert db.get_report(ids[0])["group_id"] == group_id
            assert (await client.post("/api/v1/report-groups/auto")).json()["grouped"] == 0
            assert (await client.patch(f"/api/v1/report-groups/{group_id}", json={"name": "收藏"})).status_code == 200
            listing = (await client.get("/api/v1/reports")).json()
            assert next(g for g in listing["groups"] if g["id"] == group_id)["report_count"] == 1
            assert (await client.delete(f"/api/v1/report-groups/{group_id}")).status_code == 200
            assert db.get_report(ids[0])["group_id"] is None
            assert Database(db.path).get_report(ids[1])["group_id"] is not None
            response = await client.post("/api/v1/reports/batch-download", json={"report_ids": ids + [ids[0]]})
            assert response.status_code == 200
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                assert len(set(archive.namelist())) == 2
                assert {archive.read(name).decode() for name in archive.namelist()} == {"报告0", "报告1"}
            assert (await client.post("/api/v1/reports/batch-download", json={"report_ids": ["missing"]})).status_code == 404
            (tmp_path / "0" / "report.html").unlink()
            assert (await client.post("/api/v1/reports/batch-download", json={"report_ids": ids})).status_code == 410
            assert (tmp_path / "1" / "report.html").exists()

    asyncio.run(run())


def test_deleting_reports_preserves_sources_and_is_atomic(monkeypatch, tmp_path):
    db = Database(tmp_path / 'index.sqlite3')
    monkeypatch.setattr(server, 'db', db)
    monkeypatch.setattr(server, 'PROJECT_ROOT', tmp_path)
    group = db.save_report_group('删除测试')
    ids = []
    for index in range(3):
        folder = tmp_path / str(index)
        folder.mkdir()
        (folder / 'report.html').write_text(f'<html>报告{index}</html>')
        (folder / 'transcript.txt').write_text('原文')
        (folder / 'video.mp4').write_bytes(b'video')
        job = db.create_job('链接', f'https://example.com/{index}', 'douyin')
        report = db.upsert_report(job['id'], {'title': '自媒体创作'}, folder / 'report.html', folder / 'manifest.json')
        ids.append(report['id'])
    db.move_reports(ids, group)
    item = db.upsert_library_item({'platform_item_id': 'source', 'report_id': ids[0], 'analysis_status': 'completed'})

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            assert (await client.post('/api/v1/reports/batch-delete', json={'report_ids': [ids[0], 'missing']})).status_code == 404
            assert db.get_report(ids[0]) is not None
            assert (await client.delete(f'/api/v1/reports/{ids[0]}')).json()['deleted'] == 1
            assert db.get_report(ids[0]) is None
            assert next(g for g in db.list_report_groups() if g['id'] == group)['report_count'] == 2
            assert db.reports_in_group(group)[0]['id'] in ids[1:]
            for suffix in ('', '/view', '/download'):
                assert (await client.get(f'/api/v1/reports/{ids[0]}{suffix}')).status_code == 404
            assert ids[0] not in (await client.get(f'/api/v1/reports/{ids[1]}/view')).text
            assert db.get_job(db.get_report(ids[1])['job_id']) is not None
            remaining_item = next(i for i in db.list_library_items() if i['id'] == item['id'])
            assert remaining_item['report_id'] is None
            assert (await client.post('/api/v1/reports/batch-delete', json={'report_ids': ids[1:] + [ids[1]]})).json()['deleted'] == 2
            assert db.list_reports() == []
            assert Database(db.path).list_reports() == []
            assert (await client.post('/api/v1/reports/batch-delete', json={'report_ids': []})).status_code == 422
            assert (await client.delete(f'/api/v1/reports/{ids[0]}')).status_code == 404
            for index in range(3):
                assert (tmp_path / str(index) / 'report.html').is_file()
                assert (tmp_path / str(index) / 'transcript.txt').read_text() == '原文'
                assert (tmp_path / str(index) / 'video.mp4').read_bytes() == b'video'
    asyncio.run(run())
