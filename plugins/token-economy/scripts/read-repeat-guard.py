#!/usr/bin/env python3
"""Проверка размера и повторного чтения файла.

В Claude Code первое чтение большого текста целиком требует точного повтора.
READ_GUARD_MAX_CHARS задаёт порог в знаках (0 отключает проверку размера).

Зачем. Каждое чтение ложится в переписку и перечитывается всеми следующими шагами. По нашему
замеру один большой файл за месяц прочитан целиком 36 раз, расшифровка встречи — три раза за
семь секунд.

Как работает. PostToolUse на Read запоминает удачное чтение: путь, offset, limit и время
правки файла — отдельно для основной сессии и каждого сабагента (agent_id). PreToolUse на
Read отказывает в точном повторе, если файл с тех пор не менялся. Файл правили (человек в
редакторе, другая сессия) — время правки другое, чтение проходит. Переписку сжали —
PreCompact стирает память сессии, после сжатия файлы читаются заново свободно; чтение
старше получаса тоже не держит (Claude Code сам вырезает старые результаты).

    python3 read-repeat-guard.py pre | post | compact

Память — ~/.claude/state/read-guard/<session_id>.json, старше двух суток удаляется.
Тесты — tests/read-repeat-guard-test.py и tests/large-read-guard-test.py. Код 2 — отказ, причина уходит модели.
"""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import time

for _stream in (sys.stdin, sys.stdout, sys.stderr):  # Windows: русский текст не должен ронять программу
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

STATE_DIR = os.path.expanduser(os.environ.get("READ_GUARD_STATE",
                                              "~/.claude/state/read-guard"))
MAX_AGE = 2 * 86400
# Старше получаса — пропускаем: Claude Code сам вырезает старые результаты инструментов
# («time-based microcompact») без события PreCompact, и текста в переписке может уже не быть.
FRESH_SEC = 30 * 60
SKIP_SIZE = {".pdf", ".ipynb", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg",
             ".bmp", ".ico", ".tif", ".tiff", ".avif", ".heic", ".heif"}


def state_path(session):
    safe = "".join(c for c in str(session) if c.isalnum() or c in "-_") or "none"
    return os.path.join(STATE_DIR, safe + ".json")


def load(session):
    try:
        with open(state_path(session), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except ValueError:
        return None  # unreadable history, recover on the next successful read


def save(session, data):
    os.makedirs(STATE_DIR, exist_ok=True)
    # Unique temp name: parallel Read calls in one session used to share
    # "<id>.json.tmp", and the second os.replace crashed (FileNotFoundError).
    tmp = "%s.%d.tmp" % (state_path(session), os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, state_path(session))
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def record(session, k):
    # Lock a stable sidecar, not the history file that save() replaces.
    # Closing the descriptor releases the lock even if a hook is interrupted.
    state = Path(state_path(session))
    state.parent.mkdir(parents=True, exist_ok=True)
    lock = state.with_suffix(".lock")
    with lock.open("a+b") as handle:
        os.utime(lock, None)  # keep active locks out of sweep()
        try:
            import fcntl
        except ImportError:  # Windows
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX)
        seen = load(session)
        if not isinstance(seen, dict):
            seen = {}
        seen[k] = time.time()
        save(session, seen)


def key(data):
    inp = data.get("tool_input") or {}
    path = inp.get("file_path") or ""
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    return "|".join([data.get("agent_id") or "main", os.path.realpath(path),
                     str(inp.get("offset")), str(inp.get("limit")), str(inp.get("pages")),
                     repr(mtime)])


def sweep():
    try:
        now = time.time()
        for name in os.listdir(STATE_DIR):
            full = os.path.join(STATE_DIR, name)
            if now - os.path.getmtime(full) > MAX_AGE:
                os.remove(full)
    except OSError:
        pass


def check_size(data, session):
    # The Codex adapter sets AGENTS_HARNESS even for cat translated into Read.
    inp = data["tool_input"]
    if (os.environ.get("AGENTS_HARNESS", "claude") != "claude"
            or not data.get("session_id") or inp.get("allow_large")
            or inp.get("offset") is not None or inp.get("limit") is not None):
        return 0
    limit = int(os.environ.get("READ_GUARD_MAX_CHARS", "24000"))
    path = Path(inp["file_path"])
    if limit <= 0 or path.suffix.lower() in SKIP_SIZE:
        return 0

    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size <= limit:
        return 0
    # Bytes only give an upper bound. Stop after one extra Unicode character.
    with path.open(encoding="utf-8", newline="") as stream:
        sample = stream.read(limit + 1)
    if len(sample) <= limit or "\0" in sample:
        return 0

    # A separate, empty marker prevents parallel reads from overwriting the
    # session's successful reads. Only one caller can remove the same marker.
    stamp = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    request = json.dumps([session, data.get("agent_id"), inp, stamp], sort_keys=True)
    digest = hashlib.sha256(request.encode()).hexdigest()
    marker = Path(state_path(session) + "." + digest + ".retry")
    try:
        marker.unlink()
        return 0
    except FileNotFoundError:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
    sys.stderr.write(
        f"Text exceeds {limit} characters. Read a range with offset/limit or search with grep. "
        "If you need the whole file, repeat this exact request once.\n")
    return 2


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "pre"
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0
    session = data.get("session_id") or "none"
    if mode == "compact":
        try:
            os.remove(state_path(session))
        except OSError:
            pass
        state = Path(state_path(session))
        for marker in state.parent.glob(state.name + ".*.retry"):
            marker.unlink(missing_ok=True)
        return 0
    if data.get("tool_name") != "Read":
        return 0
    k = key(data)
    if k is None:
        return 0
    if mode == "post":
        record(session, k)
        sweep()
        return 0
    seen = load(session)
    if not isinstance(seen, dict):
        return 0
    if k in seen and time.time() - seen[k] < FRESH_SEC:
        sys.stderr.write(
            "This unchanged range is already in context. Reuse it, search with grep or request a different offset/limit.\n")
        return 2
    return check_size(data, session) if mode == "pre" else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        # Invalid input, unreadable text or unavailable state must never block a tool.
        sys.exit(0)
