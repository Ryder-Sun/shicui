import asyncio
import io
import json
import zipfile

import httpx
import yaml

from app import server
from app.db import Database


def test_group_skill_contains_all_sources_and_valid_entrypoint(monkeypatch, tmp_path):
    db = Database(tmp_path / 'index.sqlite3')
    monkeypatch.setattr(server, 'db', db)
    monkeypatch.setattr(server, 'PROJECT_ROOT', tmp_path)
    group_id = db.save_report_group('学习："方法"')
    for i in range(3):
        folder = tmp_path / str(i)
        folder.mkdir()
        html = folder / 'report.html'
        html.write_text(f'完整报告{i}')
        manifest = folder / 'manifest.json'
        manifest.write_text(json.dumps({'analysis': {'one_liner': f'观点{i}', 'knowledge': {'knowledge_cards': [{'title': '方法', 'when_to_apply': '复习时', 'answer': '间隔复习', 'action': '安排复习'}]}}}))
        (folder / 'transcript.txt').write_text(f'[00:10] 原文{i}')
        job = db.create_job('链接', f'https://example.com/{i}', 'douyin')
        report = db.upsert_report(job['id'], {'title': '同名报告'}, html, manifest)
        if i < 2:
            db.move_reports([report['id']], group_id)
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            response = await client.post(f'/api/v1/report-groups/{group_id}/skill')
            assert response.status_code == 200
            assert response.headers['content-type'] == 'application/zip'
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                names = archive.namelist()
                prefix = names[0].split('/')[0]
                assert len([n for n in names if n.endswith('-transcript.txt')]) == 2
                assert len([n for n in names if n.endswith('-report.html')]) == 2
                assert not any('report-003' in n for n in names)
                skill = archive.read(f'{prefix}/SKILL.md').decode()
                metadata = yaml.safe_load(skill.split('---', 2)[1])
                assert metadata['name'] == prefix
                assert '学习' in metadata['description']
                playbook = archive.read(f'{prefix}/references/playbook.md').decode()
                assert '安排复习' in playbook
                transcripts = {archive.read(f'{prefix}/references/report-{number:03d}-transcript.txt').decode() for number in (1, 2)}
                assert transcripts == {'[00:10] 原文0', '[00:10] 原文1'}
                for path in ('references/index.md', 'references/playbook.md'):
                    assert f'{prefix}/{path}' in names
            (tmp_path / '0' / 'transcript.txt').unlink()
            response = await client.post(f'/api/v1/report-groups/{group_id}/skill')
            assert response.status_code == 410
            assert '原文稿' in response.json()['detail']
            empty = db.save_report_group('空分组')
            assert (await client.post(f'/api/v1/report-groups/{empty}/skill')).status_code == 400
            assert (await client.post('/api/v1/report-groups/missing/skill')).status_code == 404
            (tmp_path / '0' / 'transcript.txt').symlink_to(tmp_path.parent / 'outside.txt')
            assert (await client.post(f'/api/v1/report-groups/{group_id}/skill')).status_code == 403
    asyncio.run(run())
