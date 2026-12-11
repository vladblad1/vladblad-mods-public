#!/usr/bin/env python3
"""Зеркало Claude ↔ Codex: вход мода.

codex-mirror.py session-start --host claude|codex   вход проверки начала сессии (JSON с `cwd`)
codex-mirror.py sync [--project PATH] [--quiet]     прогон руками
codex-mirror.py status                              где состояние, какие слои, хвост журнала
codex-mirror.py uninstall                           убрать запускатель и записи зеркала в проверках Codex

Первый прогон каждого слоя (общий и проект) только показывает план, пишет второй.
Этот файл должен читаться старым Python: проверка версии идёт до импорта модулей мода.
"""
import json
import sys

try:  # Windows: русский текст не должен ронять программу
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass
sys.dont_write_bytecode = True  # в папке мода не должно появляться __pycache__

MIN_PYTHON = (3, 11)


def hook_answer(text):
    """Ответ проверки начала сессии: строка видна человеку и агенту."""
    return {"systemMessage": text, "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}


def _old_python_exit():
    version = sys.version_info
    text = "нужен Python 3.11+, сейчас {}.{}.{}".format(version[0], version[1], version[2])
    if "session-start" in sys.argv[1:]:
        sys.stdout.write(json.dumps(hook_answer(text), ensure_ascii=False) + "\n")
        sys.exit(0)  # проверка начала сессии не должна мешать сессии
    sys.stderr.write(text + "\n")
    sys.exit(1)


if __name__ == "__main__" and tuple(sys.version_info[:2]) < MIN_PYTHON:
    _old_python_exit()

import argparse  # noqa: E402 — модули мода требуют Python 3.11+, поэтому после проверки версии
import copy  # noqa: E402
import os  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from codex_mirror import core, platform, projects, report, settings  # noqa: E402

LOCK_NAME = "mirror.lock"
LAUNCHER_FILES = ("launcher.py", "plugin-root.txt")
PROJECT_MARKS = (".claude", ".codex", ".agents", "CLAUDE.md", "AGENTS.md", ".mcp.json")
STATUS_LOG_LINES = 20


class GuardedMirror(core.Mirror):
    """Зеркало, которое не пишет пути этой машины в файлы, отслеживаемые git: их увидят коллеги."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.project = None
        marks = set()
        for path in (platform.home(), platform.state_dir()):
            for variant in (path, _resolved(path)):
                text = str(variant)
                if len(text) > 3:
                    marks.update({text, variant.as_posix(), text.replace("\\", "\\\\")})
        self._machine_marks = marks

    def write_text(self, path, text):
        rel = self._tracked_rel(path)
        if rel is not None and any(mark in text for mark in self._machine_marks):
            line = (f"{self.project.root.name}/{rel.as_posix()}: git отслеживает этот файл, а в новом тексте путь "
                    "этой машины — не пишу, перенесите правку руками")
            if self.dry_run:
                self.report.add("plan", f"не трону {path}: git отслеживает файл, а в новом тексте путь этой машины")
            else:
                self.report.add("write_error", line, once_key=f"tracked:{path}:{core.digest(text)}")
            return False
        return super().write_text(path, text)

    def _tracked_rel(self, path):
        if self.project is None or not self.project.in_git:
            return None
        try:
            rel = Path(path).relative_to(self.project.root)
        except ValueError:
            return None
        return rel if projects.is_tracked(self.project, rel) else None


def _resolved(path):
    try:
        return Path(path).resolve()
    except OSError:
        return Path(path)


def _layer_exists(layer):
    if layer.kind == "global":
        return layer.claude_root.is_dir() and layer.codex_root.is_dir()
    return any(os.path.lexists(layer.root / name) for name in PROJECT_MARKS)


def _sync_layer(mirror, layer):
    """Слой, который зеркало видит впервые, проходит пробно: только строки плана, отпечатки не запоминаются."""
    planned = mirror.state["planned"]
    if layer.key in planned:
        mirror.sync_layer(layer)
        return
    if not _layer_exists(layer):
        return
    files = copy.deepcopy(mirror.state["files"])
    mirror.dry_run = True
    try:
        mirror.sync_layer(layer)
    finally:
        mirror.dry_run = False
        mirror.state["files"] = files
        planned.append(layer.key)


def _targets(session_dir, cfg):
    found = []
    if session_dir is not None:
        project = projects.resolve(Path(session_dir))
        if project is not None:
            found.append(project)
    for folder in cfg.always_projects:
        if not Path(folder).is_dir():
            platform.log(f"always_projects: папки {folder} нет — пропускаю")
            continue
        project = projects.resolve(Path(folder))
        if project is None:
            platform.log(f"always_projects: {folder} — домашняя папка или корень диска, это не проект — пропускаю")
            continue
        found.append(project)
    unique, seen = [], set()
    for project in found:
        if project.root not in seen:
            seen.add(project.root)
            unique.append(project)
    return unique


def _sync_project(mirror, project):
    before = len(mirror.created())
    mirror.project = project
    try:
        _sync_layer(mirror, core.project_layer(project.root, project.key))
    finally:
        mirror.project = None
    rels = []
    for path in mirror.created()[before:]:
        try:
            rels.append(Path(path).relative_to(project.root))
        except ValueError:
            continue
    projects.exclude(project, rels)


def mirror_once(session_dir):
    """Один прогон: общий слой → проект сессии → always_projects. Возвращает текст для чата ("" — молчать)."""
    state_dir = platform.state_dir()
    with platform.lock(state_dir / LOCK_NAME) as taken:
        if not taken:
            return ""
        cfg = settings.load(platform.config_dir())
        lines = report.Report()
        mirror = GuardedMirror(state_dir, cfg, lines)
        _sync_layer(mirror, core.global_layer())
        for project in _targets(session_dir, cfg):
            _sync_project(mirror, project)
        text = lines.deliver(cfg, mirror.state)
        mirror.save()
        return text


def safe_run(session_dir):
    try:
        return mirror_once(session_dir)
    except Exception as error:  # noqa: BLE001 — сбой зеркала не должен мешать сессии
        platform.log(f"прогон упал: {error!r}")
        return f"зеркало Claude ↔ Codex не сработало: {error} — подробности в {platform.state_dir() / platform.LOG_NAME}"


def session_start(host):
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except (ValueError, OSError):
        data = {}
    cwd = data.get("cwd") if isinstance(data, dict) else None
    text = safe_run(Path(cwd) if isinstance(cwd, str) and cwd else Path.cwd())
    if text:
        sys.stdout.write(json.dumps(hook_answer(text), ensure_ascii=False) + "\n")
    return 0


def sync(project, quiet):
    text = safe_run(Path(project) if project else Path.cwd())
    if text and not quiet:
        print(text)
    return 0


def status():
    state_dir = platform.state_dir()
    print(f"папка состояния: {state_dir}")
    print(f"файл настроек: {platform.config_dir() / settings.FILE_NAME}")
    try:
        planned = json.loads((state_dir / core.STATE_NAME).read_text(encoding="utf-8")).get("planned") or []
    except (OSError, ValueError, AttributeError):
        planned = []
    print("слои, которые зеркало уже ведёт:" if planned else "слоёв пока нет: зеркало ещё не запускалось")
    for key in planned:
        print(f"  {'общие настройки' if key == 'global' else key}")
    try:
        tail = (state_dir / platform.LOG_NAME).read_text(encoding="utf-8").splitlines()[-STATUS_LOG_LINES:]
    except (OSError, UnicodeDecodeError):
        tail = []
    if tail:
        print(f"последние строки журнала {state_dir / platform.LOG_NAME}:")
        for line in tail:
            print(f"  {line}")
    return 0


def _is_ours(command, launcher):
    text = str(command or "")
    return core.parse_adapter(text) is not None or launcher in text.replace("\\", "/")


def _strip_hooks(path, launcher, backups):
    """Убрать из файла проверок Codex записи зеркала. Возвращает число убранных записей."""
    raw = core.read(path)
    if raw is None:
        return 0
    try:
        data = json.loads(raw)
    except ValueError:
        return 0
    if not isinstance(data, dict) or not isinstance(data.get("hooks"), dict):
        return 0
    removed, events = 0, {}
    for event, groups in data["hooks"].items():
        kept_groups = []
        for group in groups or []:
            hooks = group.get("hooks") or []
            kept = [hook for hook in hooks if not _is_ours(hook.get("command"), launcher)]
            removed += len(hooks) - len(kept)
            if kept:
                kept_groups.append({**group, "hooks": kept})
        if kept_groups:
            events[event] = kept_groups
    if not removed:
        return 0
    platform.backup(path, backups)
    error = platform.write_atomic(path, core.dump_json({**data, "hooks": events}).encode("utf-8"))
    if error:
        print(error)
        return 0
    return removed


def uninstall():
    state_dir = platform.state_dir()
    backups = state_dir / core.BACKUPS_NAME
    for name in LAUNCHER_FILES:
        path = state_dir / name
        if path.exists():
            path.unlink()
            print(f"убрал {path}")
    try:
        planned = json.loads((state_dir / core.STATE_NAME).read_text(encoding="utf-8")).get("planned") or []
    except (OSError, ValueError, AttributeError):
        planned = []
    files = [platform.codex_home() / "hooks.json"]
    files += [Path(key) / ".codex" / "hooks.json" for key in planned if key != "global"]
    launcher = (state_dir / "launcher.py").as_posix()
    for path in files:
        count = _strip_hooks(path, launcher, backups)
        if count:
            print(f"убрал записи зеркала из {path}: {count}")
    print("перенесённые файлы (правила, навыки, помощники, подключения) остались на месте")
    print(f"прежние версии изменённых файлов — в {backups}")
    print("сам мод удалите в списке модов Claude и Codex")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="codex-mirror.py", description="Зеркало настроек Claude ↔ Codex")
    commands = parser.add_subparsers(dest="command", required=True)
    start = commands.add_parser("session-start", help="вход проверки начала сессии")
    start.add_argument("--host", choices=("claude", "codex"), default="claude")
    run = commands.add_parser("sync", help="прогон руками")
    run.add_argument("--project", help="папка проекта; без неё — текущая папка")
    run.add_argument("--quiet", action="store_true", help="ничего не печатать")
    commands.add_parser("status", help="где состояние и что в журнале")
    commands.add_parser("uninstall", help="убрать запускатель и записи зеркала")
    args = parser.parse_args(argv)
    if args.command == "session-start":
        return session_start(args.host)
    if args.command == "sync":
        return sync(args.project, args.quiet)
    if args.command == "status":
        return status()
    return uninstall()


if __name__ == "__main__":
    sys.exit(main())
