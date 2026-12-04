#!/usr/bin/env python3
"""Тесты reply-language.py на временной записи разговора."""
import json, os, subprocess, sys, tempfile
HOOK = os.path.join(os.path.dirname(__file__), "..", "reply-language.py")
tmp = tempfile.mkdtemp()


def transcript(*user_texts):
    p = os.path.join(tmp, "t%d.jsonl" % len(os.listdir(tmp)))
    with open(p, "w") as f:
        for t in user_texts:
            f.write(json.dumps({"type": "user", "message": {"role": "user", "content": t}}) + "\n")
            f.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}}) + "\n")
    return p


def note(path, source="compact"):
    r = subprocess.run([sys.executable, HOOK], input=json.dumps({"transcript_path": path, "source": source}),
                       capture_output=True, text=True, encoding="utf-8")
    return r.stdout


checks = []
checks.append(("по-русски — напоминание про русский",
               "пользователь пишет по-русски" in note(transcript("паша ответил?")), True))
checks.append(("одно слово-название после русского — язык не меняет",
               "пользователь пишет по-русски" in note(transcript("предложи название хранилища", "vladblad-mods-public")), True))
checks.append(("сам по-английски — отвечать по-английски",
               "по-английски: отвечай" in note(transcript("паша ответил?", "check this letter please")), True))
checks.append(("вставленное английское письмо язык не задаёт",
               "пользователь пишет по-русски" in note(transcript(
                   "<pasted_content id=x>Hi Peter, I suggest laser engraving over the anodizing</pasted_content>")), True))
checks.append(("вставленное письмо и слова пользователя по-английски — английский",
               "по-английски: отвечай" in note(transcript(
                   "<pasted_content id=x>Привет, вот письмо</pasted_content> translate it for the client")), True))
checks.append(("уведомление о фоновой работе не в счёт",
               "пользователь пишет по-русски" in note(transcript("как дела?", "<task-notification>done in English</task-notification>")), True))
checks.append(("пересказ сжатия и служебные вставки не в счёт",
               "пользователь пишет по-русски" in note(transcript(
                   "почему ты отвечаешь на англ?",
                   "This session is being continued from a previous conversation that ran out of context.",
                   "Stop hook feedback: something in English")), True))
checks.append(("нет записи разговора — по-русски",
               "пользователь пишет по-русски" in note(os.path.join(tmp, "nope.jsonl")), True))
checks.append(("обычный старт сессии — молчит", note(transcript("привет"), source="startup"), ""))

bad = [(n, got, want) for n, got, want in checks if got != want]
for n, got, want in checks:
    print(("ok   " if got == want else "FAIL ") + n)
sys.exit(1 if bad else 0)
