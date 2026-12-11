#!/usr/bin/env python3
"""Сверка установленного мода «Claude ↔ Codex Mirror» с исходниками этой копии каталога, без сети."""
import argparse
import json
import stat
import subprocess
import sys
from pathlib import Path, PurePosixPath

for _stream in (sys.stdout, sys.stderr):  # Windows: русский текст не должен ронять программу
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

REPO = Path(__file__).resolve().parents[1]
SOURCE = REPO / "plugins/codex-mirror"
MANIFEST = Path(".claude-plugin/plugin.json")
IGNORED_DIRS = {"__pycache__"}
IGNORED_FILES = {".in_use", ".DS_Store"}


def ignored(rel: Path) -> bool:
    return bool(IGNORED_DIRS & set(rel.parts)) or rel.name in IGNORED_FILES or rel.suffix == ".pyc"


def inventory(root: Path) -> set[Path]:
    """Только обычные файлы; ссылки и особые файлы — ошибка, по ним не ходим."""
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError(f"Expected a directory, not a file or link: {root}")
    files = set()
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            mode = path.lstat().st_mode
            rel = path.relative_to(root)
            if stat.S_ISDIR(mode):
                if not ignored(rel):
                    pending.append(path)
            elif stat.S_ISREG(mode):
                if not ignored(rel):
                    files.add(rel)
            else:
                raise ValueError(f"Link or special file: {rel}")
    return files


def source_files() -> set[Path]:
    """Файлы мода по git (в том числе ещё не сохранённые, без игнорируемых); без git — опись папки."""
    try:
        out = subprocess.run(["git", "-C", str(REPO), "ls-files", "-co", "--exclude-standard", "-z",
                              "--", "plugins/codex-mirror"], capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return inventory(SOURCE)
    files = set()
    for raw in filter(None, out.decode("utf-8").split("\0")):
        rel = Path(*PurePosixPath(raw).parts[2:])
        if (SOURCE / rel).is_file() and not ignored(rel):
            files.add(rel)
    return files


def compare(installed: Path) -> None:
    actual = inventory(installed)
    if installed.samefile(SOURCE):
        raise ValueError("Supply the active installation, not this checkout.")
    expected = source_files()
    version = json.loads((SOURCE / MANIFEST).read_bytes())["version"]
    errors = []
    for name in sorted(expected | actual):
        if name not in actual:
            errors.append(f"missing {name.as_posix()}")
        elif name not in expected:
            errors.append(f"unexpected {name.as_posix()}")
        else:
            data = (SOURCE / name).read_bytes()
            with (installed / name).open("rb") as copy:
                if copy.read(len(data) + 1) != data:
                    errors.append(f"changed {name.as_posix()}")
    if errors:
        raise ValueError(f"Files differ from Claude ↔ Codex Mirror {version}\n" + "\n".join(errors))
    print(f"PASS Claude ↔ Codex Mirror {version}: {len(expected)} files match this checkout")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installed", type=Path, help="папка установленного мода, которую показывает приложение")
    try:
        compare(parser.parse_args().installed)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"FAIL {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
