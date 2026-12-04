#!/usr/bin/env python3
"""Язык ответа после сжатия переписки.

Зачем. Правило: отвечать пользователю на языке его собственных слов, не ясно — по-русски.
Служебные указания Claude Code и ответы команд английские, а при сжатии переписка
заменяется английским пересказом. После четвёртого сжатия семь строк из пятнадцати
у нас ушли по-английски, три — после обещания «дальше по-русски».

Как работает. SessionStart с matcher «compact»: читает запись разговора, находит последние
собственные слова пользователя (служебные вставки, уведомления, вставленный чужой текст в
<pasted_content>, цитаты «>» и одиночное слово вроде имени или названия не в счёт) и
подкладывает модели напоминание, на каком языке писать. Ничего не запрещает, код всегда 0.

    python3 reply-language.py              # как программа после сжатия (JSON на входе)

Функцию is_user_text (собственные слова пользователя) берёт session-note.py.
Проверка — tests/reply-language-test.py.
"""
import json
import re
import sys

for _stream in (sys.stdin, sys.stdout, sys.stderr):  # Windows: русский текст не должен ронять программу
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

SERVICE = ("This session is being continued", "Stop hook feedback", "[Your previous response",
           "Another Claude session", "Base directory for this skill", "[Request interrupted",
           "Caveat:", "# AGENTS.md instructions", "<environment_context>", "<user_instructions>")
PASTED = re.compile(r"<pasted_content[^>]*>.*?</pasted_content[^>]*>", re.S)


def letters_lang(text):
    """'ru', 'en' или None по перевесу кириллицы над латиницей; код, ссылки и цитаты не в счёт."""
    text = PASTED.sub(" ", text)
    text = re.sub(r"```.*?```|`[^`]*`|https?://\S+|\S+\.(md|py|json|txt|csv)\b", " ", text, flags=re.S)
    text = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith(">"))
    cyr = len(re.findall("[а-яё]", text, re.I))
    lat = len(re.findall("[a-z]", text, re.I))
    if cyr + lat < 3:
        return None
    if sum(1 for w in text.split() if re.search("[a-zа-яё]", w, re.I)) < 2:
        return None  # одно слово (имя, название, «ok») язык не задаёт
    if lat > cyr * 3:
        return "en"
    return "ru"


def is_user_text(entry):
    """Текст реплики, если это собственные слова пользователя, иначе None."""
    if entry.get("type") != "user" or entry.get("isSidechain") or entry.get("isMeta") \
            or entry.get("isCompactSummary"):
        return None
    c = (entry.get("message") or {}).get("content")
    if isinstance(c, list):
        if any(isinstance(x, dict) and x.get("type") == "tool_result" for x in c):
            return None
        c = " ".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text")
    if not isinstance(c, str) or not c.strip() or c.lstrip().startswith(SERVICE):
        return None
    if c.lstrip().startswith("<") and not c.lstrip().startswith("<pasted_content"):
        return None  # system-reminder, task-notification, команды приложения
    return c


def user_lang(transcript_path):
    """Язык последних собственных слов пользователя в записи разговора; не нашлось — 'ru'."""
    last = None
    try:
        with open(transcript_path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                t = is_user_text(e)
                if t:
                    lang = letters_lang(t)
                    if lang:
                        last = lang
    except OSError:
        pass
    return last or "ru"


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0
    if data.get("source") not in (None, "compact"):
        return 0
    if user_lang(data.get("transcript_path") or "") == "en":
        note = ("Переписку сжали. Последние собственные слова пользователя — по-английски: "
                "отвечай ему по-английски (правило: язык ответа — язык его собственных слов).")
    else:
        note = ("Переписку сжали, и пересказ выше написан по-английски, но пользователь пишет по-русски. "
                "Каждую строку пользователю — по-русски, в том числе короткие строки между делами и после "
                "записи в файлы. Правило: язык ответа — язык его собственных слов, "
                "не ясно — русский; вставленный им чужой текст язык не задаёт.")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                             "additionalContext": note}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
