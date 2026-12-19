"""Exercise examples through an extracted or installed plugin, using fictional data only."""
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import os

DEFAULT = Path(__file__).resolve().parents[2] / "plugins" / "health-guardian"
ROOT = Path(os.environ.get("GUARDIAN_TEST_PLUGIN", DEFAULT))


def example(path):
    return json.loads(re.search(r"```json\n(.*?)\n```", (ROOT / path).read_text(encoding="utf-8"), re.S)[1])


def cli(*args, data=None, status=0):
    command = [sys.executable, "-I", "-B", str(ROOT / "scripts" / args[0]), *args[1:]]
    proc = subprocess.run(command, capture_output=True, text=True, input=json.dumps(data), timeout=15)
    if proc.returncode != status:
        raise AssertionError((proc.returncode, proc.stderr))
    return json.loads(proc.stdout or proc.stderr)


class InstalledPlugin(unittest.TestCase):
    def test_guide_examples(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp).resolve() / "Case A"
            owner = cli("record.py", "init", directory)
            profile = owner["profile_id"]
            def run(action, *args, **kwargs):
                return cli("record.py", action, directory, "--profile", profile, *args, **kwargs)
            self.assertEqual(run("history")["events"], [])
            payload = example("references/record.md")
            payload.update(owner)
            closure = payload["events"].pop()
            owner = run("append", data=payload)
            before = run("report", "--on", "2030-01-05")
            self.assertFalse(any(row["due"] for row in before["cases"]))
            after = run("report", "--on", "2030-01-05", "--event", "report-arrived")
            self.assertEqual([row["id"] for row in after["cases"] if row["due"]], ["c2"])
            batch = example("skills/lab-intake/references/batch.md")
            batch["profile_id"] = profile
            for reading in batch["readings"]:
                reading["documents"][0]["pages"][0]["profile_id"] = profile
            self.assertEqual(cli("reconcile.py", data=batch)["status"], "verified")
            envelope = dict(owner, date="2030-01-06", batch=batch, case_id="c2")
            owner = run("import-labs", data=envelope)
            run("import-labs", data=dict(envelope, **owner), status=2)
            owner = run("append", data=dict(owner, events=[closure]))
            report = run("report", "--on", "2030-01-11", "--event", "report-arrived")
            self.assertEqual([row["id"] for row in report["cases"] if row["due"]], ["c1"])
            self.assertEqual([row["value"] for row in report["labs"]], ["<0,3"])
            self.assertEqual(report["facts"][-1]["data"]["page_note"], batch["readings"][0]["documents"][0]["pages"][0]["notes"][0])
            self.assertEqual(report["revision"], 3)


if __name__ == "__main__":
    unittest.main()
