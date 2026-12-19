"""Exercise the real CLI with synthetic data and disposable stores."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "plugins" / "health-guardian" / "scripts" / "record.py"
DAY = "2030-01-01"
BASE = {"source": "synthetic intake", "date": DAY}
CASE = dict(BASE, type="case", id="c", kind="prevention", title="Example",
            status="open", review_on="2030-01-10")
FACT = dict(BASE, type="fact", id="f", data={"any": [{"記録": 4}, None]})
LAB = dict(BASE, type="lab", id="l", case_id="c", source="demo:p2:r1", name="Test",
           value="<0.02", unit="U", reference=None, collection=DAY, registration=None,
           specimen=None, method=None, note=None,
           absent={"registration": "not printed", "reference": "not on report"})


class RecordCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "demo ? ü"
        self.owner = self.cli("init")
        self.db = self.folder / "record.sqlite3"

    def cli(self, command, *extra, raw="", folder=None, owner=None, fail=False):
        args = [sys.executable, "-I", "-B", str(SCRIPT), command, str(folder or self.folder)]
        if command != "init":
            args.extend(["--profile", (owner or self.owner)["profile_id"]])
        result = subprocess.run(args + list(extra), input=raw, text=True, capture_output=True)
        self.assertEqual(result.returncode, 2 if fail else 0, result.stderr)
        self.assertEqual(result.stdout if fail else result.stderr, "")
        return json.loads(result.stderr if fail else result.stdout)

    def append(self, *events, fail=False, **changes):
        batch = dict(self.owner, events=list(events))
        batch.update(changes)
        result = self.cli("append", raw=json.dumps(batch), fail=fail)
        if not fail:
            self.owner = result


class RecordTest(RecordCLI):
    def test_timeline(self):
        active = dict(BASE, type="case", id="a", title="Follow up", kind="active",
                      status="unknown", note="No prior report available")
        booked = dict(BASE, type="update", id="u", case_id="c", date="2030-01-03",
                      status="booked", appointment_on="2030-01-08")
        waiting = dict(booked, id="w", date="2030-01-09", status="waiting", review_event="form")
        del waiting["appointment_on"]
        later = dict(waiting, id="d", date="2030-01-12", status="deferred", note="away",
                     review_on="2030-03-01")
        closed = dict(BASE, type="update", id="z", case_id="c", date="2030-02-01",
                      status="closed", result="report recorded")
        self.append(CASE, FACT, active)
        self.append(booked, waiting, later, closed)
        report = self.cli("report", "--on", DAY)
        self.assertEqual(report["revision"], 2)
        self.assertEqual(report["facts"], [FACT])
        self.assertEqual(report["labs"], [])
        self.assertFalse(report["cases"][0]["due"])
        self.assertTrue(report["cases"][1]["needs_schedule"])
        for on, event, state, due in [("2030-01-08", "x", "booked", True),
                                      ("2030-01-10", "x", "waiting", False),
                                      ("2030-01-10", "form", "waiting", True),
                                      ("2030-01-13", "x", "deferred", False),
                                      ("2030-03-01", "form", "closed", False)]:
            c = self.cli("report", "--on", on, "--event", event)["cases"][0]
            self.assertEqual((c["id"], c["status"], c["due"]), ("c", state, due))
        self.assertEqual(c["result"], closed["result"])
        self.append(dict(booked, id="again"), fail=True)
        self.assertEqual(self.cli("history")["events"], [CASE, FACT, active, booked,
                                                       waiting, later, closed])

    def test_validation_atomicity_and_duplicates(self):
        self.append(CASE)
        old = self.db.read_bytes()
        for bad in [LAB, dict(FACT, id="sha256:reserved", data={"x":"y"}),
                    dict(CASE, id="c2", review_on="2030-01-15"), dict(FACT, id="f2"),
                    dict(FACT, id="bad", extra=True), dict(FACT, id="y", date="2030-02-29"),
                    dict(BASE, type="update", id="z", case_id="c", status="closed"),
                    dict(BASE, type="update", id="u", case_id="c", status="deferred", note="later"),
                    dict(CASE, id="unknown", title="Other", status="unknown"),
                    dict(BASE, type="update", id="u", case_id="c", status="unknown"),
                    {}, [], None]:
            self.append(FACT, bad, fail=True)
        self.append(FACT, revision=0, fail=True)
        self.append(FACT, revision=True, fail=True)
        self.cli("append", raw='{"revision":0,"revision":1}', fail=True)
        self.cli("report", "--on", "2030-02-29", fail=True)
        self.assertEqual(self.db.read_bytes(), old)

    def test_exact_decimal_fact_or_rejection(self):
        for literal in ("1e-9999", "1.0000000000000001", "1.23", "NaN", "1e9999"):
            raw = json.dumps(dict(self.owner, events=[dict(FACT, data={"v": "VALUE"})]))
            self.cli("append", raw=raw.replace('"VALUE"', literal), fail=True)
        exact = dict(FACT, data={"values": ["1e-9999", "1.0000000000000001", 0, 7]})
        self.append(exact)
        self.assertEqual(self.cli("history")["events"], [exact])

    def test_backdated_case_overlap_and_recurrence(self):
        close = dict(BASE, type="update", id="u", case_id="c", status="closed",
                     result="Done", date="2030-01-09")
        self.append(CASE, close)
        again = dict(CASE, id="next", title="EXAMPLE", date="2030-01-03")
        self.append(again, fail=True)
        self.assertEqual(len(self.cli("report", "--on", "2030-01-05")["cases"]), 1)
        self.append(dict(again, date="2030-01-09", note="Recurrence of c"))
        review = self.cli("report", "--on", "2030-01-10")
        self.assertEqual([c["status"] for c in review["cases"]], ["closed", "open"])
        self.append(dict(CASE, id="historical", date="2029-01-01"),
                    dict(close, id="archived", case_id="historical", date="2029-12-31"))

    def test_documented_example(self):
        guide = (SCRIPT.parents[1] / "references" / "record.md").read_text(encoding="utf-8")
        batch = json.loads(guide.split("```json")[1].split("```")[0])
        self.append(*batch["events"])
        report = self.cli("report", "--on", "2030-01-05", "--event", "report-arrived")
        self.assertTrue(report["cases"][1]["due"])
        self.assertFalse(report["labs"])
        later = self.cli("report", "--on", "2030-01-10")
        self.assertEqual(later["cases"][1]["status"], "closed")
        self.assertEqual(later["labs"], [])

    def test_repository_cannot_be_a_record_location(self):
        for name in ("repository", "worktree"):
            project = self.folder.parent / name
            private = project / "deep"
            private.mkdir(parents=True)
            marker = project / ".git"
            if name == "repository":
                marker.mkdir()
            else:
                marker.write_text("gitdir: elsewhere", encoding="utf-8")
            self.cli("init", folder=private / "new", fail=True)
            self.assertFalse((private / "new").exists())

    def test_isolation_and_paths(self):
        self.append(FACT)
        self.cli("init", fail=True)
        self.cli("init", folder="relative", fail=True)
        other = self.folder.parent / "other"
        second = self.cli("init", folder=other)
        self.cli("history", folder=other, fail=True)
        self.cli("history", owner=second, fail=True)
        self.append(CASE, profile_id=second["profile_id"], fail=True)
        self.assertEqual(self.cli("history", folder=other, owner=second)["events"], [])
        self.assertEqual(self.cli("history")["events"], [FACT])
        link = self.folder.parent / "link"
        link.symlink_to(self.folder, target_is_directory=True)
        self.cli("history", folder=link, fail=True)
        missing = self.folder.parent / "missing"
        self.cli("history", folder=missing, fail=True)
        self.assertFalse(missing.exists())

    def test_corruption_refuses_reads_and_writes(self):
        self.append(FACT)
        conn = sqlite3.connect(self.db)
        try:
            conn.execute("UPDATE batches SET body = replace(body, 'synthetic', 'other')")
            conn.commit()
        finally:
            conn.close()
        old = self.db.read_bytes()
        self.cli("history", fail=True)
        self.append(CASE, fail=True)
        self.assertEqual(self.db.read_bytes(), old)
        self.db.write_bytes(old[:99])
        self.cli("report", "--on", DAY, fail=True)
        self.append(CASE, fail=True)
        self.assertEqual(self.db.read_bytes(), old[:99])


if __name__ == "__main__":
    unittest.main()
