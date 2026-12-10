#!/usr/bin/env python3
"""Retire the pre-1.2 Codex adapter after native installation and hook review.

Run without options or with --check for a preview. Use --remove to apply.
No Claude settings, trust records, personal skills or notes are edited.
"""
import argparse
import json
import os
import shutil
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):  # Windows: русский текст не должен ронять программу
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

HOME = Path.home()
CLAUDE_HOME = Path(os.environ.get("CLAUDE_CONFIG_DIR") or HOME / ".claude").expanduser().absolute()
CODEX_HOME = Path(os.environ.get("CODEX_HOME") or HOME / ".codex").expanduser().absolute()
HERE = Path(__file__).resolve().parent
MARK = "token-economy/codex/codex-hook.py"
def read(path):
    return path.read_text(encoding="utf-8") if path.exists() else ""


def backup_write(path, text, dry):
    """Записать целиком или никак: сначала во временный файл рядом, потом подменить.
    Ярлык (symlink) не подменяется: пишем в файл, на который он указывает."""
    path = path.resolve()
    if read(path) == text:
        return
    if dry:
        print(f"  [проба] записал бы {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = Path(str(path) + ".token-economy-backup")
    if path.exists() and not backup.exists():
        part = Path(str(backup) + ".part")
        shutil.copy2(path, part)
        os.replace(part, backup)
    mode = path.stat().st_mode & 0o777 if path.exists() else None
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def is_mod(command):
    """Запись мода: команда запускает переходник мода и передаёт ему --script."""
    command = str(command).replace("\\", "/")
    return MARK in command and "--script" in command and "--event" in command


def strip_mod(hooks):
    """Убрать прежние записи мода (по метке в команде), пустые группы — тоже."""
    clean = {}
    for event, groups in hooks.items():
        kept = []
        for group in groups:
            items = [h for h in group.get("hooks", []) if not is_mod(h.get("command", ""))]
            if items or not group.get("hooks"):
                kept.append({**group, "hooks": items})
        if kept or not groups:
            clean[event] = kept
    return clean


SKILL_MARK = ".token-economy-skill"  # метка в папке навыка, скопированной вместо ярлыка (Windows)


def is_mod_skill(link):
    """Навык ставил мод: ярлык ведёт в skills мода из vladblad-mods-public или папка с меткой мода."""
    if link.is_symlink():
        try:
            target = Path(os.readlink(link)).as_posix()
        except OSError:
            return False
        return "vladblad-mods-public/plugins/token-economy/skills/" in target or \
            Path(os.path.realpath(link)).parent == (HERE / "skills").resolve()
    return link.is_dir() and (link / SKILL_MARK).is_file()



def preflight(hooks, dry):
    """Do not strand users who configured a custom notes directory at install time."""
    try:
        folder = json.loads(read(CLAUDE_HOME / "settings.json"))["env"]["SESSION_NOTES_DIR"]
    except (KeyError, TypeError, ValueError, OSError):
        folder = None
    current = os.environ.get("SESSION_NOTES_DIR") or folder or "~/.session-notes"
    previous = set()
    for groups in hooks.values():
        for group in groups:
            for hook in group.get("hooks", []):
                command = hook.get("command", "")
                if not is_mod(command):
                    continue
                args = shlex.split(command, posix=os.name != "nt")
                if "--notes" in args:
                    previous.add(args[args.index("--notes") + 1].strip('"'))
                else:
                    previous.add(str(current))
    for old in sorted(previous):
        print("Legacy notes directory:", old)
        if Path(old).expanduser().resolve() != Path(current).expanduser().resolve():
            sys.exit("Keep the old hooks. Set SESSION_NOTES_DIR in the client to match and retry.")
    if dry:
        return
    if not shutil.which("python3"):
        sys.exit("Keep the old hooks. Native hooks require python3.")
    check = subprocess.run(["python3", str(HERE / "codex/codex-hook.py"), "--event", "PreToolUse",
                            "--script", "loop-guard.py"], text=True, capture_output=True, timeout=15,
                           input=json.dumps({"tool_name": "exec_command",
                                             "tool_input": {"cmd": "while true; do sleep 2; done"}}))
    if check.returncode or '"deny"' not in check.stdout:
        sys.exit("Keep the old hooks. The new loop check did not run correctly.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="preview only (default)")
    mode.add_argument("--remove", action="store_true", help="retire legacy links and hooks")
    args = parser.parse_args()
    dry = not args.remove
    path = CODEX_HOME / "hooks.json"
    data = json.loads(read(path) or "{}")
    hooks = data.get("hooks", {})
    count = sum(is_mod(h.get("command", "")) for groups in hooks.values()
                for group in groups for h in group.get("hooks", []))
    if count or any(is_mod_skill(HOME / ".agents/skills" / key) for key in ("token-saving", "subagent-models")):
        preflight(hooks, dry)
    if count:
        data["hooks"] = strip_mod(hooks)
        backup_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", dry)
    print("Legacy Codex hooks", "to remove" if dry else "removed", count)
    for name in ("token-saving", "subagent-models"):
        link = HOME / ".agents/skills" / name
        if not is_mod_skill(link):
            continue
        if link.is_symlink():
            if not dry:
                link.unlink()
            print("Would unlink" if dry else "Unlinked", link)
        else:
            # Keep user edits to a legacy Windows copy outside skill discovery.
            target = HOME / ".token-economy-backups" / name
            if target.exists():
                sys.exit(f"Backup exists, move it before retrying: {target}")
            if not dry:
                target.parent.mkdir(exist_ok=True)
                link.rename(target)
            print("Would move" if dry else "Moved", link, "to", target)


if __name__ == "__main__":
    main()
