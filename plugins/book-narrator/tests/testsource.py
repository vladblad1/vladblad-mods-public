"""Fictional inputs and isolated cache. No voice model or network required."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/spoken-book-source.py"


class SourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.cache = self.home / "Library/Caches/book-narrator"
        self.txt = self.home / "example.txt"
        self.epub = self.home / "example.epub"

    def invoke(self, source, name="sample", *, fail=False):
        proc = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), str(source),
                               "--name", name, "--title", "Пример"],
                              env=dict(os.environ, HOME=str(self.home)),
                              capture_output=True, text=True, timeout=10)
        if fail:
            self.assertNotEqual(proc.returncode, 0)
            self.assertNotIn("Traceback", proc.stderr)
            return
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout)
        root = Path(out["root"])
        self.assertEqual(root, self.cache / name)
        payload = (root / "render-plan.json").read_bytes()
        self.assertEqual(hashlib.sha256(payload).hexdigest(), out["plan_hash"])
        self.assertEqual(json.loads((root / "production/render-state.json").read_bytes()),
                         {"chapter_indices": []})
        plan = json.loads(payload)
        self.assertIs(plan["samples"], False)
        self.assertEqual(plan["title"], "Пример")
        self.assertEqual(len(plan["chapters"]), out["portions"])
        return out, plan["chapters"]

    def test_txt_order_limits_and_continuations(self):
        text = ("Введение.\nГлава 1. Начало\n" + "Точка! Слово. " * 700 +
                "\nГлава 2\n" + "Hello, мир.\n" * 75)
        self.txt.write_text(text, encoding="utf-8-sig")
        out, chapters = self.invoke(self.txt)
        self.assertEqual(out["sections"], 3)
        starts = [c["title"] for c in chapters if not c["continuation"]]
        self.assertEqual(starts, ["Пример", "Глава 1. Начало", "Глава 2"])
        self.assertGreater(out["portions"], 4)
        spoken = []
        for chapter in chapters:
            self.assertEqual(chapter["voice"], "voxcpm2:saved")
            spans = [s["text"] for s in chapter["spans"]]
            self.assertTrue(0 < len(spans) <= 40)
            self.assertTrue(all(0 < len(s) <= 220 for s in spans))
            self.assertLessEqual(sum(map(len, spans)), 4200)
            spoken.extend(spans)
        self.assertEqual(" ".join(spoken).split(), text.split())

    def make_epub(self, href="next.xhtml", prefix=""):
        with zipfile.ZipFile(self.epub, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("META-INF/container.xml", '<container><rootfile full-path="O/p.opf"/></container>')
            z.writestr("O/p.opf", f"""<package xmlns="urn:opf"><manifest>
                <item id="a" href="{href}" media-type="application/xhtml+xml"/>
                <item id="b" href="first.xhtml" media-type="application/xhtml+xml"/>
                </manifest><spine><itemref idref="b"/><itemref idref="a"/></spine></package>""")
            z.writestr("O/next.xhtml", '<html><body><p>Дальше.</p><img src="x"/></body></html>')
            z.writestr("O/first.xhtml", prefix + '<html xmlns="urn:html"><body><h1>Глава 1</h1>'
                       '<p>На <em>столе</em> цветок.<script>ignore</script> Вот.</p></body></html>')

    def test_epub_spine_and_warnings(self):
        self.make_epub(prefix="<!DOCTYPE html>")
        out, chapters = self.invoke(self.epub)
        self.assertEqual([s["text"] for c in chapters for s in c["spans"]],
                         ["Глава 1", "На столе цветок. Вот.", "Дальше."])
        self.assertTrue(any("Media" in w for w in out["warnings"]))
        self.assertTrue(any("Script" in w for w in out["warnings"]))

    def test_invalid_inputs_leave_no_project(self):
        for text in ("", "x" * 221, "(control) Text"):
            self.txt.write_text(text)
            self.invoke(self.txt, fail=True)
        for href in ("../../outside", "https://example.invalid/file", "first.xhtml"):
            self.make_epub(href=href)
            self.invoke(self.epub, fail=True)
        self.make_epub(prefix='<!DOCTYPE html [<!ENTITY test "text">]>')
        self.invoke(self.epub, fail=True)
        self.assertFalse(self.cache.exists())

    def test_no_overwrite_or_path_escape(self):
        self.txt.write_text("Первый.")
        self.invoke(self.txt)
        plan = self.cache / "sample/render-plan.json"
        original = plan.read_bytes()
        self.txt.write_text("Второй.")
        self.invoke(self.txt, fail=True)
        self.invoke(self.txt, "../other", fail=True)
        self.assertFalse((self.cache.parent / "other").exists())
        self.assertEqual(original, plan.read_bytes())

    def test_cache_symlink_cannot_redirect_writes(self):
        self.cache.parent.mkdir(parents=True)
        self.cache.symlink_to(self.home)
        self.txt.write_text("Пример.")
        self.invoke(self.txt, fail=True)
        self.assertFalse((self.home / "sample").exists())


if __name__ == "__main__":
    unittest.main()
