#!/usr/bin/env python3
"""Заслон: в терминале не запускать цикл повтора без предела.

Зачем. Однажды агент запустил `until rsync …; do sleep 15; done`. Папка назначения оказалась
пустой строкой, rsync каждый раз заливал 1,5 ГБ, получал отказ и начинал заново — три часа,
пока хостинг не прислал письмо о входящем трафике. Цикл без предела повторяет и ошибку,
которая не пройдёт никогда, и всё это время жжёт расход сессии.

Что отказывает: команда Bash с циклом `until …; do`, `while true|:|!|sleep …; do`, у которого
нет ни одного предела: обёртки `timeout`/`gtimeout`, счётчика попыток со сравнением и `exit`/`break`
(`[ $n -ge 20 ] && exit 1`), проверки `SECONDS`. Цикл `while read`, `for` и `while [ условие ]`
со своим сравнением пропускает; текст внутри `python3 <<'PY'`, `cat <<EOF` — данные, не проверяет.
Код 2 — отказ, текст причины уходит модели.

Проверка — tests/loop-guard-test.py.
"""
import json
import re
import sys

for _stream in (sys.stdin, sys.stdout, sys.stderr):  # Windows: русский текст не должен ронять программу
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

LOOP = re.compile(
    r"\buntil\b[\s\S]*?\bdo\b"
    r"|\bwhile\s+(?:true\b|:\s*[;\n]|!|sleep\b|\[\s*1\s*\]|\(\(\s*1\s*\)\))[\s\S]*?\bdo\b")
# timeout считается пределом, только если обёртывает оболочку с циклом: `timeout 2h bash -c '…'`.
# Просто `timeout 10s ssh h true` рядом с циклом его не ограничивает (замечание второго проверяющего).
TIMEOUT = re.compile(r"(?:^|[\s;&|(])g?timeout\s+(?:-[a-zA-Z]+\s+\S+\s+)*\d\S*\s+(?:ba|z|da)?sh\s+-c\b")
COMPARE = re.compile(r"-(?:ge|gt|le|lt|eq)\b|\(\([^)]*[<>]=?[^)]*\)\)")
STOP = re.compile(r"\b(?:exit|break|return)\b")
SECONDS_CHECK = re.compile(r"\$?\{?SECONDS\}?\s*-(?:ge|gt)\b|\(\([^)]*SECONDS\s*[<>]")
# Шаблон поиска в кавычках у grep/rg — текст, а не цикл: `rg 'until .* do' docs`.
SEARCH_QUOTED = re.compile(r"(\b(?:rg|grep|egrep|fgrep|ag)\b[^\n|;&]*?)('[^'\n]*'|\"[^\"\n]*\")")

REASON = (
    "Отказ loop-guard: цикл повтора без предела (until/while true). Однажды такой цикл три часа "
    "заливал 1,5 ГБ на сервер и каждый раз падал. Дай циклу предел и запусти снова: "
    "счётчик `n=0; until …; do n=$((n+1)); [ $n -ge 20 ] && exit 1; sleep 15; done` "
    "или обёртку `timeout 2h bash -c '…'`."
)


DATA_HEREDOC = re.compile(r"\b(?:python3?|cat|tee|node|ruby|perl)\b[^\n]*(?<!<)<<-?(?!<)\s*['\"]?([\w.-]+)['\"]?")


def strip_search_patterns(cmd):
    prev = None
    while prev != cmd:
        prev, cmd = cmd, SEARCH_QUOTED.sub(lambda m: m.group(1) + "''", cmd)
    return cmd


def strip_data_heredocs(cmd):
    """Текст внутри `python3 - <<'PY' … PY`, `cat <<EOF` — данные, а не команды оболочки."""
    out, end = [], None
    for line in cmd.split("\n"):
        if end is not None:
            if line.strip() == end:
                end = None
            continue
        out.append(line)
        m = DATA_HEREDOC.search(line)
        if m:
            end = m.group(1)
    return "\n".join(out)


def bounded(cmd):
    if TIMEOUT.search(cmd) or SECONDS_CHECK.search(cmd):
        return True
    return bool(COMPARE.search(cmd) and STOP.search(cmd))


def verdict(cmd):
    if not isinstance(cmd, str):
        return None
    cmd = strip_search_patterns(strip_data_heredocs(cmd))
    if not LOOP.search(cmd):
        return None
    return None if bounded(cmd) else REASON


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    if data.get("tool_name") != "Bash":
        return 0
    reason = verdict((data.get("tool_input") or {}).get("command"))
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
