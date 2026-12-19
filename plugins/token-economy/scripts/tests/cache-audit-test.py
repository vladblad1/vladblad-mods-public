"""Black-box tests with synthetic input. No accounts or model calls."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CLI = Path(__file__).resolve().parents[1] / "cache-audit.py"


def event(minute, **fields):
    return dict(fields, timestamp=f"2025-06-01T10:{minute:02}:00Z")


def codex(minute, read, ref, total=100):
    return event(minute, type="token_usage_record",
                 payload=dict(thread_id="a", response_id=ref, model="X",
                              usage=dict(input_tokens=total, cached_input_tokens=read,
                                         output_tokens=8)))


def legacy(minute, total, read=0):
    return event(minute, type="event_msg",
                 payload=dict(type="token_count",
                              info=dict(last_token_usage=dict(input_tokens=100,
                                                             cached_input_tokens=read,
                                                             output_tokens=8),
                                        total_token_usage=dict(input_tokens=total,
                                                              output_tokens=total // 100 * 8,
                                                              cached_input_tokens=read))))


def claude(minute, read, ref):
    return event(minute, type="assistant", sessionId="a", requestId=ref,
                 message=dict(model="Y", content="NEVER_PRINT_THIS",
                              usage=dict(input_tokens=10, cache_creation_input_tokens=30,
                                         cache_read_input_tokens=read, output_tokens=12)))


class Audit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.n = 0

    def log(self, *rows):
        self.n += 1
        path = self.base / f"sample {self.n}.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return path

    def invoke(self, *args, success=True):
        p = subprocess.run([sys.executable, str(CLI), *map(str, args)],
                           text=True, capture_output=True)
        self.assertNotIn("NEVER_PRINT_THIS", p.stdout + p.stderr)
        self.assertNotIn(str(self.base), p.stdout + p.stderr)
        self.assertEqual(p.returncode == 0, success, p.stderr)
        return json.loads(p.stdout)

    def test_anthropic_writes_and_repeated_blocks(self):
        a = claude(1, 60, "1")
        f = self.log(a, a, claude(2, 160, "2"))
        x = self.invoke("usage", f, f)
        self.assertEqual((x["requests"], x["input"], x["read"], x["write"],
                          x["uncached"], x["output"]), (2, 300, 220, 60, 80, 24))

    def test_concurrent_claude_agents_are_not_retries(self):
        f = self.log(dict(claude(1, 0, "a"), agentId="one"),
                     dict(claude(2, 0, "b"), agentId="two"))
        x = self.invoke("usage", f)
        self.assertEqual((x["streams"], x["nearby"]), (2, 0))

    def test_no_cross_model_savings_claim(self):
        f = self.log(claude(1, 0, "a"))
        g = self.log(codex(2, 0, "b"))
        x = self.invoke("compare", "--before", f, "--after", g)
        self.assertNotIn("uncached_per_request_reduction", x)

    def test_migration_keeps_old_calls_but_not_new_snapshots(self):
        f = self.log(legacy(0, 100), legacy(1, 200), codex(2, 50, "x"),
                     legacy(2, 300, 50))
        x = self.invoke("usage", f)
        self.assertEqual((x["requests"], x["input"], x["read"]), (3, 300, 50))

    def test_early_snapshot_matched_by_cumulative_counters(self):
        new = codex(2, 40, "new")
        mirror = legacy(1, 200, 40)
        new["payload"]["thread_token_usage"] = mirror["payload"]["info"]["total_token_usage"]
        f = self.log(legacy(0, 100), mirror, new)
        x = self.invoke("usage", f)
        self.assertEqual((x["requests"], x["input"], x["read"]), (2, 200, 40))

    def test_partial_claude_export_warns(self):
        bad = claude(1, 0, "b")
        del bad["message"]["usage"]
        f = self.log(claude(0, 10, "a"), bad)
        self.assertTrue(self.invoke("usage", f)["warnings"])

    def test_overlap_refuses_difference_even_in_separate_files(self):
        f = self.log(codex(1, 20, "a"))
        g = self.log(codex(1, 20, "a"), codex(2, 80, "b"))
        x = self.invoke("compare", "--before", f, "--after", g, success=False)
        self.assertIn("overlapping_requests", x["warnings"])
        self.assertNotIn("uncached_per_request_reduction", x)

    def test_compare_applies_time_filter_to_both_arms(self):
        f = self.log(codex(1, 20, "a"), codex(2, 50, "b"))
        g = self.log(codex(1, 20, "a"), codex(2, 80, "c"))
        x = self.invoke("compare", "--before", f, "--after", g,
                        "--start", "2025-06-01T10:02:00Z")
        self.assertEqual(x["uncached_per_request_reduction"], 30)

    def test_repeated_block_crossing_range_boundary_counts_once(self):
        f = self.log(claude(1, 20, "a"), claude(2, 20, "a"), claude(3, 20, "b"))
        x = self.invoke("usage", f, "--start", "2025-06-01T10:02:00Z")
        self.assertEqual(x["requests"], 1)

    def test_conflicting_copies_fail_closed(self):
        f = self.log(codex(0, 0, "a"), codex(1, 50, "a"))
        x = self.invoke("usage", f, success=False)
        self.assertEqual(x["warnings"]["conflicting_request_ids_excluded"], 1)

    def test_records_override_duplicate_snapshots(self):
        f = self.log(legacy(0, 100), codex(0, 0, "a"), legacy(0, 100),
                     codex(1, 80, "b"), legacy(1, 200, 80))
        x = self.invoke("usage", f)
        self.assertEqual((x["requests"], x["read_pct"]), (2, 40.0))

    def test_legacy_no_repeated_snapshots_or_inherited_initial_totals(self):
        f = self.log(legacy(0, 400), legacy(0, 400), legacy(2, 500, 60))
        x = self.invoke("usage", f)
        self.assertEqual((x["requests"], x["read"]), (1, 60))
        self.assertTrue(x["warnings"])

    def test_time_range_and_drops(self):
        f = self.log(codex(0, 0, "a"), codex(1, 0, "b"), codex(2, 0, "c"),
                     event(3, type="compacted"), codex(4, 0, "d"),
                     codex(10, 0, "e"), codex(11, 0, "f"))
        x = self.invoke("usage", f, "--start", "2025-06-01T13:01:00+03:00",
                        "--end", "2025-06-01T10:11:00Z")
        self.assertEqual((x["requests"], x["nearby"], x["zero_read"],
                          x["after_compaction"], x["other_zero_read"]), (4, 2, 2, 1, 1))

    def test_bad_or_missing_data_is_not_zero_cost(self):
        f = self.log(codex(0, 110, "a"), {}, event(1, type="token_usage_record", payload=[]))
        with f.open("a") as out:
            out.write("NEVER_PRINT_THIS")
        x = self.invoke("usage", f, success=False)
        self.assertIsNone(x["read_pct"])
        self.assertTrue(x["warnings"])
        self.invoke("usage", self.base / "NEVER_PRINT_THIS", success=False)

    def test_common_prefix_is_exact_and_private(self):
        a, b = [self.base / str(n) for n in [1, 2]]
        a.write_bytes("Я\r\n1NEVER_PRINT_THIS".encode())
        b.write_bytes("Я\r\n2NEVER_PRINT_THIS".encode())
        x = self.invoke("prefix", a, b)
        self.assertEqual((x["common_chars"], x["common_bytes"]), (3, 4))

    def test_compare_keeps_uncached_and_output_separate(self):
        f = self.log(codex(1, 10, "a"))
        g = self.log(codex(1, 60, "b"), codex(2, 80, "c"))
        x = self.invoke("compare", "--before", f, "--after", g)
        self.assertEqual(x["uncached_per_request_reduction"], 60)
        self.assertEqual(x["output_per_request_reduction"], 0)
        self.assertTrue(x["warnings"])


if __name__ == "__main__":
    unittest.main()
