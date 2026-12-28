"""Offline migration and packaging regression tests. Uses a temporary home."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/token-economy"


class Migration(unittest.TestCase):
    def test_previous_folder_is_not_lost(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            env = dict(os.environ, HOME=tmp, USERPROFILE=tmp, CLAUDE_CONFIG_DIR=str(home / ".claude"),
                       CODEX_HOME=str(home / ".codex"), SESSION_NOTES_DIR=str(home / "new"))
            path = home / ".codex/hooks.json"
            path.parent.mkdir()
            keep = {"type": "command", "command": "echo keep"}
            old = {"type": "command", "command": "python3 /plugins/token-economy/codex/codex-hook.py "
                   "--event PreCompact --notes ~/old --script session-note.py"}
            before = json.dumps({"hooks": {"PreCompact": [{"hooks": [old, keep]}]}, "other": 42})
            path.write_text(before)
            cmd = [sys.executable, str(PLUGIN / "setup.py")]
            result = subprocess.run(cmd + ["--remove"], env=env, capture_output=True, text=True)
            self.assertIn("SESSION_NOTES_DIR", result.stderr)
            self.assertEqual(path.read_text(), before)
            env["SESSION_NOTES_DIR"] = str(home / "old")
            subprocess.run(cmd + ["--check"], env=env, capture_output=True, check=True)
            self.assertEqual(path.read_text(), before)
            for _ in range(2):
                subprocess.run(cmd + ["--remove"], env=env, capture_output=True, check=True)
                self.assertEqual(json.loads(path.read_text()),
                                 {"hooks": {"PreCompact": [{"hooks": [keep]}]}, "other": 42})

    def test_clients_use_separate_commands(self):
        for manifest, default, marker in [(".codex-plugin", None, "PLUGIN_ROOT}/codex/codex-hook.py"),
                                          (".claude-plugin", "./hooks/hooks.json", "CLAUDE_PLUGIN_ROOT}/scripts/")]:
            config = json.loads((PLUGIN / manifest / "plugin.json").read_text())
            data = json.loads((PLUGIN / config.get("hooks", default)).read_text())
            commands = [h["command"] for groups in data["hooks"].values() for group in groups for h in group["hooks"]]
            self.assertEqual(len(commands), 9)
            self.assertTrue(all(marker in command for command in commands))

    def note_hook(self, home, **payload):
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), SESSION_NOTES_DIR=str(home / "notes"))
        result = subprocess.run([sys.executable, str(PLUGIN / "scripts/session-note.py")],
                                input=json.dumps(dict(payload, session_id="s")), env=env,
                                capture_output=True, text=True, encoding="utf-8", check=True)
        return json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]

    def test_note_starts_with_next_step_and_ends_with_facts(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            chat = home / "chat.jsonl"
            chat.write_text("".join(json.dumps(row) + "\n" for row in [
                {"type": "user", "timestamp": "2099-01-01T00:00:00Z",
                 "message": {"role": "user", "content": "Please compare the suppliers"}}] * 3 + [
                {"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}],
                 "usage": {"input_tokens": 90000}}}]), encoding="utf-8")
            prompt = dict(hook_event_name="UserPromptSubmit", transcript_path=str(chat), prompt="Please continue")
            create = self.note_hook(home, **prompt)
            self.assertLess(create.index("next step first"), create.index("reply language"))
            self.assertLess(create.index("progress"), create.index("reusable facts"))
            (home / "notes/s.state.json").unlink()
            note = home / "notes/s.md"
            note.write_text("Next step: call the second supplier\n" + "x" * 6000 + "TAIL", encoding="utf-8")
            update = self.note_hook(home, **prompt)
            self.assertIn("Update private note", update)
            self.assertLess(update.index("next step first"), update.index("reusable facts"))
            # A long note loses its tail at compaction, so the next step must survive at the top.
            restored = self.note_hook(home, hook_event_name="SessionStart", source="compact",
                                      transcript_path=str(chat))
            self.assertIn("Next step: call the second supplier", restored)
            self.assertIn("Note truncated", restored)
            self.assertNotIn("TAIL", restored)


if __name__ == "__main__":
    unittest.main()
