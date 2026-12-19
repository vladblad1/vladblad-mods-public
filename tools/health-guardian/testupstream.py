"""Only supplied public metadata. No network or credentials required."""
import importlib.util
import unittest
from pathlib import Path

path = Path(__file__).resolve().parents[2] / "plugins/health-guardian/scripts/upstream.py"
spec = importlib.util.spec_from_file_location("upstream", path)
u = importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)


def tree():
    return {"truncated": False, "tree": [
        {"path": d, "type": "tree", "sha": str(i) * 40}
        for i, d in enumerate(u.SOURCES.values())]}


class PublicMetadataTest(unittest.TestCase):
    def test_same_revision(self):
        calls = []
        def fetch(path):
            calls.append(path)
            return {"sha": u.PIN} if path == "/commits/main" else tree()
        self.assertEqual({m["status"] for m in u.compare(fetch)["methods"].values()}, {"unchanged"})
        self.assertEqual(calls, ["/commits/main", "/git/trees/" + u.PIN + "?recursive=1"])

    def test_changed_directory_only(self):
        def fetch(path):
            if path == "/commits/main":
                return {"sha": "b" * 40}
            t = tree()
            if u.PIN not in path:
                t["tree"][0]["sha"] = "c" * 40
            return t
        found = u.compare(fetch)["methods"]
        self.assertEqual(found["pubmed-search"]["status"], "review")
        self.assertEqual(found["literature-review"]["status"], "unchanged")

    def test_bad_snapshots_are_never_current(self):
        items = tree()["tree"]
        for obj in ({"truncated": True, "tree": items},
                    {"truncated": False, "tree": items[1:]},
                    {"truncated": False, "tree": items + items},
                    {"truncated": False, "tree": [dict(items[0], sha="bad"), items[1]]}):
            with self.assertRaises(ValueError):
                u.trees(u.PIN, lambda _: obj)

    def test_only_commit_references(self):
        with self.assertRaises(ValueError):
            u.compare(lambda _: {"sha": "../somewhere"})
        self.assertIsNone(u.FixedOrigin().redirect_request(None, None, 302, "", {}, "https://example.org/"))


if __name__ == "__main__":
    unittest.main()
