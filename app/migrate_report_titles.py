"""One-time migration of saved report folders; preserves manifest contents."""
import json
import sqlite3
from datetime import datetime
from pathlib import Path

from .config import OUTPUT_DIR, DATABASE_PATH
from .report_directories import move_to_title, moved_path


def migrate(output: Path = OUTPUT_DIR, database: Path = DATABASE_PATH) -> list[dict]:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup_dir = output / '.backups'
    if not backup_dir.is_dir():
        backup_dir.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(database) as conn:
        conn.row_factory = sqlite3.Row
        if conn.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running','pausing','cancelling') LIMIT 1").fetchone():
            raise RuntimeError('存在进行中的任务，请先暂停服务和任务再迁移')
        with sqlite3.connect(backup_dir / f'index-before-title-migration-{stamp}.sqlite3') as backup:
            conn.backup(backup)
        mapping = []
        for manifest_path in sorted(output.glob('*/manifest.json')):
            old = manifest_path.parent
            if old.is_symlink():
                continue
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            title = manifest.get('meta', {}).get('title')
            if not title:
                continue
            new = move_to_title(old, title)
            if new == old:
                continue
            try:
                with conn:
                    for row in conn.execute('SELECT id,run_dir,report_path,manifest_path FROM reports WHERE run_dir=?', (str(old),)).fetchall():
                        conn.execute('UPDATE reports SET run_dir=?,report_path=?,manifest_path=? WHERE id=?', (str(new), str(moved_path(Path(row['report_path']), old, new)), str(moved_path(Path(row['manifest_path']), old, new)), row['id']))
                    conn.execute('UPDATE jobs SET run_dir=? WHERE run_dir=?', (str(new), str(old)))
            except BaseException:
                new.rename(old)
                raise
            # The repository keeps this exact sample path for compatibility.
            if old.name == 'douyin_20261005_142607':
                old.symlink_to(new.name, target_is_directory=True)
            mapping.append({'old': str(old), 'new': str(new)})
            (backup_dir / f'title-migration-{stamp}.json').write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding='utf-8')
    return mapping


if __name__ == '__main__':
    result = migrate()
    print(f'已迁移 {len(result)} 个报告目录；索引备份和目录对照保存在 output/.backups。')
