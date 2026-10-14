import json
from pathlib import Path

from app.db import Database
from app.migrate_report_titles import migrate
from app.report_directories import move_to_title, moved_path


def test_title_directories_clean_names_and_preserve_duplicate_content(tmp_path):
    first = tmp_path / 'first'
    second = tmp_path / 'second'
    first.mkdir(); second.mkdir()
    (first / 'report.html').write_text('第一份')
    (second / 'report.html').write_text('第二份')
    dest = move_to_title(first, '标题/方法：测试')
    duplicate = move_to_title(second, '标题/方法：测试')
    assert dest.name == '标题_方法：测试'
    assert duplicate.name == '标题_方法：测试（2）'
    assert (dest / 'report.html').read_text() == '第一份'
    assert (duplicate / 'report.html').read_text() == '第二份'
    assert move_to_title(duplicate, '标题/方法：测试') == duplicate
    assert moved_path(first / 'report.html', first, dest) == dest / 'report.html'
    assert moved_path(tmp_path / 'outside.html', first, dest) == tmp_path / 'outside.html'
    long = tmp_path / 'long'; long.mkdir()
    assert len(move_to_title(long, '长标题' * 100).name.encode()) <= 180


def test_migration_preserves_ids_manifest_deleted_state_and_old_paths(tmp_path):
    output = tmp_path / 'output'; output.mkdir()
    database = output / 'index.sqlite3'
    db = Database(database)
    ids = []
    originals = {}
    for index in range(2):
        folder = output / ('douyin_20261005_142607' if index == 0 else f'douyin_old_{index}'); folder.mkdir()
        manifest = json.dumps({'meta': {'title': '同名标题'}, 'analysis': {'one_liner': '分析'}, 'unknown': '保留'}, ensure_ascii=False)
        (folder / 'manifest.json').write_text(manifest)
        (folder / 'report.html').write_text(f'报告{index}')
        job = db.create_job('链接', f'https://example.com/{index}', 'douyin')
        db.update_job(job['id'], status='succeeded', run_dir=str(folder))
        report = db.upsert_report(job['id'], {'title': '同名标题'}, folder / 'report.html', folder / 'manifest.json')
        ids.append(report['id']); originals[folder] = manifest
    db.delete_reports([ids[1]])
    mappings = migrate(output, database)
    assert len(mappings) == 2
    assert db.get_report(ids[0])['run_dir'] == str(output / '同名标题')
    assert db.get_report(ids[1]) is None
    for old, original in originals.items():
        if old.name == 'douyin_20261005_142607':
            assert old.is_symlink()
            assert (old / 'manifest.json').read_text() == original
        else:
            assert not old.exists()
        new = next(Path(item['new']) for item in mappings if item['old'] == str(old))
        assert (new / 'manifest.json').read_text() == original
    for job in db.list_jobs():
        assert Path(job['run_dir']).name.startswith('同名标题')
        assert Path(job['run_dir']).is_dir()
    assert migrate(output, database) == []
    assert list((output / '.backups').glob('*.sqlite3'))
