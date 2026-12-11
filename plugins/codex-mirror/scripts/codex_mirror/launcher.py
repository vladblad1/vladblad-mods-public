#!/usr/bin/env python3
"""Постоянный запускатель проверок Claude под Codex (стадия Б).

В `hooks.json` Codex пишется не путь внутри папки мода (в нём номер версии), а
`python3 "<папка состояния>/launcher.py" --event E --timeout N --cmd64 B64 [--matcher64 B64]`.
Текст запускателя не меняется от версии к версии; каждый прогон мода обновляет рядом
`plugin-root.txt`, и запускатель зовёт переходник текущей версии. Поэтому обновление
мода не меняет `hooks.json`, а изменённая проверка Claude меняет запись: её текст — в `--cmd64`.
Base64 не содержит кавычек, `$` и `|`, поэтому запись одинаково читает любая оболочка.
"""
import base64
import json
from pathlib import Path

from codex_mirror import platform

LAUNCHER_NAME = "launcher.py"
ROOT_NAME = "plugin-root.txt"
ADAPTER_REL = "scripts/codex-hook-adapter.py"
PYTHON = "python3"
WINDOWS_PYTHON = "py -3"  # как в `codex/hooks.json` плагина
DEFAULT_TIMEOUT = 600  # столько ждёт Codex, когда у проверки Claude нет своего срока

# Текст запускателя. Меняется только вместе с форматом записи в `hooks.json`.
LAUNCHER_TEXT = '''#!/usr/bin/env python3
"""Запускатель проверок Claude под Codex (мод «Claude <-> Codex Mirror»).

Читает plugin-root.txt рядом с собой и выполняет переходник текущей версии мода.
Сбой не роняет сессию Codex: строка в systemMessage, выход 0.
"""
import json
from pathlib import Path
import runpy
import sys

try:  # Windows: русский текст не должен ронять программу
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass
sys.dont_write_bytecode = True


def say(text):
    sys.stdout.write(json.dumps({"systemMessage": text}, ensure_ascii=False) + "\\n")
    sys.stdout.flush()


def main():
    here = Path(__file__).resolve().parent
    try:
        root = Path((here / "plugin-root.txt").read_text(encoding="utf-8").strip())
    except (OSError, UnicodeDecodeError) as error:
        say(f"зеркало Claude <-> Codex: нет {here / 'plugin-root.txt'} ({error}); проверка Claude не запущена")
        return 0
    adapter = root / "scripts" / "codex-hook-adapter.py"
    if not adapter.is_file():
        say(f"зеркало Claude <-> Codex: нет {adapter}; проверка Claude не запущена — новая сессия "
            "Claude Code или Codex обновит путь")
        return 0
    sys.argv = [str(adapter), *sys.argv[1:]]
    try:
        runpy.run_path(str(adapter), run_name="__main__")
    except SystemExit as stop:
        return stop.code if isinstance(stop.code, int) else 0
    except BaseException as error:  # noqa: BLE001 — сбой переходника не должен ронять сессию Codex
        say(f"зеркало Claude <-> Codex: переходник упал: {error!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def arguments(event: str, timeout, claude_cmd: str, matcher: str | None) -> list[str]:
    """Слова записи после пути запускателя: ни кавычек, ни `$`, ни `|`."""
    words = ["--event", event, "--timeout", str(timeout if timeout is not None else DEFAULT_TIMEOUT),
             "--cmd64", _b64(claude_cmd)]
    if matcher:  # пустой матчер Claude значит «все»: флаг не нужен, а пустое значение сломало бы разбор
        words += ["--matcher64", _b64(matcher)]
    return words


def command_line(prefix: list[str], event: str, timeout, claude_cmd: str, matcher: str | None) -> str:
    """Запись `hooks.json`: программа, путь в двойных кавычках через `/`, слова `arguments`."""
    head = [prefix[0], *(f'"{Path(word).as_posix()}"' for word in prefix[1:])]
    return " ".join(head + arguments(event, timeout, claude_cmd, matcher))


def windows_line(line: str) -> str | None:
    """Та же запись для Windows: `python3` там бывает заглушкой Магазина, поэтому `py -3`."""
    head = f"{PYTHON} "
    return WINDOWS_PYTHON + " " + line[len(head):] if line.startswith(head) else None


def codex_command(state_dir: Path, event: str, timeout: int, claude_cmd: str, matcher: str | None) -> str:
    return command_line([PYTHON, str(Path(state_dir) / LAUNCHER_NAME)], event, timeout, claude_cmd, matcher)


def decode(text: str) -> str | None:
    """Base64 из записи → текст; не base64 или не UTF-8 — None."""
    try:
        return base64.b64decode(text.encode("ascii"), validate=True).decode("utf-8")
    except (ValueError, UnicodeError):
        return None


def _write_if_changed(path: Path, text: str) -> str | None:
    try:
        if path.read_text(encoding="utf-8") == text:
            return None
    except (OSError, UnicodeDecodeError):
        pass
    return platform.write_atomic(path, text.encode("utf-8"))


def install(state_dir: Path, plugin_root: Path) -> Path:
    """Положить запускатель и `plugin-root.txt` в папку состояния. Возвращает путь запускателя."""
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / LAUNCHER_NAME
    for target, text in ((path, LAUNCHER_TEXT), (state_dir / ROOT_NAME, f"{Path(plugin_root)}\n")):
        error = _write_if_changed(target, text)
        if error:
            platform.log(error)
    return path


def is_ours(command) -> bool:
    """Запись зеркала: запускатель (`--cmd64`) или прежний переходник (`--claude-command`)."""
    words = str(command or "").replace("\\", "/").split()
    named = any(word.strip('"\'').endswith((f"/{LAUNCHER_NAME}", "codex-hook-adapter.py")) for word in words)
    return named and ("--cmd64" in words or "--claude-command" in words)


def _strip(path: Path, backups: Path) -> int:
    """Убрать записи зеркала из файла проверок Codex. Возвращает число убранных записей."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return 0
    if not isinstance(data, dict) or not isinstance(data.get("hooks"), dict):
        return 0
    removed, events = 0, {}
    for event, groups in data["hooks"].items():
        kept_groups = []
        for group in groups if isinstance(groups, list) else []:
            hooks = group.get("hooks") or [] if isinstance(group, dict) else []
            kept = [hook for hook in hooks if not (isinstance(hook, dict) and is_ours(hook.get("command")))]
            removed += len(hooks) - len(kept)
            if kept:
                kept_groups.append({**group, "hooks": kept})
        if kept_groups:
            events[event] = kept_groups
    if not removed:
        return 0
    platform.backup(path, backups)
    text = json.dumps({**data, "hooks": events}, ensure_ascii=False, indent=2) + "\n"
    error = platform.write_atomic(path, text.encode("utf-8"))
    if error:
        platform.log(error)
        print(error)
        return 0
    return removed


def uninstall(state_dir: Path, hooks_files: list[Path]) -> None:
    """Убрать запускатель, `plugin-root.txt` и записи зеркала из файлов проверок Codex; печатает, что убрано."""
    state_dir = Path(state_dir)
    for name in (LAUNCHER_NAME, ROOT_NAME):
        path = state_dir / name
        try:
            path.unlink()
            print(f"убрал {path}")
        except FileNotFoundError:
            pass
        except OSError as error:
            print(f"не смог убрать {path}: {error}")
    for path in hooks_files:
        count = _strip(Path(path), state_dir / "backups")
        if count:
            print(f"убрал записи зеркала из {path}: {count}")
