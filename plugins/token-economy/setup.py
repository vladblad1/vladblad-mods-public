#!/usr/bin/env python3
"""Установка мода token-economy: то, что сам мод поставить не может.

Мод в Claude Code приносит программы и навыки, но не меняет общие настройки. Этот
установщик (запускать один раз и после каждого обновления мода):
  1. ~/.claude/settings.json: autoCompactWindow = 200000 (сжатие переписки на 200 тыс.)
     и разрешение писать заметки сессии в папку заметок без вопроса;
  2. Codex (если есть ~/.codex): подключает те же программы в ~/.codex/hooks.json через
     переходник codex/codex-hook.py и даёт Codex право писать в папку заметок
     (sandbox_workspace_write.writable_roots в ~/.codex/config.toml);
  3. ищет в CLAUDE.md и AGENTS.md старое правило «переезжать в новую сессию» и печатает,
     где оно, — само не правит.
Перед каждой правкой файла кладёт копию рядом: <файл>.token-economy-backup.

    python3 setup.py            # поставить или обновить
    python3 setup.py --check    # только показать, что будет сделано
    python3 setup.py --remove   # убрать записи мода из Codex (настройки Claude не трогает)
"""
import argparse
import json
import os
import re
import shlex
import shutil
import sys
from pathlib import Path

HOME = Path.home()
HERE = Path(__file__).resolve().parent
MARK = "token-economy/codex/codex-hook.py"
NOTES = os.environ.get("SESSION_NOTES_DIR", "~/.session-notes")

# (событие, маска Claude, маска Codex, программа и её аргументы)
CODEX_HOOKS = [
    ("PreToolUse", "Read", None, "read-repeat-guard.py pre"),
    ("PreToolUse", "mcp__.*__(computer|browser_batch|app_screenshot|computer_batch|app_batch)", None, "screenshot-guard.py"),
    ("PreToolUse", "Bash", None, "loop-guard.py"),
    ("PostToolUse", "Read", None, "read-repeat-guard.py post"),
    ("PreCompact", None, None, "read-repeat-guard.py compact"),
    ("PreCompact", None, None, "session-note.py"),
    ("UserPromptSubmit", None, None, "session-note.py"),
    ("SessionStart", None, "compact", "reply-language.py"),
    ("SessionStart", None, "compact", "session-note.py"),
]


def plugin_root():
    """Папка мода с постоянным адресом: копия каталога Claude, иначе там, где лежит этот файл."""
    stable = HOME / ".claude/plugins/marketplaces/vladblad-mods-public/plugins/token-economy"
    return stable if (stable / "codex/codex-hook.py").is_file() else HERE


def backup_write(path, text, dry):
    if dry:
        print(f"  [проба] записал бы {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, str(path) + ".token-economy-backup")
    path.write_text(text)


def setup_claude(dry):
    path = HOME / ".claude/settings.json"
    data = json.loads(path.read_text()) if path.exists() else {}
    changed = []
    if data.get("autoCompactWindow") != 200000:
        data["autoCompactWindow"] = 200000
        changed.append("сжатие переписки на 200 тыс.")
    notes = NOTES.rstrip("/")
    allow = data.setdefault("permissions", {}).setdefault("allow", [])
    for tool in ("Write", "Edit", "Read"):
        rule = f"{tool}({notes}/**)"
        if rule not in allow:
            allow.append(rule)
            changed.append(f"разрешение {rule}")
    if changed:
        backup_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", dry)
        print("Claude Code: " + "; ".join(changed))
    else:
        print("Claude Code: всё уже стоит")


def codex_entries(root):
    adapter = root / "codex/codex-hook.py"
    out = {}
    for event, claude_matcher, codex_matcher, script in CODEX_HOOKS:
        name, *args = script.split()
        cmd = ["python3", str(adapter), "--event", event]
        if claude_matcher:
            cmd += ["--matcher", claude_matcher]
        cmd += ["--script", name, *args]
        group = {"hooks": [{"type": "command", "command": shlex.join(cmd), "timeout": 10}]}
        if codex_matcher:
            group = {"matcher": codex_matcher, **group}
        out.setdefault(event, []).append(group)
    return out


def strip_mod(hooks):
    """Убрать прежние записи мода (по метке в команде), пустые группы — тоже."""
    clean = {}
    for event, groups in hooks.items():
        kept = []
        for group in groups:
            items = [h for h in group.get("hooks", []) if MARK not in h.get("command", "")]
            if items:
                kept.append({**group, "hooks": items})
        if kept:
            clean[event] = kept
    return clean


def setup_codex(dry, remove):
    base = HOME / ".codex"
    if not base.is_dir():
        print("Codex: папки ~/.codex нет — пропускаю")
        return
    path = base / "hooks.json"
    data = json.loads(path.read_text()) if path.exists() and path.read_text().strip() else {"hooks": {}}
    hooks = strip_mod(data.get("hooks") or {})
    if not remove:
        for event, groups in codex_entries(plugin_root()).items():
            hooks.setdefault(event, []).extend(groups)
    data["hooks"] = hooks
    backup_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", dry)
    print("Codex: записи мода убраны" if remove else
          f"Codex: записи мода поставлены ({len(CODEX_HOOKS)} программ) — при первом запуске Codex попросит их одобрить")
    if remove:
        return
    config = base / "config.toml"
    text = config.read_text() if config.exists() else ""
    notes = str(Path(NOTES).expanduser())
    if notes in text:
        print("Codex: папка заметок уже разрешена")
    elif re.search(r"^\[sandbox_workspace_write\]", text, re.M):
        print(f"Codex: в config.toml уже есть [sandbox_workspace_write] — допиши в writable_roots папку {notes} сам")
    else:
        block = f'\n[sandbox_workspace_write]\nwritable_roots = ["{notes}"]\n'
        backup_write(config, text.rstrip("\n") + "\n" + block, dry)
        print(f"Codex: разрешил писать заметки в {notes}")


def find_old_rules():
    """Старое правило «переезжать в новую сессию» спорит с модом: показать, где оно."""
    pattern = re.compile(r"(нов(ую|ой) сесси|new session|handoff|хендофф|переезд)", re.I)
    places = [HOME / ".claude/CLAUDE.md", HOME / ".codex/AGENTS.md", Path.cwd() / "CLAUDE.md", Path.cwd() / "AGENTS.md"]
    found = []
    for path in places:
        if path.is_file():
            for number, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
                if pattern.search(line):
                    found.append(f"  {path}:{number}: {line.strip()[:160]}")
    if found:
        print("Проверь эти строки: если они велят переезжать в новую сессию вместо сжатия — убери их:")
        print("\n".join(found))
    else:
        print("Старых правил о переезде в новую сессию не нашёл")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="ничего не менять, только показать")
    parser.add_argument("--remove", action="store_true", help="убрать записи мода из Codex")
    args = parser.parse_args()
    if sys.version_info < (3, 8):
        sys.exit("Нужен Python 3.8 или новее")
    if not args.remove:
        setup_claude(args.check)
    setup_codex(args.check, args.remove)
    if not args.remove:
        find_old_rules()
    return 0


if __name__ == "__main__":
    sys.exit(main())
