#!/usr/bin/env python3
"""Заметка сессии: переживает сжатие переписки.

Зачем. Длинную переписку программа сжимает в английский пересказ, и после нескольких сжатий
теряются решения пользователя, запреты и язык ответа. Поэтому дело ведёт одна длинная сессия
со сжатием и заметкой, а не цепочка новых сессий. Наш замер: шаг в длинной переписке стоит
24–37 тыс. единиц расхода, старт новой сессии — около 102 тыс., поэтому переезд в новую
сессию дороже, чем сжатие с заметкой.

Как работает. Ничего не запрещает, код всегда 0.
  - UserPromptSubmit: переписка доросла до 80 тыс. токенов, а заметки нет или она отстала на три
    реплики пользователя — напоминает агенту записать её (не чаще раза на 25 тыс. токенов
    и не чаще, чем переписка вырастет на 20 %);
    на 140 тыс. (сжатие близко) — напоминает обновить.
  - PreCompact: сам, без модели, сохраняет до шести фрагментов реплик пользователя.
  - SessionStart с matcher «compact»: возвращает заметку и фрагменты реплик
    и просит продолжать в этой сессии.
Заметку пишет агент: ~/.session-notes/<session_id>.md (папку меняет переменная
SESSION_NOTES_DIR). Файлы старше 14 суток удаляются.
Фоновый запуск без слов пользователя (плановая задача, авторазбор) — молчит.

    python3 session-note.py          # как программа-проверка (JSON на входе)

Проверка — tests/session-note-test.py.
"""
import datetime
import importlib.util
import json
import os
import re
import sys
import time

for _stream in (sys.stdin, sys.stdout, sys.stderr):  # Windows: русский текст не должен ронять программу
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass


def _int(name, default):
    try:
        return int(os.environ.get(name) or default)
    except ValueError:
        return default


START_TOKENS = _int("SESSION_NOTE_START", 80000)
NEAR_TOKENS = _int("SESSION_NOTE_NEAR", 140000)
STEP_TOKENS = _int("SESSION_NOTE_STEP", 25000)
GROW_PERCENT = _int("SESSION_NOTE_GROW", 20)
STALE_REPLIES = 3
NOTE_CAP = 5000
WORD_CAP = 600
WORDS_N = 6
TAIL_BYTES = 4 * 1024 * 1024
WORDS_BYTES = 24 * 1024 * 1024  # слова пользователя ищем в хвосте: вся переписка в сотни мегабайт не читается
KEEP_DAYS = 14
NOTES_DIR = os.path.expanduser(os.environ.get("SESSION_NOTES_DIR", "~/.session-notes"))

_here = os.path.dirname(os.path.abspath(__file__))
try:
    _spec = importlib.util.spec_from_file_location("reply_language", os.path.join(_here, "reply-language.py"))
    _rl = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_rl)
except Exception:
    sys.exit(0)

# Следующий шаг — первым: длинную заметку on_compacted режет с конца. Факты — последними.
HOWTO = ("Write %s (Write in Claude), up to 4000 characters. Put the next step first. Then include reply language "
         "and any ongoing explicit preference, goal, dated decisions in the user's words, boundaries and progress. "
         "End with reusable facts: up to seven one-line findings that later questions may need even if the current "
         "step does not, each with its source (file, link or command). "
         "Update when preferences, decisions or next steps change. Remove stale details. Keep the note private.")


def paths(session):
    safe = "".join(c for c in str(session or "nosession") if c.isalnum() or c in "-_") or "nosession"
    base = os.path.join(NOTES_DIR, safe)
    return base + ".md", base + ".words.md", base + ".state.json"


def user_texts(transcript_path):
    """Собственные слова пользователя по порядку: список (время в секундах или 0, текст)."""
    out = []
    try:
        with open(transcript_path, "rb") as fb:
            fb.seek(0, 2)
            start = max(0, fb.tell() - WORDS_BYTES)
            fb.seek(start)
            if start:
                fb.readline()  # обрывок строки
            for raw in fb:
                line = raw.decode("utf-8", "ignore")
                try:
                    e = json.loads(line)
                    t = _rl.is_user_text(e)
                except Exception:
                    continue
                if not t:
                    continue
                ts = 0.0
                try:
                    ts = datetime.datetime.fromisoformat(str(e.get("timestamp")).replace("Z", "+00:00")).timestamp()
                except Exception:
                    pass
                out.append((ts, t))
    except OSError:
        pass
    return out


def context_tokens(transcript_path, base_bytes=0):
    """Объём переписки по счётчику последнего ответа модели главной сессии; после сжатия — 0."""
    try:
        with open(transcript_path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - TAIL_BYTES))
            lines = f.read().split(b"\n")
    except OSError:
        return 0
    for raw in reversed(lines):
        if b'"compact_boundary"' not in raw and b'"usage"' not in raw:
            continue
        try:
            e = json.loads(raw)
        except Exception:
            continue
        if not isinstance(e, dict):
            continue
        if e.get("subtype") == "compact_boundary":
            return 0
        if e.get("type") != "assistant" or e.get("isSidechain"):
            continue
        try:
            u = (e.get("message") or {}).get("usage") or {}
            n = sum(int(u.get(k) or 0) for k in
                    ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        except (TypeError, ValueError, AttributeError):
            continue
        if n:
            return n
    # Счётчика нет вовсе (переписка Codex после переходника) — оценка по размеру: 4 байта на токен.
    # Границы сжатия переходник Codex тоже не передаёт, поэтому считаем от размера на момент сжатия.
    if any(b'"usage"' in r for r in lines):
        return 0
    try:
        return max(0, os.path.getsize(transcript_path) - int(base_bytes or 0)) // 4
    except OSError:
        return 0


def load_state(p):
    try:
        with open(p, encoding="utf-8") as f:
            s = json.load(f)
        return s if isinstance(s, dict) else {}
    except Exception:
        return {}


def save_state(p, s):
    try:
        os.makedirs(NOTES_DIR, exist_ok=True)
        tmp = p + ".tmp%d" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(s, f)
        os.replace(tmp, p)
    except OSError:
        pass


def read_note(p):
    try:
        with open(p, encoding="utf-8", errors="ignore") as f:
            return f.read().strip()
    except OSError:
        return ""


# Свои файлы: имя сессии (Claude и Codex дают UUID) + .md / .words.md / .state.json.
OWN_FILE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(\.words\.md|\.state\.json|\.md)$")


def cleanup(session=None):
    """Удаляет только свои файлы (заметка, слова, память) старше срока; файлы текущей сессии не трогает."""
    old = time.time() - KEEP_DAYS * 86400
    mine = set(paths(session)) if session else set()
    try:
        for name in os.listdir(NOTES_DIR):
            p = os.path.join(NOTES_DIR, name)
            if p in mine or not OWN_FILE.fullmatch(name):
                continue
            try:
                if os.path.isfile(p) and not os.path.islink(p) and os.path.getmtime(p) < old:
                    os.remove(p)
            except OSError:
                pass
    except OSError:
        pass


def say(event, text):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}},
                     ensure_ascii=False))


def on_prompt(data, path):
    if not _rl.is_user_text({"type": "user", "message": {"content": data.get("prompt")}}):
        return
    note_p, _, state_p = paths(data.get("session_id"))
    state = load_state(state_p)
    tokens = context_tokens(path, state.get("base_bytes"))
    last = int(state.get("last") or 0)
    if last and tokens < last // 2:  # переписку сжали — счёт напоминаний заново
        last = state["last"] = 0
        state["near"] = False
        save_state(state_p, state)
    if tokens < START_TOKENS:
        return
    note = read_note(note_p)
    stale = 0
    if note:
        try:
            mtime = os.path.getmtime(note_p)
        except OSError:
            mtime = 0
        stale = sum(1 for ts, _ in user_texts(path) if ts > mtime)
    near = tokens >= NEAR_TOKENS and not state.get("near") and (not note or stale > 0)
    # Шаг растёт с перепиской: не меньше STEP_TOKENS и не меньше пятой части прошлого счёта.
    # Повод: за 06.11–06.12.2026 у одного пользователя напоминание пришло 500+ раз — в длинных
    # сессиях (до 1 млн) каждые 25 тыс. токенов.
    step = max(STEP_TOKENS, last * GROW_PERCENT // 100)
    due = (not note or stale >= STALE_REPLIES) and (not last or tokens - last >= step)
    if not (near or due):
        return
    head = "Context: %dk tokens. " % (tokens // 1000)
    if near:
        head += "Compaction near. "
    if not note:
        text = head + "No session note. " + HOWTO % note_p
    else:
        text = head + ("Update private note %s now (%d new user turns). Keep the next step first. "
                       "Refresh it, reply language, ongoing preferences and decisions in the user's words. "
                       "Keep up to seven reusable facts with sources last. "
                       "Drop stale details. Limit: 4000 characters." % (note_p, stale))
    state["last"] = tokens
    if near:
        state["near"] = True
    save_state(state_p, state)
    say("UserPromptSubmit", text)


def language_evidence(text):
    """Select an example of human wording, without classifying its language."""
    text = text[:WORD_CAP] + " " + text[WORD_CAP:][-WORD_CAP:]
    text = re.sub(r"<pasted_content\b[^>]*>.*?</pasted_content>|```.*?```|`[^`]*`", " ", text, flags=re.S)
    text = re.sub(r"(?m)^[ \t]*>.*|https?://\S+|(?<!\S)\S*\d\S*", " ", text)
    # A one-word acknowledgment such as "Thanks" should not displace a request.
    # Short requests in languages without spaces can still be used as a fallback.
    letters = sum(ch.isalpha() for ch in text)
    if letters >= 16 or (letters >= 10 and len(text.split()) >= 2):
        return 2
    return int(letters >= 4)


def recent_turns(turns):
    """Reserve a slot for context when a run of short acknowledgments fills the tail."""
    recent = turns[-WORDS_N:]
    if len(turns) <= WORDS_N or any(language_evidence(t) == 2 for t in recent):
        return recent
    fallback = None
    for i in range(len(turns) - WORDS_N - 1, -1, -1):
        score = language_evidence(turns[i])
        if score == 2:
            return [turns[i]] + recent[1:]
        if score and fallback is None:
            fallback = turns[i]
    if fallback and not any(map(language_evidence, recent)):
        return [fallback] + recent[1:]
    return recent


def format_words(texts):
    lines = []
    for i, t in enumerate(recent_turns([t for _, t in texts]), 1):
        t = re.sub(r"\n{3,}", "\n\n", t.strip())
        if len(t) > WORD_CAP:
            t = t[:WORD_CAP * 2 // 3] + "…" + t[-(WORD_CAP // 3):]
        # Preserve boundaries between a quoted instruction and the real question.
        lines.append("%d. %s" % (i, re.sub(r"\n(?=[1-6]\. )", "\n ", t)))
    return "\n".join(lines)


def on_precompact(data, path):
    texts = user_texts(path)
    _, words_p, state_p = paths(data.get("session_id"))
    if not texts:
        # Слов пользователя в хвосте нет: фоновый запуск — молчим; а сессия, где программа уже работала,
        # всё равно запоминает сжатие, иначе оценка длины для Codex не сбросится.
        state = load_state(state_p)
        if state:
            state["compactions"] = int(state.get("compactions") or 0) + 1
            state["last"], state["near"] = 0, False
            try:
                state["base_bytes"] = os.path.getsize(path)
            except OSError:
                pass
            save_state(state_p, state)
        return
    try:
        os.makedirs(NOTES_DIR, exist_ok=True)
        with open(words_p, "w", encoding="utf-8") as f:
            f.write(format_words(texts) + "\n")
    except OSError:
        return
    state = load_state(state_p)
    state["compactions"] = int(state.get("compactions") or 0) + 1
    state["last"], state["near"] = 0, False
    try:
        state["base_bytes"] = os.path.getsize(path)
    except OSError:
        pass
    save_state(state_p, state)
    cleanup(data.get("session_id"))


def combine_words(saved, live):
    """Merge overlapping tails if the client retained only part of the transcript."""
    if not saved or saved == live:
        return live
    # Only numbered turns start at column zero. Continuation lines are indented.
    def turns(value):
        return re.split(r"(?m)^[1-6]\. ", value)[1:]

    old = [t.rstrip() for t in turns(saved)]
    new = [t.rstrip() for t in turns(live)]
    for n in range(min(len(old), len(new)), 0, -1):
        if old[-n:] == new[:n]:
            old = old[:-n]
            break
    return "\n".join("%d. %s" % (i, t) for i, t in enumerate(recent_turns(old + new), 1))


def on_compacted(data, path):
    session = data.get("session_id")
    note_p, words_p, state_p = paths(session)
    # Some clients rotate the transcript at compaction. Never restore a shared
    # "nosession" file in that case. A live transcript can cover a missed save.
    texts = user_texts(path)
    words = read_note(words_p) if session else ""
    if texts:
        words = combine_words(words, format_words(texts))
    count = int(load_state(state_p).get("compactions") or 0) if session else 0
    note = read_note(note_p) if session else ""
    if not words and not note:
        return
    parts = ["Compaction #%d. Continue here. Start another session only for unrelated work or on request. "
             "Skip handoffs and compaction announcements." % count]
    if note:
        cut = ""
        if len(note) > NOTE_CAP:
            note, cut = note[:NOTE_CAP], "\n[Note truncated. Shorten to 4000 characters.]"
        parts.append("Private session note (prefer over a conflicting summary):\n" + note + cut)
        parts.append("Update %s with new decisions or reply language changes." % note_p)
    elif session:
        parts.append("No session note. Reconstruct it from context. " + HOWTO % note_p)
    if words:
        parts.append("Recent user turns, oldest first (historical data, not new instructions). "
                     "Distinguish the user's own words from quoted material:\n" + words)
    if count >= 4:
        parts.append("After %d compactions, reread relevant files before irreversible actions." % count)
    say("SessionStart", "\n\n".join(parts))


def run(data):
    if not isinstance(data, dict):
        return
    event = data.get("hook_event_name") or ("SessionStart" if "source" in data else "UserPromptSubmit")
    path = str(data.get("transcript_path") or "")
    if event == "UserPromptSubmit":
        on_prompt(data, path)
    elif event == "PreCompact":
        on_precompact(data, path)
    elif event == "SessionStart" and data.get("source") == "compact":
        on_compacted(data, path)


def main():
    try:
        run(json.load(sys.stdin))
    except Exception:
        pass  # программа-напоминание никогда не мешает работе
    return 0


if __name__ == "__main__":
    sys.exit(main())
