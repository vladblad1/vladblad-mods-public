#!/usr/bin/env python3
"""Испытания мода «Claude ↔ Codex Mirror» во временной домашней папке; настоящие настройки не трогает."""
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

for _stream in (sys.stdout, sys.stderr):  # Windows: русский текст не должен ронять программу
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

sys.dont_write_bytecode = True  # не оставлять __pycache__ в исходниках мода
REPO = Path(__file__).resolve().parents[1]
PLUGIN = REPO / "plugins/codex-mirror"
SCRIPTS = PLUGIN / "scripts"
sys.path.insert(0, str(SCRIPTS))
ON_WINDOWS = os.name == "nt"
ONLY_WINDOWS = "только на Windows: проверяется в GitHub Actions на windows-latest"
ENV_KEYS = ("HOME", "USERPROFILE", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "CODEX_MIRROR_STATE",
            "CODEX_MIRROR_CONFIG", "CODEX_MIRROR_FORCE_COPY", "LOCALAPPDATA", "APPDATA")


def platform_module():
    from codex_mirror import platform as plat
    return plat


class TempHome(unittest.TestCase):
    """Каждый случай — в своей временной домашней папке, переменные окружения подменены."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve()
        saved = {key: os.environ.get(key) for key in ENV_KEYS}
        self.addCleanup(self._restore, saved)
        for key in ENV_KEYS:
            os.environ.pop(key, None)
        os.environ["HOME"] = str(self.home)
        os.environ["USERPROFILE"] = str(self.home)
        self.plat = platform_module()

    def _restore(self, saved):
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        for path in self.home.rglob("*"):  # вернуть права, чтобы папка удалилась
            try:
                os.chmod(path, stat.S_IRWXU, follow_symlinks=False)
            except (OSError, NotImplementedError):
                pass
        self._tmp.cleanup()

    def child_env(self, **extra):
        env = dict(os.environ, PYTHONPATH=str(SCRIPTS), PYTHONDONTWRITEBYTECODE="1", **extra)
        return env


class Paths(TempHome):
    def test_defaults_follow_home(self):
        plat = self.plat
        self.assertEqual(plat.claude_home(), self.home / ".claude")
        self.assertEqual(plat.claude_json(), self.home / ".claude.json")
        self.assertEqual(plat.codex_home(), self.home / ".codex")
        self.assertEqual(plat.agents_home(), self.home / ".agents")
        if not ON_WINDOWS:
            self.assertEqual(plat.state_dir(), self.home / ".local/state/codex-mirror")
            self.assertEqual(plat.config_dir(), self.home / ".config/codex-mirror")

    def test_environment_overrides(self):
        os.environ.update(CLAUDE_CONFIG_DIR=str(self.home / "c"), CODEX_HOME=str(self.home / "x"),
                          CODEX_MIRROR_STATE=str(self.home / "s"), CODEX_MIRROR_CONFIG=str(self.home / "k"))
        plat = self.plat
        self.assertEqual(plat.claude_home(), self.home / "c")
        self.assertEqual(plat.claude_json(), self.home / "c/.claude.json")
        self.assertEqual(plat.codex_home(), self.home / "x")
        self.assertEqual(plat.state_dir(), self.home / "s")
        self.assertEqual(plat.config_dir(), self.home / "k")

    @unittest.skipUnless(ON_WINDOWS, ONLY_WINDOWS)
    def test_windows_state_and_config_in_appdata(self):
        os.environ.update(LOCALAPPDATA=str(self.home / "Local"), APPDATA=str(self.home / "Roaming"))
        self.assertEqual(self.plat.state_dir(), self.home / "Local/codex-mirror")
        self.assertEqual(self.plat.config_dir(), self.home / "Roaming/codex-mirror")

    def test_no_codex_folder_nothing_created(self):
        plat = self.plat
        for getter in (plat.claude_home, plat.claude_json, plat.codex_home, plat.agents_home,
                       plat.state_dir, plat.config_dir):
            getter()
        self.assertFalse((self.home / ".codex").exists())
        self.assertEqual(list(self.home.iterdir()), [])


class Lock(TempHome):
    def test_second_process_waits_then_exits_zero_with_log_line(self):
        state = self.home / "state"
        env = self.child_env(CODEX_MIRROR_STATE=str(state))
        holder = textwrap.dedent("""
            import sys, time
            from pathlib import Path
            from codex_mirror import platform as plat
            with plat.lock(plat.state_dir() / "mirror.lock") as ok:
                print("held" if ok else "busy", flush=True)
                time.sleep(4)
        """)
        second = textwrap.dedent("""
            import sys, time
            from codex_mirror import platform as plat
            start = time.monotonic()
            with plat.lock(plat.state_dir() / "mirror.lock", wait=1.0) as ok:
                waited = time.monotonic() - start
                if not ok:
                    print(f"waited {waited:.1f}")
                    sys.exit(0)
            sys.exit(3)
        """)
        first = subprocess.Popen([sys.executable, "-c", holder], env=env, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(first.stdout.readline().strip(), "held")
            result = subprocess.run([sys.executable, "-c", second], env=env, capture_output=True,
                                    text=True, timeout=20)
        finally:
            first.wait(timeout=20)
            first.stdout.close()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertGreaterEqual(float(result.stdout.split()[1]), 0.9)
        lines = (state / "mirror.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("замок", lines[0])

    def test_free_lock_is_taken_and_released(self):
        path = self.home / "s/mirror.lock"
        with self.plat.lock(path, wait=0.5) as ok:
            self.assertTrue(ok)
        with self.plat.lock(path, wait=0.5) as ok:
            self.assertTrue(ok)


class Writing(TempHome):
    def test_write_atomic_creates_and_replaces(self):
        path = self.home / "a/b/file.json"
        self.assertIsNone(self.plat.write_atomic(path, b"one"))
        self.assertIsNone(self.plat.write_atomic(path, "два".encode("utf-8")))
        self.assertEqual(path.read_text(encoding="utf-8"), "два")
        self.assertEqual([p.name for p in path.parent.iterdir()], ["file.json"])

    def test_write_atomic_retries_replace_on_permission_error(self):
        path = self.home / "file.txt"
        real_replace = os.replace
        calls = []

        def flaky(src, dst):
            calls.append(dst)
            if len(calls) < 3:
                raise PermissionError("файл занят другой программой")
            return real_replace(src, dst)

        with mock.patch.object(self.plat.os, "replace", side_effect=flaky), \
                mock.patch.object(self.plat.time, "sleep") as sleep:
            self.assertIsNone(self.plat.write_atomic(path, b"ok"))
        self.assertEqual(len(calls), 3)
        self.assertEqual(path.read_bytes(), b"ok")
        sleep.assert_called_with(0.2)

    def test_write_atomic_gives_line_after_five_retries(self):
        path = self.home / "file.txt"
        with mock.patch.object(self.plat.os, "replace", side_effect=PermissionError("занят")) as rep, \
                mock.patch.object(self.plat.time, "sleep"):
            line = self.plat.write_atomic(path, b"ok")
        self.assertEqual(rep.call_count, 6)
        self.assertTrue(line.startswith(f"не смог записать файл {path}"), line)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_read_only_target_gives_line_not_exception(self):
        folder = self.home / "ro"
        folder.mkdir()
        path = folder / "file.txt"
        path.write_bytes(b"old")
        os.chmod(path, stat.S_IREAD)
        if not ON_WINDOWS:
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                self.skipTest("под root права на запись не ограничить")
            os.chmod(folder, stat.S_IREAD | stat.S_IEXEC)
        with mock.patch.object(self.plat.time, "sleep"):
            line = self.plat.write_atomic(path, b"new")
        self.assertIsInstance(line, str)
        self.assertTrue(line.startswith(f"не смог записать файл {path}: "), line)
        self.assertEqual(path.read_bytes(), b"old")

    def test_safe_name_has_no_colon_or_backslash(self):
        for raw in ("C:\\Users\\Иван\\.codex\\AGENTS.md", "/home/u/.claude/skills/a b/SKILL.md"):
            name = self.plat.safe_name(Path(raw))
            self.assertNotIn(":", name)
            self.assertNotIn("\\", name)
            self.assertNotIn("/", name)
            self.assertRegex(name, r"^[A-Za-z0-9._-]+$")
        self.assertLessEqual(len(self.plat.safe_name(self.home / ("x" * 300))), 120)

    def test_backup_keeps_ten_copies(self):
        source = self.home / "AGENTS.md"
        backups = self.home / "backups"
        other = self.home / "AGENTS.md.bak"
        other.write_text("other")
        self.plat.backup(other, backups)
        self.assertIsNone(self.plat.backup(self.home / "missing.md", backups))
        for number in range(13):
            source.write_text(f"v{number}")
            copy = self.plat.backup(source, backups)
            self.assertEqual(copy.read_text(), f"v{number}")
            self.assertEqual(copy.parent, backups)
        prefix = self.plat.safe_name(source) + "."
        mine = sorted(p for p in backups.iterdir() if p.name.startswith(prefix)
                      and not p.name.startswith(self.plat.safe_name(other)))
        self.assertEqual(len(mine), 10)
        self.assertEqual(sorted(p.read_text() for p in mine), sorted(f"v{n}" for n in range(3, 13)))
        self.assertEqual(len(list(backups.iterdir())), 11)


class Links(TempHome):
    def make_target(self):
        target = self.home / ".claude/skills"
        (target / "one").mkdir(parents=True)
        (target / "one/SKILL.md").write_text("навык", encoding="utf-8")
        return target

    @unittest.skipIf(ON_WINDOWS, "только на Маке и Linux: на Windows вместо ссылки делается связка")
    def test_link_dir_makes_relative_symlink(self):
        target = self.make_target()
        link = self.home / ".agents/skills"
        self.assertEqual(self.plat.link_dir(link, target), "symlink")
        self.assertTrue(link.is_symlink())
        self.assertFalse(os.path.isabs(os.readlink(link)))
        self.assertTrue(self.plat.is_link(link))
        self.assertEqual(self.plat.link_points_to(link), target)

    @unittest.skipUnless(ON_WINDOWS, ONLY_WINDOWS)
    def test_link_dir_makes_junction_on_windows(self):
        target = self.make_target()
        link = self.home / ".agents/skills"
        self.assertEqual(self.plat.link_dir(link, target), "junction")
        self.assertTrue(self.plat.is_link(link))
        self.assertEqual(self.plat.link_points_to(link), target)
        self.assertEqual((link / "one/SKILL.md").read_text(encoding="utf-8"), "навык")

    def test_force_copy_makes_marked_copy(self):
        os.environ["CODEX_MIRROR_FORCE_COPY"] = "1"
        target = self.make_target()
        link = self.home / ".agents/skills"
        self.assertEqual(self.plat.link_dir(link, target), "copy")
        self.assertFalse(self.plat.is_link(link))
        self.assertIsNone(self.plat.link_points_to(link))
        self.assertEqual((link / "one/SKILL.md").read_text(encoding="utf-8"), "навык")
        self.assertTrue((link / ".codex-mirror-copy").is_file())

    def test_remove_link_keeps_target_contents(self):
        target = self.make_target()
        link = self.home / ".agents/skills"
        self.plat.link_dir(link, target)
        self.plat.remove_link(link)
        self.assertFalse(os.path.lexists(link))
        self.assertEqual((target / "one/SKILL.md").read_text(encoding="utf-8"), "навык")

    def test_remove_link_refuses_real_folder(self):
        target = self.make_target()
        with self.assertRaises(ValueError):
            self.plat.remove_link(target)
        self.assertTrue((target / "one/SKILL.md").is_file())

    def test_rel_or_abs(self):
        link = self.home / ".agents/skills"
        target = self.home / ".claude/skills"
        self.assertEqual(self.plat.rel_or_abs(link, target), Path("../.claude/skills"))
        with mock.patch.object(self.plat.os.path, "relpath", side_effect=ValueError("разные диски")):
            self.assertEqual(self.plat.rel_or_abs(link, target), target)


class Package(unittest.TestCase):
    def setUp(self):
        self.assertTrue((PLUGIN / "scripts/codex_mirror/platform.py").is_file(), "нет исходников мода")

    def read(self, path):
        return json.loads((REPO / path).read_text(encoding="utf-8"))

    def test_manifests(self):
        claude = self.read("plugins/codex-mirror/.claude-plugin/plugin.json")
        codex = self.read("plugins/codex-mirror/.codex-plugin/plugin.json")
        for card in (claude, codex):
            self.assertEqual(card["name"], "codex-mirror")
            self.assertEqual(card["version"], "0.1.0")
            self.assertEqual(card["license"], "MIT")
        self.assertNotIn("hooks", claude)
        self.assertEqual(codex["hooks"], "./codex/hooks.json")
        self.assertEqual(codex["interface"]["displayName"], "Claude ↔ Codex Mirror")
        for hooks in ("hooks/hooks.json", "codex/hooks.json"):
            self.assertIn("hooks", self.read(f"plugins/codex-mirror/{hooks}"))

    def test_catalog_entries_are_third_by_neighbour_pattern(self):
        claude = self.read(".claude-plugin/marketplace.json")["plugins"]
        codex = self.read(".agents/plugins/marketplace.json")["plugins"]
        for plugins in (claude, codex):
            names = [row["name"] for row in plugins]
            self.assertEqual(names[0], "token-economy")
            self.assertEqual(names[-1], "codex-mirror")
            self.assertEqual(names.count("codex-mirror"), 1)
        mine = claude[-1]
        self.assertEqual(set(mine), set(claude[0]))
        self.assertEqual(mine["source"], "./plugins/codex-mirror")
        mine = codex[-1]
        self.assertEqual(set(mine), set(codex[0]))
        self.assertEqual(mine["source"], {"source": "local", "path": "./plugins/codex-mirror"})
        self.assertEqual(mine["policy"], codex[0]["policy"])

    def test_json_style(self):
        for path in [".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json",
                     *(str(p.relative_to(REPO)) for p in PLUGIN.rglob("*.json"))]:
            text = (REPO / path).read_text(encoding="utf-8")
            self.assertEqual(text, json.dumps(json.loads(text), indent=2, ensure_ascii=False) + "\n", path)

    def test_no_personal_traces(self):
        """R63: в моде нет путей и слов личной системы; разрешены автор и адрес каталога в карточках."""
        pattern = re.compile(r"vladblad|/Users/|life-os|lifeos|life_os|ceo-os|ceoos|нео\b|reminders|homebrew|memory_guard",
                             re.IGNORECASE)
        allowed = re.compile(r'^\s*("name": "vladblad1"|"repository": "https://github\.com/vladblad1/vladblad-mods-public"),?$')
        found = []
        for path in sorted(p for p in PLUGIN.rglob("*") if p.is_file()):
            for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if pattern.search(line) and not (path.name == "plugin.json" and allowed.match(line)):
                    found.append(f"{path.relative_to(REPO)}:{number}: {line.strip()}")
        self.assertEqual(found, [])

    def test_no_system_services(self):
        found = [str(p.relative_to(REPO)) for p in PLUGIN.rglob("*") if p.is_file()
                 and re.search(r"launchctl|schtasks|LaunchAgents", p.read_text(encoding="utf-8", errors="replace"))]
        self.assertEqual(found, [])

    def test_system_branching_only_in_platform(self):
        allowed = {"platform.py", "codex-hook-adapter.py"}
        found = [str(p.relative_to(REPO)) for p in PLUGIN.rglob("*.py") if p.name not in allowed
                 and re.search(r"os\.name|sys\.platform|expanduser", p.read_text(encoding="utf-8"))]
        self.assertEqual(found, [])


class InstallCheck(unittest.TestCase):
    def run_check(self, folder):
        return subprocess.run([sys.executable, str(REPO / "tools/check-codex-mirror.py"), str(folder)],
                              capture_output=True, text=True, encoding="utf-8",
                              env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))

    def test_pass_on_copy_and_fail_on_extra_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "codex-mirror"
            shutil.copytree(PLUGIN, copy, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            (copy / "scripts/codex_mirror/__pycache__").mkdir()
            (copy / "scripts/codex_mirror/__pycache__/platform.cpython-311.pyc").write_bytes(b"x")
            result = self.run_check(copy)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertRegex(result.stdout, r"^PASS Claude ↔ Codex Mirror 0\.1\.0: \d+ files match")
            (copy / "extra.txt").write_text("лишний")
            result = self.run_check(copy)
            self.assertEqual(result.returncode, 1)
            self.assertIn("FAIL", result.stderr)
            self.assertIn("unexpected extra.txt", result.stderr)

    def test_refuses_checkout_itself(self):
        result = self.run_check(PLUGIN)
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL", result.stderr)


def main():
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    passed = result.testsRun - len(result.failures) - len(result.errors) - len(result.skipped)
    print(f"прошло {passed} из {result.testsRun - len(result.skipped)}"
          f" (пропущено {len(result.skipped)} — случаи другой системы)")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
