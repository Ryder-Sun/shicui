"""Title-based output directories with collision-safe moves."""
from pathlib import Path

from .titles import report_filename


def move_to_title(run_dir: Path, title: str) -> Path:
    run_dir = Path(run_dir)
    name = report_filename(title, "html")[:-5]
    # Existing title directories (including numbered duplicates) stay stable on resume.
    if run_dir.name == name or (run_dir.name.startswith(name + "（") and run_dir.name[len(name) + 1:-1].isdigit() and run_dir.name.endswith("）")):
        return run_dir
    number = 1
    while True:
        destination = run_dir.parent / (name if number == 1 else f"{name}（{number}）")
        try:
            destination.mkdir()
        except FileExistsError:
            number += 1
            continue
        try:
            # Replaces only the empty directory reserved by this invocation.
            run_dir.rename(destination)
        except BaseException:
            destination.rmdir()
            raise
        return destination


def moved_path(path: Path, old_dir: Path, new_dir: Path) -> Path:
    path = Path(path)
    try:
        return new_dir / path.relative_to(old_dir)
    except ValueError:
        return path
