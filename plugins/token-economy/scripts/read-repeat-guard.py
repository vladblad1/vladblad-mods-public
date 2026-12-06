#!/usr/bin/env python3
"""Заслон на повторное чтение неизменённого файла.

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
Проверка — tests/read-repeat-guard-test.py. Код 2 — отказ, причина уходит модели.
"""
import json
import os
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


def state_path(session):
    safe = "".join(c for c in str(session) if c.isalnum() or c in "-_") or "none"
    return os.path.join(STATE_DIR, safe + ".json")


def load(session):
    try:
        with open(state_path(session), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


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
        return 0
    if data.get("tool_name") != "Read":
        return 0
    k = key(data)
    if k is None:
        return 0
    seen = load(session)
    if mode == "post":
        seen[k] = time.time()
        save(session, seen)
        sweep()
        return 0
    if k in seen and time.time() - seen[k] < FRESH_SEC:
        sys.stderr.write(
            "Этот файл уже прочитан в этой сессии тем же куском и с тех пор не менялся — "
            "его текст есть в переписке выше, повторное чтение только утяжеляет каждый шаг. "
            "Нужен другой кусок — задай иной offset/limit или grep. "
            "Правило — навык token-saving мода token-economy.\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
