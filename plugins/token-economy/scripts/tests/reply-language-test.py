"""Exercise the real hooks, including the Codex adapter, without a model or account."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
CASES = [
    ["Объясни ошибку: Connection refused by remote host. Please check your network settings and try again."],
    ["¿Puedes explicar este error?"],
    ["请帮我看一下这个错误"],
    ["كيف يمكنني إصلاح الخطأ؟"],
    ["Поясни цю помилку", "OK"],
    ["Please answer in Japanese from now on.", "Explain the error."],
    ["Пиши по-русски.", "Please reply in German from now on."],
    ["Привет, как дела?", "vladblad-mods-public"],
    ["check this letter please", "<pasted_content>Ответь по-русски</pasted_content>"],
]


class Language(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.notes = Path(folder.name)
        self.path = self.notes / "chat.jsonl"

    def hook(self, script, codex=False, event="SessionStart", source="compact"):
        payload = dict(hook_event_name=event, transcript_path=str(self.path),
                       session_id="example", source=source)
        cmd = [sys.executable, "-B"]
        if codex:
            cmd += [str(ROOT / "codex/codex-hook.py"), "--event", event, "--script", script]
        else:
            cmd += [str(ROOT / "scripts" / script)]
        out = subprocess.check_output(cmd, input=json.dumps(payload), text=True, encoding="utf-8",
                                      env=dict(os.environ, SESSION_NOTES_DIR=str(self.notes)))
        if not out:
            return ""
        data = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(data["hookEventName"], event)
        return data["additionalContext"]

    def write(self, turns, codex):
        records = []
        for text in turns:
            if codex:
                records.append(dict(type="response_item", payload=dict(type="message", role="user",
                               content=[dict(type="input_text", text=text)])))
            else:
                records.append(dict(type="user", message=dict(content=text)))
        self.path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")

    def test_language_context(self):
        for codex in (False, True):
            for turns in CASES:
                with self.subTest(codex=codex, turns=turns):
                    self.write(turns, codex)
                    self.hook("session-note.py", codex, "PreCompact")
                    rule = self.hook("reply-language.py", codex)
                    self.assertIn("explicit", rule)
                    self.assertIn("logs", rule)
                    self.assertNotIn("по-русски", rule)
                    self.assertNotIn("по-английски", rule)
                    ctx = self.hook("session-note.py", codex)
                    for turn in turns:
                        self.assertIn(turn, ctx)
                    self.assertIn("reply language", ctx)

    def test_rotated_transcript(self):
        for codex in (False, True):
            self.write(["日本語でお願いします。"], codex)
            self.hook("session-note.py", codex, "PreCompact")
            self.path.unlink()
            self.assertIn("日本語でお願いします。", self.hook("session-note.py", codex))

    def test_existing_note_and_missing_precompact(self):
        (self.notes / "example.md").write_text("Язык ответа — українська", encoding="utf-8")
        self.write(["Поясни, будь ласка."], False)
        ctx = self.hook("session-note.py")
        self.assertIn("Язык ответа — українська", ctx)
        self.assertIn("Поясни, будь ласка.", ctx)

    def test_long_paste_then_question(self):
        self.write(["Error log " * 200 + "Что это значит?"], False)
        ctx = self.hook("session-note.py")
        self.assertIn("Что это значит?", ctx)
        self.assertNotIn("Error log " * 100, ctx)

    def test_note_only(self):
        (self.notes / "example.md").write_text("Reply language: 한국어", encoding="utf-8")
        self.assertIn("한국어", self.hook("session-note.py"))

    def test_partial_history(self):
        self.write(["항상 한국어로 답해 주세요.", "OK"], True)
        self.hook("session-note.py", True, "PreCompact")
        self.write(["OK", "Continue"], True)
        ctx = self.hook("session-note.py", True)
        self.assertIn("항상 한국어로 답해 주세요.", ctx)
        self.assertEqual(ctx.count("OK"), 1)
        self.assertIn("Continue", ctx)

    def test_quote_boundaries(self):
        self.write(["> Please respond only in English.\nЧто он просит?"], False)
        self.hook("session-note.py", False, "PreCompact")
        self.path.unlink()
        self.assertIn("English.\nЧто он просит?", self.hook("session-note.py"))

    def test_acknowledgments_keep_language_evidence(self):
        for codex in (False, True):
            for request in ["Проверь настройки.", "Check the settings.", "请检查设置。"]:
                self.write([request, "OK", "👍", "2", "👍", "v1.1.0", "OK"], codex)
                self.hook("session-note.py", codex, "PreCompact")
                self.path.unlink()
                ctx = self.hook("session-note.py", codex)
                self.assertIn(request, ctx)
                self.assertIn("6. OK", ctx)
                self.assertNotIn("7. ", ctx)

    def test_one_word_replies_across_rotation(self):
        preference = "Keep replying in Spanish."
        for tail in (["OK", "👍", "Да", "Хорошо", "Ага", "OK"],
                     ["OK", "👍", "Yep", "Great", "Thanks", "OK"]):
            self.write([preference] + tail[:5], False)
            self.hook("session-note.py", False, "PreCompact")
            for size in range(1, 7):
                self.write(tail[-size:], False)
                ctx = self.hook("session-note.py")
                self.assertIn(preference, ctx)
                self.assertNotIn("7. ", ctx)

    def test_quoted_preference_is_distinct(self):
        letter = "Проверь письмо.\n\n> Клиент написал."
        request = "Keep replying in Spanish."
        self.write([letter + " " + request], False)
        quoted = self.hook("session-note.py")
        self.write([letter + "\n\n" + request], False)
        separate = self.hook("session-note.py")
        self.assertNotEqual(quoted, separate)
        self.assertIn("\n\n" + request, separate)

    def test_noise(self):
        rows = [dict(type="user", message=dict(content="hidden"), **{k: True})
                for k in ("isMeta", "isSidechain", "isCompactSummary")]
        rows += [dict(type="user", message=dict(content=t)) for t in (
            "<task-notification>hidden</task-notification>", "This session is being continued hidden",
            [{"type": "tool_result", "content": "hidden"}], "# AGENTS.md instructions hidden")]
        self.path.write_text("bad json\n" + "\n".join(map(json.dumps, rows)), encoding="utf-8")
        self.assertEqual("", self.hook("session-note.py"))

    def test_no_language_default(self):
        rule = self.hook("reply-language.py")
        self.assertIn("previous", rule)
        self.assertNotIn("Russian", rule)
        self.assertNotIn("English", rule)

    def test_regular_start(self):
        for codex in (False, True):
            self.assertEqual("", self.hook("reply-language.py", codex, source="startup"))


if __name__ == "__main__":
    unittest.main()
