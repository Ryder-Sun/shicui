import asyncio
import json

import httpx

from app import server
from app.db import Database


def test_analysis_goal_is_validated_and_saved_for_each_job(monkeypatch, tmp_path):
    db = Database(tmp_path / 'jobs.sqlite3')
    with db.connect() as conn:
        conn.execute("UPDATE wallet SET available=0 WHERE id='default'")
    monkeypatch.setattr(server, 'db', db)
    from app import sources
    monkeypatch.setattr(sources, 'parse_input', lambda value: ('douyin', value, value))
    queued = []

    async def enqueue(job_id):
        queued.append(job_id)

    monkeypatch.setattr(server.job_manager, 'enqueue', enqueue)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            response = await client.post('/api/v1/jobs', json={'urls': ['https://example.com/1', 'https://example.com/2'], 'analysis_goal': '  整理新手步骤  '})
            assert response.status_code == 202
            jobs = response.json()['jobs']
            assert len(jobs) == 2
            assert all(db.get_job(job['id'])['analysis_goal'] == '整理新手步骤' for job in jobs)
            assert len(queued) == 2
            assert db.get_wallet()["available"] == 0
            assert (await client.post('/api/v1/jobs', json={'text': '链接', 'analysis_goal': '字' * 2001})).status_code == 422
            assert len(db.list_jobs()) == 2
    asyncio.run(run())


def test_topic_endpoint_uses_entire_group_and_rejects_missing_data(monkeypatch, tmp_path):
    db = Database(tmp_path / 'groups.sqlite3')
    monkeypatch.setattr(server, 'db', db)
    monkeypatch.setattr(server, 'PROJECT_ROOT', tmp_path)
    group_id = db.save_report_group('学习方法')
    ids, manifests = [], []
    calls = []

    def generate(group, sources):
        calls.append([source['report']['id'] for source in sources])
        assert all(source['analysis']['one_liner'] for source in sources)
        return {'group_id': group['id'], 'title': '学习方法：专题综述', 'markdown': '# 综述'}

    monkeypatch.setattr(server, 'generate_topic_summary', generate)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            assert (await client.post('/api/v1/report-groups/missing/summary')).status_code == 404
            assert (await client.post(f'/api/v1/report-groups/{group_id}/summary')).status_code == 422
            for index in range(2):
                folder = tmp_path / str(index)
                folder.mkdir()
                manifest = folder / 'manifest.json'
                manifest.write_text(json.dumps({'analysis': {'one_liner': f'观点{index}'}}))
                manifests.append(manifest)
                job = db.create_job('链接', f'https://example.com/{index}', 'douyin')
                report = db.upsert_report(job['id'], {'title': f'报告{index}'}, folder / 'report.html', manifest)
                ids.append(report['id'])
            db.move_reports(ids, group_id)
            response = await client.post(f'/api/v1/report-groups/{group_id}/summary')
            assert response.status_code == 200
            assert set(calls[0]) == set(ids)
            assert response.json()['markdown'] == '# 综述'
            manifests[0].unlink()
            assert (await client.post(f'/api/v1/report-groups/{group_id}/summary')).status_code == 410
            assert len(calls) == 1
    asyncio.run(run())
