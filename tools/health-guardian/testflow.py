"""End-to-end import checks. All reports, subjects and cases are fictional."""

import copy
import json
import runpy
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
record = runpy.run_path(str(HERE / "testrecord.py"))
reconcile = runpy.run_path(str(HERE / "testreconcile.py"))
CASE = record["CASE"]
DAY = record["DAY"]
page = reconcile["page"]


class ImportTest(record["RecordCLI"]):
    def setUp(self):
        super().setUp()
        self.append(CASE)
        batch = reconcile["example"]()
        batch["profile_id"] = self.owner["profile_id"]
        for i in (0, 1):
            page(batch, i)["profile_id"] = self.owner["profile_id"]
        self.request = dict(self.owner, case_id="c", date=DAY, batch=batch)

    def submit(self, request, fail=False):
        result = self.cli("import-labs", raw=json.dumps(request), fail=fail)
        if not fail:
            self.owner = result
        return result

    def test_exact_import_and_retry(self):
        b = self.request["batch"]
        b["inventory"][0]["pages"].append({"rows": 0, "notes": 0})
        for i in (0, 1):
            p = page(b, i)
            p["rows"][0].update(unit=None, reference=None, registration=None,
                                absent={"unit": "qualitative", "reference": "not shown",
                                        "registration": "not shown"},
                                sample_id="first", note="  literal *  ", method=None)
            blank = dict(p, number=2, rows=[], notes=[], empty_reason="Blank back")
            b["readings"][i]["documents"][0]["pages"].insert(i, blank)
        self.submit(self.request)
        self.assertEqual(self.owner["revision"], 2)
        report = self.cli("report", "--on", DAY)
        prefix = "sha256:" + b["inventory"][0]["sha256"] + ":p1:"
        source = prefix + "r1"
        row = page(b, 1)["rows"][0]
        self.assertEqual(report["labs"], [dict(row, type="lab", id=source, source=source,
                                               date=DAY, case_id="c")])
        self.assertEqual(report["facts"][0]["id"], prefix + "n1")
        self.assertEqual(report["facts"][0]["data"],
                         {"case_id": "c", "page_note": page(b, 1)["notes"][0]})
        self.assertEqual(report["facts"][1]["data"], {"case_id": "c", "empty_reason": "Blank back"})
        self.assertEqual(self.cli("report", "--on", "2029-12-31")["labs"], [])
        old = self.db.read_bytes()
        self.submit(self.request, fail=True)
        self.submit(dict(self.request, revision=2), fail=True)
        self.assertEqual(old, self.db.read_bytes())
        self.assertEqual(self.cli("history")["events"], [CASE] + report["labs"] + report["facts"])

    def test_profile_switch_blocks_rows_and_notes(self):
        other = self.cli("init", folder=self.folder.parent / "other")
        profile = other["profile_id"]
        old = self.db.read_bytes()
        self.submit(dict(self.request, profile_id=profile), fail=True)
        self.submit(dict(self.request, batch=dict(self.request["batch"], profile_id=profile)),
                    fail=True)
        batch = self.request["batch"]
        for i in (0, 1):
            page(batch, i)["profile_id"] = profile
        self.submit(self.request, fail=True)
        batch["profile_id"] = profile
        self.submit(self.request, fail=True)
        self.assertEqual(old, self.db.read_bytes())

    def test_verification_cannot_be_skipped(self):
        old = self.db.read_bytes()
        for change in ({"revision": 0}, {"revision": True}, {"case_id": "missing"},
                       {"date": "2029-12-31"}, {"batch": {"status": "verified"}},
                       {"events": [record["LAB"]]}, {"status": "verified"}):
            self.submit(dict(self.request, **change), fail=True)
        for problem in ("absent", "missing", "conflict", "reader", "partial", "extra", "note"):
            with self.subTest(problem=problem):
                request = copy.deepcopy(self.request)
                batch = request["batch"]
                if problem in ("absent", "missing"):
                    for i in (0, 1):
                        row = page(batch, i)["rows"][0]
                        if problem == "absent":
                            row.update(collection=None, absent={"collection": "not printed"})
                        else:
                            del row["collection"]
                elif problem == "conflict":
                    page(batch)["rows"][0]["value"] = "0.3"
                elif problem == "reader":
                    batch["readings"].pop()
                elif problem == "extra":
                    page(batch)["rows"][0]["case_id"] = "different"
                elif problem == "note":
                    page(batch)["notes"][0] = "Different"
                else:
                    page(batch)["quality"] = "partial"
                failure = self.submit(request, fail=True)
                self.assertNotIn("Example marker", str(failure))
        self.append(record["LAB"], fail=True)
        self.assertEqual(old, self.db.read_bytes())

    def test_mixed_import_is_atomic(self):
        self.submit(self.request)
        saved = self.db.read_bytes()
        request = dict(self.request, **self.owner)
        batch = request["batch"]
        # The first document is valid and new. The second digest already exists.
        doc = dict(batch["inventory"][0], sha256="b" * 64)
        batch["inventory"].insert(0, doc)
        for reading in batch["readings"]:
            new = copy.deepcopy(reading["documents"][0])
            new["sha256"] = doc["sha256"]
            new["pages"][0]["rows"][0]["name"] = "Another marker"
            reading["documents"].insert(0, new)
        failure = self.submit(request, fail=True)
        self.assertIn("already imported", failure["error"])
        self.assertEqual(saved, self.db.read_bytes())
        self.assertEqual(len(self.cli("report", "--on", DAY)["labs"]), 1)

    def test_notes_only_still_require_a_real_case(self):
        batch = self.request["batch"]
        for i in (0, 1):
            page(batch, i)["rows"] = []
        batch["inventory"][0]["pages"][0]["rows"] = 0
        self.submit(dict(self.request, case_id="bad"), fail=True)
        self.submit(self.request)
        report = self.cli("report", "--on", DAY)
        self.assertEqual(report["labs"], [])
        self.assertEqual(len(report["facts"]), 1)


if __name__ == "__main__":
    unittest.main()
