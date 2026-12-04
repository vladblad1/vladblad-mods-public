#!/usr/bin/env python3
"""Установка мода token-economy: то, что сам мод поставить не может.

Мод в Claude Code приносит программы и навыки, но не меняет общие настройки. Без Claude Code
(только Codex) установщик запускают из скачанной копии хранилища: её не удалять. Этот
установщик (запускать один раз и после каждого обновления мода):
  1. ~/.claude/settings.json (если папки ~/.claude нет — пропускает): autoCompactWindow = 200000 (сжатие переписки на 200 тыс.)
     и разрешение писать заметки (Edit и Read) сессии в папку заметок без вопроса;
  2. Codex (если есть ~/.codex): подключает те же программы в ~/.codex/hooks.json через
     переходник codex/codex-hook.py и даёт Codex право писать в папку заметок
     (sandbox_workspace_write.writable_roots в ~/.codex/config.toml) и ставит навыки мода
     ярлыками в ~/.agents/skills (одноимённый навык не от мода не трогает);
  3. ищет в CLAUDE.md и AGENTS.md старое правило «переезжать в новую сессию» и печатает,
     где оно, — само не правит.
Перед первой правкой файла кладёт копию рядом: <файл>.token-economy-backup (повторные запуски
её не перезаписывают). Папки настроек берёт из CLAUDE_CONFIG_DIR и CODEX_HOME, если они заданы.

    python3 setup.py            # поставить или обновить
    python3 setup.py --check    # только показать, что будет сделано
    python3 setup.py --remove   # убрать записи и навыки мода из Codex (настройки Claude не трогает)
"""
import argparse
import json
import os
import re
import shlex
import shutil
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
DEFAULT_NOTES = "~/.session-notes"


def notes_dir():
    """Папка заметок: из окружения, иначе из env в настройках Claude, иначе по умолчанию."""
    if os.environ.get("SESSION_NOTES_DIR"):
        return os.environ["SESSION_NOTES_DIR"]
    try:
        env = json.loads((CLAUDE_HOME / "settings.json").read_text(encoding="utf-8")).get("env") or {}
    except (OSError, ValueError, AttributeError):
        env = {}
    return env.get("SESSION_NOTES_DIR") or DEFAULT_NOTES


NOTES = notes_dir()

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
    stable = CLAUDE_HOME / "plugins/marketplaces/vladblad-mods-public/plugins/token-economy"
    return stable if (stable / "codex/codex-hook.py").is_file() else HERE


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


def setup_claude(dry):
    # ~/.claude/state создаёт и сам мод в Codex — Claude Code узнаём по его настройкам или модам
    if not (CLAUDE_HOME / "settings.json").exists() and not (CLAUDE_HOME / "plugins").is_dir():
        print(f"Claude Code не найден в {CLAUDE_HOME} — пропускаю")
        return
    path = CLAUDE_HOME / "settings.json"
    data = json.loads(read(path) or "{}")
    changed = []
    if data.get("autoCompactWindow") != 200000:
        data["autoCompactWindow"] = 200000
        changed.append("сжатие переписки на 200 тыс.")
    notes = NOTES.rstrip("/")
    allow = data.setdefault("permissions", {}).setdefault("allow", [])
    stale = f"Write({notes}/**)"  # ставили до 1.0.3; Claude такие правила не применяет (их покрывает Edit)
    if stale in allow:
        allow.remove(stale)
        changed.append(f"убрано лишнее {stale}")
    for tool in ("Edit", "Read"):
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
        slow = name == "session-note.py"  # заметка пишется дольше остальных
        # маску Claude переходник берёт сам по имени программы: в команде нет скобок и |
        tail = ["--event", event, "--timeout", "18" if slow else "9"]
        if NOTES != DEFAULT_NOTES:  # Codex не видит env из настроек Claude — передаём папку сами
            tail += ["--notes", Path(NOTES).expanduser().as_posix()]
        tail += ["--script", name, *args]
        if os.name == "nt":  # без пути с пробелами: оболочки Windows понимают его по-разному
            line = subprocess.list2cmdline(["python", adapter.as_posix(), *tail])
        else:
            line = shlex.join(["python3", adapter.as_posix(), *tail])
        group = {"hooks": [{"type": "command", "command": line, "timeout": 20 if slow else 10}]}
        if codex_matcher:
            group = {"matcher": codex_matcher, **group}
        out.setdefault(event, []).append(group)
    return out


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
            if items:
                kept.append({**group, "hooks": items})
        if kept:
            clean[event] = kept
    return clean


def setup_codex(dry, remove):
    base = CODEX_HOME
    if not base.is_dir():
        if remove:
            setup_codex_skills(dry, remove)
        print(f"Codex: папки {base} нет — пропускаю (сначала запусти Codex один раз, потом этот установщик)")
        return
    path = base / "hooks.json"
    data = json.loads(read(path).strip() or '{"hooks": {}}')
    hooks = strip_mod(data.get("hooks") or {})
    if not remove:
        for event, groups in codex_entries(plugin_root()).items():
            hooks.setdefault(event, []).extend(groups)
    data["hooks"] = hooks
    backup_write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", dry)
    print("Codex: записи мода убраны" if remove else
          f"Codex: записи мода поставлены ({len(CODEX_HOOKS)} программ) — при первом запуске Codex попросит их одобрить")
    setup_codex_skills(dry, remove)
    if remove:
        return
    setup_codex_notes(base / "config.toml", dry)


SKILL_MARK = ".token-economy-skill"  # метка в папке навыка, скопированной вместо ярлыка (Windows)


def is_mod_skill(link):
    """Навык ставил мод: ярлык ведёт в skills мода из vladblad-mods-public или папка с меткой мода."""
    if link.is_symlink():
        try:
            target = Path(os.readlink(link)).as_posix()
        except OSError:
            return False
        return "vladblad-mods-public/plugins/token-economy/skills/" in target or \
            Path(os.path.realpath(link)).parent == (plugin_root() / "skills").resolve()
    return link.is_dir() and (link / SKILL_MARK).is_file()


def drop(link):
    if link.is_symlink() or link.is_file():
        link.unlink()
    else:
        shutil.rmtree(link)


def setup_codex_skills(dry, remove):
    """Навыки мода для Codex: ярлыки в ~/.agents/skills. Чужую папку или чужой ярлык с тем же именем не трогаем."""
    base = HOME / ".agents/skills"
    if remove:  # все навыки мода, в том числе убранные из новой версии
        for link in sorted(base.iterdir()) if base.is_dir() else []:
            if is_mod_skill(link):
                if not dry:
                    drop(link)
                print(f"Codex: навык {link.name} убран")
        return
    source = plugin_root() / "skills"
    for skill in sorted(p.name for p in source.iterdir() if (p / "SKILL.md").is_file()):
        link, want = base / skill, (source / skill).resolve()
        if link.exists() or link.is_symlink():
            if not is_mod_skill(link):
                print(f"Codex: навык {skill} уже есть в {base} (не от мода) — не трогаю")
                continue
            if link.is_symlink() and Path(os.path.realpath(link)) == want:
                continue
        if dry:
            print(f"  [проба] поставил бы навык {skill} в {base}")
            continue
        base.mkdir(parents=True, exist_ok=True)
        if link.exists() or link.is_symlink():
            drop(link)  # Windows не даёт подменить ярлык папки переименованием
        try:
            link.symlink_to(want, target_is_directory=True)
        except OSError:  # Windows без прав на ярлыки: копия с меткой, обновляется повторным запуском
            shutil.copytree(want, link)
            (link / SKILL_MARK).write_text("ставит и убирает setup.py мода token-economy\n", encoding="utf-8")
        print(f"Codex: навык {skill} поставлен")


def setup_codex_notes(config, dry):
    """Дать Codex право писать заметки: папка заметок в sandbox_workspace_write.writable_roots."""
    try:
        import tomllib
    except ImportError:  # Python до 3.11: проверить файл нечем — не трогаем
        tomllib = None
    text = read(config)
    notes = Path(NOTES).expanduser().as_posix()
    manual = f"Codex: допиши в {config}, в [sandbox_workspace_write] writable_roots, папку {notes} сам"
    if tomllib is None:
        print("Codex: Python старше 3.11 не умеет проверять config.toml — не трогаю. " + manual)
        return
    try:
        current = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        print(f"Codex: {config} не читается как TOML — не трогаю. " + manual)
        return
    table = (current or {}).get("sandbox_workspace_write")
    roots = table.get("writable_roots") if isinstance(table, dict) else None
    if roots is not None and any(Path(r).expanduser().as_posix() == notes for r in roots if isinstance(r, str)):
        print("Codex: папка заметок уже разрешена")
        return
    if table is None and "sandbox_workspace_write" not in text and not re.search(r"^\s*\[\s*sandbox_workspace_write\s*\]", text, re.M):
        new = text.rstrip("\n") + ("\n\n" if text.strip() else "") + \
            f"[sandbox_workspace_write]\nwritable_roots = [{json.dumps(notes, ensure_ascii=False)}]\n"
    else:
        print(manual)
        return
    try:
        roots = tomllib.loads(new)["sandbox_workspace_write"]["writable_roots"]
        assert notes in roots
    except (tomllib.TOMLDecodeError, KeyError, AssertionError):
        print("Codex: правка config.toml не прошла проверку — не трогаю. " + manual)
        return
    backup_write(config, new, dry)
    print(f"Codex: разрешил писать заметки в {notes}")


def find_old_rules():
    """Старое правило «переезжать в новую сессию» спорит с модом: показать, где оно."""
    pattern = re.compile(r"(нов(ую|ой) сесси|new session|handoff|хендофф|переезд)", re.I)
    places = [CLAUDE_HOME / "CLAUDE.md", CODEX_HOME / "AGENTS.md", Path.cwd() / "CLAUDE.md", Path.cwd() / "AGENTS.md"]
    found = []
    for path in places:
        if path.is_file():
            for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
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
