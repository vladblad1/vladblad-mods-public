"""Exercise the public hook commands with temporary files, including the Codex adapter."""
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

PLUGIN = Path(__file__).resolve().parents[2]
HOOK = PLUGIN / "scripts/read-repeat-guard.py"
ADAPTER = PLUGIN / "codex/codex-hook.py"


class LargeRead(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "large.txt"
        self.path.write_text("я" * 24001, encoding="utf-8")
        self.env = dict(os.environ, READ_GUARD_STATE=str(self.root / "state"))
        self.env.pop("READ_GUARD_MAX_CHARS", None)
        self.env.pop("AGENTS_HARNESS", None)

    def call(self, mode="pre", session="first", agent=None, **args):
        payload = {"session_id": session, "agent_id": agent, "tool_name": "Read",
                   "tool_input": {"file_path": str(self.path), **args}}
        proc = subprocess.run([sys.executable, str(HOOK), mode], input=json.dumps(payload),
                              env=self.env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 2 if proc.stderr else 0, proc.stderr)
        return proc.stderr

    def denied(self, **args):
        reason = self.call(**args)
        for word in ("offset", "limit", "grep", "repeat"):
            self.assertIn(word, reason.lower(), reason)

    def test_characters_not_bytes_or_lines(self):
        self.assertIn("24000", self.call())
        self.path.write_text("я" * 24000, encoding="utf-8")
        self.assertEqual(self.call(session="boundary"), "")

    def test_retry_once_then_normal_duplicate_check(self):
        self.denied()
        self.assertEqual(self.call(), "")
        self.denied()  # no PostToolUse, so the first retry must already be spent
        self.assertEqual(self.call(), "")
        self.assertEqual(self.call("post"), "")
        for _ in range(2):
            self.assertIn("already in context", self.call())
        self.assertEqual(self.call("compact"), "")
        self.denied()

    def test_retry_is_exact_and_scoped(self):
        self.denied()
        self.denied(agent="worker")
        self.denied(session="second")
        self.denied(allow_large=False)
        self.assertEqual(self.call(limit=1), "")
        self.assertEqual(self.call(), "")
        self.assertEqual(self.call(agent="worker"), "")
        self.assertEqual(self.call(session="second"), "")

    def test_retry_does_not_survive_change_or_compaction(self):
        self.denied()
        old = self.path.stat()
        self.path.write_text("b" * 24001, encoding="utf-8")
        os.utime(self.path, ns=(old.st_atime_ns, old.st_mtime_ns))
        self.denied()
        self.call("compact")
        self.denied()

    def test_each_explicit_request_skips_size(self):
        for key, value in [("offset", 0), ("limit", 1), ("allow_large", True)]:
            with self.subTest(key=key):
                self.assertEqual(self.call(session=key, **{key: value}), "")

    def test_non_text(self):
        for ext in (".PNG", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp",
                    ".ico", ".tif", ".tiff", ".avif", ".heic", ".heif", ".PDF", ".ipynb"):
            with self.subTest(ext=ext):
                path = self.path.with_suffix(ext)
                path.write_bytes(self.path.read_bytes())
                self.assertEqual(self.call(file_path=str(path)), "")
        for prefix in (b"\xff", b"\x00"):
            self.path.write_bytes(prefix + b"x" * 25000)
            self.assertEqual(self.call(), "")

    def test_configurable_and_disabled(self):
        self.path.write_bytes(b"abcde")
        self.env["READ_GUARD_MAX_CHARS"] = "4"
        self.denied()
        self.env["READ_GUARD_MAX_CHARS"] = "0"
        self.path.write_bytes(b"x" * 25000)
        self.assertEqual(self.call(), "")
        self.call("post")
        self.assertIn("already in context", self.call())

    def test_failure_allows_read(self):
        self.env["READ_GUARD_MAX_CHARS"] = "oops"
        self.assertEqual(self.call(), "")
        self.env.pop("READ_GUARD_MAX_CHARS")
        state = self.root / "state"
        state.mkdir(exist_ok=True)
        (state / "first.json").write_bytes(b"{broken")
        self.assertEqual(self.call(), "")
        self.assertEqual(self.call("post"), "")
        self.assertIn("already in context", self.call())
        self.assertEqual(self.call(file_path=str(self.root / "missing")), "")
        self.env["READ_GUARD_STATE"] = str(self.path)  # cannot store a retry here
        self.assertEqual(self.call(session="other"), "")

    def test_cannot_save_retry(self):
        payload = {"session_id": "first", "tool_name": "Read",
                   "tool_input": {"file_path": str(self.path)}}
        with patch.dict(os.environ, self.env, clear=True), patch.object(sys, "argv", [str(HOOK), "pre"]), \
                patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), \
                patch.object(sys, "stderr", io.StringIO()) as errors, \
                patch.object(Path, "touch", side_effect=PermissionError) as write:
            with self.assertRaises(SystemExit) as result:
                runpy.run_path(str(HOOK), run_name="__main__")
            write.assert_called_once()
            self.assertEqual(result.exception.code, 0)
            self.assertEqual(errors.getvalue(), "")

    def test_parallel_successes_keep_both_reads(self):
        with patch.dict(os.environ, self.env, clear=True):
            guard = runpy.run_path(str(HOOK))
        record = guard["record"]
        original_load = guard["load"]
        both_loaded = threading.Barrier(2)

        def slow_load(session):
            history = original_load(session)
            try:
                both_loaded.wait(timeout=0.3)
            except threading.BrokenBarrierError:
                pass  # with a lock the second load waits for the first save
            return history

        with patch.dict(record.__globals__, load=slow_load), ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda key: record("first", key), ["one", "two"]))
        self.assertEqual(set(guard["load"]("first")), {"one", "two"})

    def test_codex_cat_still_checks_only_repeats(self):
        def cat(mode, command="cat large.txt"):
            event = "PreToolUse" if mode == "pre" else "PostToolUse"
            data = {"session_id": "codex", "cwd": str(self.root), "tool_name": "exec_command",
                    "tool_input": {"cmd": command}}
            args = [sys.executable, str(ADAPTER), "--event", event, "--script", HOOK.name, mode]
            result = subprocess.run(args, input=json.dumps(data), capture_output=True, text=True,
                                    env=self.env, encoding="utf-8", check=True)
            return json.loads(result.stdout or "{}")

        self.assertEqual(cat("pre"), {})
        self.assertEqual(cat("post"), {})
        (self.root / "other.txt").write_bytes(b"other")
        self.assertEqual(cat("pre", "cat -n large.txt"), {})
        self.assertEqual(cat("pre", "cat large.txt other.txt"), {})
        output = cat("pre")["hookSpecificOutput"]
        self.assertEqual(output["permissionDecision"], "deny")
        self.assertIn("already in context", output["permissionDecisionReason"])


if __name__ == "__main__":
    unittest.main()
