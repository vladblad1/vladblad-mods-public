#!/usr/bin/env python3
"""Строки человеку: копятся за прогон и уходят в чат; правка с двух сторон — в чат или командой из настроек."""
import shlex
import subprocess

from codex_mirror import platform

KINDS = ("conflict", "failed", "plan", "codex_hooks", "write_error", "settings", "info")
PLAN_LIMIT = 10        # строк пробного плана в чате, остальное — «ещё N»
COMMAND_TIMEOUT = 30   # секунд на команду conflict_report
SHOWN_LIMIT = 1000     # сколько ключей «уже показано» хранить в состоянии


class Report:
    def __init__(self):
        self.items: list[tuple[str, str, str | None]] = []

    def add(self, kind: str, text: str, once_key: str | None = None) -> None:
        """kind — вид строки из KINDS; once_key — строка показывается один раз, пока ключ в state["shown"]."""
        if kind not in KINDS:
            raise ValueError(f"неизвестный вид строки: {kind}")
        self.items.append((kind, text, once_key))

    def pending(self, state: dict) -> list[tuple[str, str]]:
        """Строки этого прогона без уже показанных и без повторов, в порядке добавления."""
        shown = set(state.get("shown") or [])
        seen, out = set(), []
        for kind, text, key in self.items:
            if (key is not None and key in shown) or (kind, text) in seen:
                continue
            seen.add((kind, text))
            out.append((kind, text))
        return out

    def deliver(self, settings, state: dict) -> str:
        """Текст для чата ("" — молчать). Ключи once_key записываются в state["shown"]."""
        lines = self.pending(state)
        shown = list(state.get("shown") or [])
        for _kind, _text, key in self.items:
            if key is not None and key not in shown:
                shown.append(key)
        if shown:
            state["shown"] = shown[-SHOWN_LIMIT:]

        conflicts = [text for kind, text in lines if kind == "conflict"]
        failure = None
        if conflicts and settings.conflict_report != "chat":
            failure = _send(settings.conflict_report, "\n".join(conflicts) + "\n")
            if failure is None:
                lines = [(kind, text) for kind, text in lines if kind != "conflict"]

        chat, plans = [], 0
        plan_total = sum(1 for kind, _ in lines if kind == "plan")
        for kind, text in lines:
            if kind == "plan":
                plans += 1
                if plans > PLAN_LIMIT:
                    if plans == plan_total:
                        chat.append(f"ещё {plan_total - PLAN_LIMIT}")
                    continue
            chat.append(text)
        if failure is not None:
            chat.append(f"команда из conflict_report не сработала ({failure}) — строки о правке с двух сторон выше")
        return "\n".join(chat)


def _send(command: str, text: str) -> str | None:
    """Передать текст команде на вход в UTF-8. None — принято, строка — что пошло не так."""
    try:
        argv = shlex.split(command, posix=not platform.WINDOWS)
    except ValueError as error:
        return f"команда не разбирается: {error}"
    if platform.WINDOWS:  # без posix кавычки остаются в слове, а с ними программа не находится
        argv = [word[1:-1] if len(word) > 1 and word[0] == word[-1] and word[0] in "\"'" else word for word in argv]
    if not argv:
        return "команда пустая"
    try:
        result = subprocess.run(argv, input=text.encode("utf-8"), capture_output=True, timeout=COMMAND_TIMEOUT)
    except subprocess.TimeoutExpired:
        return f"не ответила за {COMMAND_TIMEOUT} с"
    except OSError as error:
        return f"не запустилась: {error.strerror or error}"
    if result.returncode != 0:
        return f"код выхода {result.returncode}"
    return None
