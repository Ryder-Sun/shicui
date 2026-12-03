"""Build the validated ShiCui Agent Plugin ZIP from public package files."""
import argparse
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "agent-plugin"
FILES = (
    "plugin.json",
    "skills/shicui-video/SKILL.md",
    "skills/shicui-video/scripts/shicui.py",
    "com.doubao/assets/icon.png",
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?", default=ROOT / "dist/shicui-doubao-plugin.zip")
    output = parser.parse_args().output.resolve()
    if output.suffix.lower() != ".zip":
        parser.error("插件包扩展名必须为 .zip")
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, delete=False) as temporary:
        path = Path(temporary.name)
    try:
        with ZipFile(path, "w") as bundle:
            for name in FILES:
                source = PLUGIN / name
                if source.resolve() != source:
                    raise ValueError(f"插件包文件不能使用符号链接：{name}")
                entry = ZipInfo(name)
                entry.compress_type = ZIP_DEFLATED
                entry.external_attr = 0o100644 << 16
                bundle.writestr(entry, source.read_bytes())
        path.replace(output)
    finally:
        path.unlink(missing_ok=True)
    print(output)


if __name__ == "__main__":
    main()
