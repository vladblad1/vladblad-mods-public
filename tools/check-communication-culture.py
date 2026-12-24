"""Compare an installed Communication Culture directory with this checkout, offline."""
import argparse
import json
import stat
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

SOURCE = Path(__file__).resolve().parents[1] / "plugins/communication-culture"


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


def claude_session_marker(installed, name):
    """Recognize only the small per-process JSON records written by Claude Code."""
    if name.parent != Path(".in_use") or not name.name.isascii() or not name.name.isdecimal():
        return False
    if installed.parts[-6:-1] != (".claude", "plugins", "cache", "vladblad-mods-public", SOURCE.name):
        return False
    if (installed / name).stat().st_size > 512:
        return False
    try:
        record = json.loads((installed / name).read_bytes())
    except (UnicodeError, ValueError, RecursionError):
        return False
    return (isinstance(record, dict) and set(record) == {"pid", "procStart"}
            and type(record["pid"]) is int and record["pid"] > 0 and str(record["pid"]) == name.name
            and isinstance(record["procStart"], str) and bool(record["procStart"]))


def compare(installed):
    expected = inventory(SOURCE)
    actual = inventory(installed)
    if installed.samefile(SOURCE):
        raise ValueError("Supply the active installation, not this checkout.")
    manifests = [json.loads((SOURCE / f".{client}-plugin/plugin.json").read_bytes())
                 for client in ("claude", "codex")]
    version = manifests[0]["version"]
    if any(m["name"] != SOURCE.name or m["version"] != version for m in manifests):
        raise ValueError("Checkout plugin names or versions disagree")
    errors = []
    markers = 0
    for name in sorted(expected | actual):
        if name not in actual:
            errors.append(f"missing {name}")
        elif name not in expected and claude_session_marker(installed, name):
            markers += 1
        elif name not in expected:
            errors.append(f"unexpected {name}")
        else:
            data = (SOURCE / name).read_bytes()
            with (installed / name).open("rb") as copy:
                if copy.read(len(data) + 1) != data:
                    errors.append(f"changed {name}")
    if errors:
        raise ValueError(f"Files differ from Communication Culture {version}\n" + "\n".join(errors))
    if markers:
        print(f"Claude Code session markers (separate from package): {markers}")
    print(f"PASS Communication Culture {version}: {len(expected)} files match this checkout")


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
