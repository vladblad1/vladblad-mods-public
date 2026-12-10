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


if __name__ == "__main__":
    unittest.main()
