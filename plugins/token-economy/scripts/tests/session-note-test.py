#!/usr/bin/env python3
"""Тесты session-note.py на временной записи разговора."""
import datetime, json, os, subprocess, sys, tempfile, time
HOOK = os.path.join(os.path.dirname(__file__), "..", "session-note.py")
tmp = tempfile.mkdtemp()
NOTES = os.path.join(tmp, "notes")
ENV = dict(os.environ, SESSION_NOTES_DIR=NOTES)
os.makedirs(os.path.join(tmp, "tr"))


def iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def transcript(user_texts, tokens=0, when=None, boundary_after=False):
    p = os.path.join(tmp, "tr", "t%d.jsonl" % len(os.listdir(os.path.join(tmp, "tr"))))
    when = when or time.time()
    with open(p, "w") as f:
        for t in user_texts:
            f.write(json.dumps({"type": "user", "timestamp": iso(when), "message": {"role": "user", "content": t}},
                               ensure_ascii=False) + "\n")
            f.write(json.dumps({"type": "assistant", "message": {
                "content": [{"type": "text", "text": "ok"}],
                "usage": {"input_tokens": 10, "cache_read_input_tokens": tokens, "cache_creation_input_tokens": 0}}}) + "\n")
        if boundary_after:
            f.write(json.dumps({"type": "system", "subtype": "compact_boundary"}) + "\n")
    return p


def run(payload):
    r = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8", env=ENV)
    return r.returncode, r.stdout


def prompt(path, session, text="дальше"):
    return run({"hook_event_name": "UserPromptSubmit", "transcript_path": path, "prompt": text, "session_id": session})[1]


def note_path(session):
    return os.path.join(NOTES, session + ".md")


def write_note(session, text, age=0):
    os.makedirs(NOTES, exist_ok=True)
    with open(note_path(session), "w") as f:
        f.write(text)
    if age:
        t = time.time() - age
        os.utime(note_path(session), (t, t))


checks = []
small = transcript(["привет"], tokens=30000)
checks.append(("короткая переписка — молчит", prompt(small, "a") == "", True))
big = transcript(["сделай отчёт", "да, делай"], tokens=90000)
out = prompt(big, "b")
checks.append(("80 тыс. без заметки — просит завести и называет путь", "заметки сессии ещё нет" in out and note_path("b") in out, True))
checks.append(("сразу второй раз — молчит (не чаще раза на 25 тыс.)", prompt(big, "b") == "", True))
checks.append(("ещё +25 тыс. без заметки — напоминает снова",
               "заметки сессии ещё нет" in prompt(transcript(["а"], tokens=120000), "b"), True))
write_note("c", "# Заметка\nЦель: отчёт")
checks.append(("свежая заметка — молчит", prompt(big, "c") == "", True))
write_note("d", "# Заметка\nЦель: отчёт", age=3600)
checks.append(("заметка отстала на 2 реплики — молчит", prompt(big, "d") == "", True))
three = transcript(["раз", "два", "три"], tokens=90000)
checks.append(("заметка отстала на 3 реплики — просит обновить", "отстала на 3" in prompt(three, "d"), True))
write_note("e", "# Заметка", age=3600)
near = transcript(["раз"], tokens=150000)
checks.append(("140 тыс. и одна новая реплика — «сжатие близко»", "сжатие близко" in prompt(near, "e"), True))
checks.append(("«сжатие близко» — один раз", prompt(near, "e") == "", True))
checks.append(("служебная вставка вместо слов пользователя — молчит",
               prompt(big, "f", "<task-notification>x</task-notification>") == "", True))
checks.append(("счётчик после границы сжатия — 0, молчит",
               prompt(transcript(["а"], tokens=160000, boundary_after=True), "g") == "", True))

codex = os.path.join(tmp, "tr", "codex.jsonl")
with open(codex, "w") as f:
    for i in range(4):
        f.write(json.dumps({"type": "user", "timestamp": iso(time.time()), "message": {"role": "user", "content": "реплика %d " % i + "я" * 60000}}, ensure_ascii=False) + "\n")
checks.append(("переписка без счётчика (Codex) — объём по размеру, просит завести", "заметки сессии ещё нет" in prompt(codex, "codex"), True))
long_word = "очень " * 300
pre = transcript(["первое", "второе", "Да, пробуй", long_word] + ["р%d" % i for i in range(5)], tokens=160000)
rc, o = run({"hook_event_name": "PreCompact", "trigger": "auto", "transcript_path": pre, "session_id": "h"})
words = open(os.path.join(NOTES, "h.words.md")).read()
checks.append(("перед сжатием — молчит и сохраняет слова пользователя", (rc, o) == (0, "") and "Да, пробуй" not in words and "р4" in words, True))
checks.append(("перед сжатием — не больше шести реплик", words.count("\n"), 6))
pre2 = transcript(["первое", "Да, пробуй", long_word], tokens=160000)
run({"hook_event_name": "PreCompact", "transcript_path": pre2, "session_id": "i"})
w2 = open(os.path.join(NOTES, "i.words.md")).read()
checks.append(("длинная реплика обрезается до 600 знаков", "Да, пробуй" in w2 and max(len(l) for l in w2.splitlines()) <= 606, True))

write_note("i", "Язык ответа: русский\n## Цель\nотчёт за неделю\n## Решения пользователя\n13.11 «Да, пробуй»")
o = run({"hook_event_name": "SessionStart", "source": "compact", "transcript_path": pre2, "session_id": "i"})[1]
ctx = json.loads(o)["hookSpecificOutput"]["additionalContext"]
checks.append(("после сжатия — заметка слово в слово", "отчёт за неделю" in ctx and "13.11 «Да, пробуй»" in ctx, True))
checks.append(("после сжатия — слова пользователя и номер сжатия", "2. Да, пробуй" in ctx and "сжатие №1" in ctx, True))
checks.append(("после сжатия — остаться здесь", "новую сессию не открывай" in ctx, True))
o = run({"hook_event_name": "SessionStart", "source": "compact", "transcript_path": pre, "session_id": "h"})[1]
checks.append(("после сжатия без заметки — просит завести", "Заметки сессии нет" in o and note_path("h") in o, True))
write_note("j", "я" * 9000)
run({"hook_event_name": "PreCompact", "transcript_path": pre2, "session_id": "j"})
o = run({"hook_event_name": "SessionStart", "source": "compact", "transcript_path": pre2, "session_id": "j"})[1]
checks.append(("длинная заметка обрезается, ответ короче 10 тыс. знаков",
               "обрезана" in o and len(json.loads(o)["hookSpecificOutput"]["additionalContext"]) < 10000, True))
for _ in range(3):
    run({"hook_event_name": "PreCompact", "transcript_path": pre2, "session_id": "i"})
o = run({"hook_event_name": "SessionStart", "source": "compact", "transcript_path": pre2, "session_id": "i"})[1]
checks.append(("четвёртое сжатие — совет перечитывать файлы", "Сжатий уже 4" in o, True))
bg = transcript(["<scheduled-task name=x>бриф</scheduled-task>"], tokens=160000)
checks.append(("фоновый запуск: перед сжатием и после — молчит",
               run({"hook_event_name": "PreCompact", "transcript_path": bg, "session_id": "k"})[1]
               + run({"hook_event_name": "SessionStart", "source": "compact", "transcript_path": bg, "session_id": "k"})[1] == "", True))
checks.append(("обычный старт — молчит",
               run({"hook_event_name": "SessionStart", "source": "startup", "transcript_path": pre2, "session_id": "i"})[1] == "", True))
dip = "dip"
r1 = prompt(transcript(["а"], tokens=90000), dip); r2 = prompt(transcript(["а"], tokens=89000), dip)
checks.append(("объём чуть упал без сжатия — второй раз молчит", bool(r1) and r2 == "", True))
run({"hook_event_name": "PreCompact", "transcript_path": codex, "session_id": "codex"})
checks.append(("Codex сразу после сжатия — объём считается от размера на момент сжатия, молчит", prompt(codex, "codex") == "", True))
foreign = os.path.join(NOTES, "foreign.txt"); open(foreign, "w").write("x"); os.utime(foreign, (time.time() - 20 * 86400,) * 2)
write_note("i", "своя старая заметка текущей сессии", age=20 * 86400)
os.makedirs(NOTES, exist_ok=True)
json.dump({"last": 200000, "near": True}, open(os.path.join(NOTES, "rs.state.json"), "w"))
prompt(transcript(["а"], tokens=60000), "rs")
checks.append(("объём упал вдвое ниже порога — ограничитель сброшен, на 110 тыс. напоминает",
               "заметки сессии ещё нет" in prompt(transcript(["а"], tokens=110000), "rs"), True))
json.dump({"last": 90000}, open(os.path.join(NOTES, "nw.state.json"), "w"))
run({"hook_event_name": "PreCompact", "transcript_path": bg, "session_id": "nw"})
checks.append(("перед сжатием без слов пользователя в хвосте — сжатие всё равно запоминается",
               json.load(open(os.path.join(NOTES, "nw.state.json"))).get("base_bytes", 0) > 0, True))
old = os.path.join(NOTES, "0c1d2e3f-0000-4000-8000-123456789abc.md")
open(old, "w").write("x")
os.utime(old, (time.time() - 20 * 86400,) * 2)
doc = os.path.join(NOTES, "my-old-doc.md")  # не заметка сессии: имя не UUID
open(doc, "w").write("x")
os.utime(doc, (time.time() - 20 * 86400,) * 2)
run({"hook_event_name": "PreCompact", "transcript_path": pre2, "session_id": "i"})
checks.append(("заметка старше 14 суток удаляется", os.path.exists(old), False))
checks.append(("старый чужой документ в папке заметок не удаляется", os.path.exists(doc), True))
checks.append(("чужой файл и заметка текущей сессии не удаляются", os.path.exists(foreign) and os.path.exists(note_path("i")), True))
checks.append(("мусор на входе — код 0", subprocess.run([sys.executable, HOOK], input="не json",
                                                         capture_output=True, text=True, encoding="utf-8", env=ENV).returncode, 0))
checks.append(("JSON-список на входе — код 0", subprocess.run([sys.executable, HOOK], input="[1]",
                                                               capture_output=True, text=True, encoding="utf-8", env=ENV).returncode, 0))
checks.append(("нет файла переписки — код 0, молчит",
               run({"hook_event_name": "SessionStart", "source": "compact", "transcript_path": "/nonexistent", "session_id": "z"}), (0, "")))

bad = [(n, got, want) for n, got, want in checks if got != want]
for n, got, want in checks:
    print(("ok   " if got == want else "FAIL ") + n)
print("%d из %d" % (len(checks) - len(bad), len(checks)))
sys.exit(1 if bad else 0)
