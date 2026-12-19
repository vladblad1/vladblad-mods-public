"""Offline tests based solely on the skill's fictional example."""

import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "health-guardian"
SCRIPT = PLUGIN / "scripts" / "reconcile.py"
DOC = PLUGIN / "skills" / "lab-intake" / "references" / "batch.md"


def example():
    block = re.search(r"```json\n(.*?)\n```", DOC.read_text(encoding="utf-8"), re.S)
    return json.loads(block.group(1))


def page(batch, reader=1):
    return batch["readings"][reader]["documents"][0]["pages"][0]


class ReconciliationTest(unittest.TestCase):
    def invoke(self, payload, status, *args):
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        proc = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), *args],
                              input=raw, capture_output=True, timeout=15)
        self.assertFalse(proc.stderr, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["status"], status, report)
        self.assertEqual(proc.returncode, {"invalid": 2, "verified": 0}.get(status, 1))
        for private in (b"Example marker", b"12345678", b"aaaaaaaaaa", b"Serum"):
            self.assertNotIn(private, proc.stdout)
        return report

    def test_documented_example(self):
        report = self.invoke(example(), "verified")
        self.assertTrue(report["independence_declared"])
        self.assertEqual(report["inventory"], {"documents": 1, "pages": 1, "rows": 1, "notes": 1})

    def test_independence_is_required(self):
        for mode in ("absent", "same", "not_blind"):
            with self.subTest(mode=mode):
                batch = example()
                readers = batch["readings"]
                if mode == "absent":
                    readers.pop()
                elif mode == "same":
                    readers[1]["reader_id"] = readers[0]["reader_id"]
                else:
                    readers[1]["blind"] = False
                self.assertFalse(self.invoke(batch, "provisional")["independence_declared"])

    def test_both_readers_can_miss_a_document_page_row_or_conclusion(self):
        for mode in ("document", "page", "rows", "notes", "unknown"):
            with self.subTest(mode=mode):
                batch = example()
                doc = batch["inventory"][0]
                if mode == "document":
                    batch["inventory"].append(dict(doc, sha256="b" * 64))
                elif mode == "page":
                    doc["pages"].append({"rows": 0, "notes": 0})
                elif mode == "unknown":
                    doc["pages"][0]["rows"] = None
                else:
                    for reader in (0, 1):
                        page(batch, reader)[mode].clear()
                self.invoke(batch, "review")

    def test_blank_pages_count_even_when_reordered(self):
        batch = example()
        batch["inventory"][0]["pages"].append({"rows": 0, "notes": 0})
        for i, reader in enumerate(batch["readings"]):
            reader["documents"][0]["pages"].insert(i, {
                "number": 2, "profile_id": batch["profile_id"], "quality": "complete",
                "rows": [], "notes": [], "empty_reason": "Blank reverse side"
            })
        self.invoke(batch, "verified")
        del batch["readings"][0]["documents"][0]["pages"][0]["empty_reason"]
        self.invoke(batch, "review")

    def test_duplicate_sources_pages_specimens_and_extra_document(self):
        for mode in ("inventory", "document", "page", "row", "extra"):
            with self.subTest(mode=mode):
                batch = example()
                docs = batch["readings"][0]["documents"]
                if mode == "inventory":
                    batch["inventory"] *= 2
                elif mode == "document":
                    docs *= 2
                elif mode == "page":
                    docs[0]["pages"] *= 2
                elif mode == "extra":
                    docs.append(dict(docs[0], sha256="b" * 64))
                else:
                    batch["inventory"][0]["pages"][0]["rows"] = 2
                    for i in (0, 1):
                        rows = page(batch, i)["rows"]
                        rows.append(dict(rows[0], value="6.8"))
                self.invoke(batch, "review")

    def test_distinct_specimens(self):
        batch = example()
        batch["inventory"][0]["pages"][0]["rows"] = 2
        for i in (0, 1):
            rows = page(batch, i)["rows"]
            rows[0]["sample_id"] = "first"
            rows.append(dict(rows[0], sample_id="second"))
        self.invoke(batch, "verified")

    def test_all_row_fields_and_decimal_signs(self):
        changes = {"name": "Y", "value": "0,3", "unit": "U/mL", "reference": "<1,0",
                   "collection": "2025-05-13", "registration": "2025-05-12",
                   "specimen": "Plasma", "method": "Other", "note": "Amended"}
        for field, replacement in changes.items():
            with self.subTest(field=field):
                batch = example()
                page(batch)["rows"][0][field] = replacement
                result = self.invoke(batch, "review")
                self.assertIn("source1.page1.row1." + field + ".mismatch", result["issues"])

    def test_missing_or_invalid_date_and_empty_values(self):
        for field, value in (("collection", None), ("registration", "2025-02-29"),
                             ("value", 0), ("value", " "), ("unit", None), ("reference", "")):
            with self.subTest(field=field):
                batch = example()
                for i in (0, 1):
                    row = page(batch, i)["rows"][0]
                    row[field] = value
                    if field == "collection":
                        row["absent"] = {field: "Not on original"}
                self.invoke(batch, "review")

    def test_verified_absence_and_qualitative_result(self):
        batch = example()
        for i in (0, 1):
            row = page(batch, i)["rows"][0]
            row.update(unit=None, reference=None, registration=None, value="Not detected",
                       absent={"unit": "Qualitative", "reference": "Not printed",
                               "registration": "Not printed"})
        self.invoke(batch, "verified")

    def test_both_agree_but_patient_quality_or_correction_blocks_verification(self):
        for field, value in (("profile_id", "12345678-1234-4567-8abc-123456789abd"),
                             ("profile_id", None), ("quality", "partial"),
                             ("uncertainties", ["Row 1: comma or smudge"]),
                             ("corrections", [{"raw": "3?8", "proposed": "3.8",
                                               "reason": "Damaged paper"}])):
            with self.subTest(field=field):
                batch = example()
                for i in (0, 1):
                    page(batch, i)[field] = value
                self.invoke(batch, "review")

    def test_changed_conclusion_even_if_counts_equal(self):
        batch = example()
        page(batch)["notes"][0] = "Superseded report"
        self.invoke(batch, "review")

    def test_bad_inputs_and_no_file_arguments(self):
        for raw in (b'{"k":1,"k":2}', b"NaN", b"\xff", b"{}", b"[" * 1500,
                    b" " * (8 * 1024 * 1024 + 1)):
            with self.subTest(size=len(raw)):
                self.invoke(raw, "invalid")
        self.invoke(example(), "invalid", "untrusted.json")
        batch = example()
        batch["readings"][0]["blind"] = "false"
        self.invoke(batch, "invalid")
        batch = example()
        page(batch)["rows"][0]["Example marker"] = True
        self.invoke(batch, "invalid")


if __name__ == "__main__":
    unittest.main()
