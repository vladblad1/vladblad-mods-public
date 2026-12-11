"""Compare an installed Clear Writing directory with this checkout, offline."""
import argparse
import json
import stat
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "plugins/clear-writing"
MANIFEST = Path(".claude-plugin/plugin.json")


def inventory(root):
    """Walk regular files only. Never follow plugin links or open special files."""
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError(f"Expected a directory, not a file or link: {root}")
    files = set()
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                pending.append(path)
            elif stat.S_ISREG(mode):
                files.add(path.relative_to(root))
            else:
                raise ValueError(f"Link or special file: {path.relative_to(root)}")
    return files


def compare(installed):
    expected = inventory(SOURCE)
    actual = inventory(installed)
    if installed.samefile(SOURCE):
        raise ValueError("Supply the active installation, not this checkout.")
    version = json.loads((SOURCE / MANIFEST).read_bytes())["version"]
    errors = []
    for name in sorted(expected | actual):
        if name not in actual:
            errors.append(f"missing {name}")
        elif name not in expected:
            errors.append(f"unexpected {name}")
        else:
            data = (SOURCE / name).read_bytes()
            with (installed / name).open("rb") as copy:
                if copy.read(len(data) + 1) != data:
                    errors.append(f"changed {name}")
    if errors:
        raise ValueError(f"Files differ from Clear Writing {version}\n" + "\n".join(errors))
    print(f"PASS Clear Writing {version}: {len(expected)} files match this checkout")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installed", type=Path, help="active plugin directory reported by the app")
    try:
        compare(parser.parse_args().installed)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"FAIL {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
