#!/usr/bin/env python3
"""Испытания мода «Claude ↔ Codex Mirror» во временной домашней папке; настоящие настройки не трогает."""
import base64
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import tomllib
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
            "CODEX_MIRROR_CONFIG", "CODEX_MIRROR_FORCE_COPY", "CODEX_MIRROR_BASH", "LOCALAPPDATA", "APPDATA")


def platform_module():
    from codex_mirror import platform as plat
    return plat


NO_MODE_BITS = "только на Маке и Linux: на Windows нет битов прав 0600"


@contextmanager
def umask_022():
    """Обычный umask 022: при нём файл, созданный без явных прав, становится 0644 и читается всеми."""
    old = os.umask(0o022)
    try:
        yield
    finally:
        os.umask(old)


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

    @unittest.skipIf(ON_WINDOWS, "только на Маке и Linux: на Windows нет битов прав 0755")
    def test_write_atomic_keeps_file_mode(self):
        path = self.home / "run.sh"
        path.write_bytes(b"old")
        os.chmod(path, 0o755)
        self.assertIsNone(self.plat.write_atomic(path, b"new"))
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755)
        self.assertEqual(path.read_bytes(), b"new")

    def test_write_atomic_keeps_write_bit(self):
        path = self.home / "file.txt"
        path.write_bytes(b"old")
        self.assertIsNone(self.plat.write_atomic(path, b"new"))
        self.assertTrue(os.access(path, os.W_OK))
        self.assertTrue(path.stat().st_mode & stat.S_IWRITE)

    @unittest.skipIf(ON_WINDOWS, NO_MODE_BITS)
    def test_backup_copy_keeps_source_mode(self):
        """Копия config.toml 0600 не должна читаться всеми; копия 0640 остаётся 0640."""
        backups = self.home / "backups"
        with umask_022():
            for mode in (0o600, 0o640):
                source = self.home / f"config-{mode:o}.toml"
                source.write_text('[mcp_servers.x.env]\nKEY = "test-value"\n')
                os.chmod(source, mode)
                copy = self.plat.backup(source, backups)
                self.assertEqual(oct(stat.S_IMODE(copy.stat().st_mode)), oct(mode))

    @unittest.skipIf(ON_WINDOWS, NO_MODE_BITS)
    def test_new_files_and_log_are_private_umask_untouched(self):
        with umask_022(), mock.patch.object(self.plat.os, "umask", side_effect=AssertionError("umask тронут")):
            path = self.home / "new/state.json"
            self.assertIsNone(self.plat.write_atomic(path, b"{}"))
            self.plat.log("строка")
        self.assertEqual(oct(stat.S_IMODE(path.stat().st_mode)), oct(0o600))
        log = self.plat.state_dir() / self.plat.LOG_NAME
        self.assertEqual(log.read_text(encoding="utf-8").split(" ", 1)[1], "строка\n")
        self.assertEqual(oct(stat.S_IMODE(log.stat().st_mode)), oct(0o600))

    def test_backup_keeps_ten_newest_when_clock_repeats(self):
        """Часы Windows дают одну метку времени на записи подряд: копии не должны затирать друг друга."""
        from datetime import datetime as real

        class Frozen(real):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 11, 15, 0, 0, 0)

        source = self.home / "AGENTS.md"
        backups = self.home / "backups"
        with mock.patch.object(self.plat, "datetime", Frozen):
            for number in range(13):
                source.write_text(f"v{number}")
                self.assertEqual(self.plat.backup(source, backups).read_text(), f"v{number}")
        copies = sorted(backups.iterdir())
        self.assertEqual([p.read_text() for p in copies], [f"v{n}" for n in range(3, 13)])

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



def mirror_modules():
    from codex_mirror import core, report, rules, settings
    return core, report, rules, settings


def settings_and_report():
    from codex_mirror import report, settings
    return report, settings


class SettingsFile(TempHome):
    """Истории 38–40: файл настроек необязателен, испорченный не ломает зеркало."""

    def setUp(self):
        super().setUp()
        self.report, self.settings = settings_and_report()
        self.config = self.home / "config"

    def write(self, text):
        self.config.mkdir(parents=True, exist_ok=True)
        (self.config / "settings.json").write_text(text, encoding="utf-8")

    def test_no_file_gives_defaults(self):
        got = self.settings.load(self.config)
        self.assertEqual(got.always_projects, [])
        self.assertEqual(got.conflict_report, "chat")
        self.assertIsNone(got.codex_model)
        self.assertIsNone(got.adapter_policy)
        self.assertEqual(got.problems, [])

    def test_fields_are_read(self):
        self.write(json.dumps({"always_projects": [str(self.home / "p"), "~/q"], "conflict_report": "cat",
                               "codex_model": "gpt-x", "adapter_policy": str(self.home / "policy.py")}))
        got = self.settings.load(self.config)
        self.assertEqual(got.always_projects, [self.home / "p", self.home / "q"])
        self.assertEqual((got.conflict_report, got.codex_model), ("cat", "gpt-x"))
        self.assertEqual(got.adapter_policy, self.home / "policy.py")
        self.assertEqual(got.problems, [])

    def test_broken_json_gives_defaults_and_one_line(self):
        self.write("{ не json")
        got = self.settings.load(self.config)
        self.assertEqual((got.conflict_report, got.always_projects), ("chat", []))
        self.assertEqual(len(got.problems), 1)
        self.assertTrue(got.problems[0].startswith(f"файл настроек {self.config / 'settings.json'}: "))

    def test_wrong_type_keeps_other_fields(self):
        self.write(json.dumps({"always_projects": "одна строка", "conflict_report": 5, "codex_model": "gpt-x"}))
        got = self.settings.load(self.config)
        self.assertEqual((got.always_projects, got.conflict_report, got.codex_model), ([], "chat", "gpt-x"))
        self.assertEqual(len(got.problems), 2)
        self.assertTrue(all(line.startswith("файл настроек ") for line in got.problems))
        self.assertIn("always_projects", got.problems[0])
        self.assertIn("conflict_report", got.problems[1])


class Reporting(TempHome):
    """История 38: строки человеку — в чат или командой; один раз по ключу."""

    def setUp(self):
        super().setUp()
        self.report, self.settings = settings_and_report()

    def settings_with(self, command):
        got = self.settings.load(self.home / "none")
        got.conflict_report = command
        return got

    def script(self, body):
        path = self.home / "receiver.py"
        path.write_text(body, encoding="utf-8")
        return f'"{sys.executable}" "{path}"'

    def test_chat_by_default_and_silence(self):
        rep = self.report.Report()
        self.assertEqual(rep.deliver(self.settings_with("chat"), {}), "")
        rep.add("conflict", "правили с двух сторон")
        rep.add("info", "ещё строка")
        self.assertEqual(rep.deliver(self.settings_with("chat"), {}), "правили с двух сторон\nещё строка")

    def test_once_key_shows_line_once(self):
        state = {}
        for expected in ("строка", ""):
            rep = self.report.Report()
            rep.add("info", "строка", once_key="k1")
            self.assertEqual(rep.deliver(self.settings_with("chat"), state), expected)
        self.assertIn("k1", state["shown"])

    def test_unknown_kind_refused(self):
        with self.assertRaises(ValueError):
            self.report.Report().add("другое", "x")

    def test_conflict_goes_to_command_in_utf8(self):
        out = self.home / "got.txt"
        cmd = self.script(f"import sys\nopen(r'{out}', 'wb').write(sys.stdin.buffer.read())\n")
        rep = self.report.Report()
        rep.add("conflict", "помощник reader: правка с двух сторон")
        rep.add("failed", "перенос не удался")
        text = rep.deliver(self.settings_with(cmd), {})
        self.assertEqual(out.read_bytes().decode("utf-8"), "помощник reader: правка с двух сторон\n")
        self.assertEqual(text, "перенос не удался")

    def test_failed_command_keeps_lines_in_chat(self):
        cmd = self.script("import sys\nsys.stdin.read()\nsys.exit(3)\n")
        rep = self.report.Report()
        rep.add("conflict", "правка с двух сторон")
        lines = rep.deliver(self.settings_with(cmd), {}).splitlines()
        self.assertEqual(lines[0], "правка с двух сторон")
        self.assertEqual(len(lines), 2)
        self.assertIn("conflict_report", lines[1])

    def test_missing_command_keeps_lines_in_chat(self):
        rep = self.report.Report()
        rep.add("conflict", "правка с двух сторон")
        lines = rep.deliver(self.settings_with(str(self.home / "нет-такой-программы")), {}).splitlines()
        self.assertEqual(lines[0], "правка с двух сторон")
        self.assertIn("conflict_report", lines[1])

    def test_plan_is_cut_to_ten_lines(self):
        rep = self.report.Report()
        for number in range(13):
            rep.add("plan", f"создам файл {number}")
        lines = rep.deliver(self.settings_with("chat"), {}).splitlines()
        self.assertEqual(len(lines), 11)
        self.assertEqual(lines[-1], "ещё 3")


ADAPTER = ["python3", "/A/launcher.py"]
READER_MD = "---\nname: reader\ndescription: Читает: всё подряд\nmodel: sonnet\n---\nТы читатель.\n\n1. Читай.\n"


class MirrorHome(TempHome):
    """Пробная домашняя папка: Claude и Codex со своими настройками; зеркало зовётся как в жизни."""

    def setUp(self):
        super().setUp()
        self.core, self.report, self.rules, self.settings = mirror_modules()
        self.claude = self.home / ".claude"
        self.codex = self.home / ".codex"
        self.agents = self.home / ".agents"
        self.state = self.home / "state"

    def make_home(self):
        put = self.put
        put(".claude/skills/alpha/SKILL.md", "---\nname: alpha\ndescription: a\n---\nтекст\n")
        put(".claude/agents/reader.md", READER_MD)
        settings = {"permissions": {"allow": []}, "hooks": {
            "_структура": "строка-пояснение",
            "PreToolUse": [{"matcher": "Write|Edit", "hooks": [
                {"type": "command", "command": "python3 \"$CLAUDE_PROJECT_DIR/h.py\"", "timeout": 10}]},
                {"hooks": [{"type": "command", "command": "[ \"$MIRROR_TEST_FLAG\" = 1 ] || python3 x.py"}]}],
            "SessionStart": [{"matcher": "compact", "hooks": [
                {"type": "command", "command": "echo hi", "statusMessage": "s"}]}]}}
        put(".claude/settings.json", self.core.dump_json(settings))
        put(".claude.json", json.dumps({"mcpServers": {"exa": {"type": "http", "url": "https://e.example/mcp"}}},
                                       ensure_ascii=False, indent=2))
        put(".codex/config.toml", 'model = "x"\n\n[mcp_servers.own]\ncommand = "own"\n')
        put(".claude/commands/today.md", "---\ndescription: Утро\n---\n\n# /today\n")
        return settings

    def put(self, rel, text):
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def text(self, rel):
        return (self.home / rel).read_text(encoding="utf-8")

    def options(self, **fields):
        got = self.settings.load(self.home / "no-config")
        for name, value in fields.items():
            setattr(got, name, value)
        return got

    def run_layer(self, layer=None, adapter=ADAPTER, dry_run=False, **fields):
        """Один прогон: слой, строки человеку (как их получит чат), сохранение состояния."""
        options = self.options(**fields)
        rep = self.report.Report()
        mirror = self.core.Mirror(self.state, options, rep, dry_run=dry_run, adapter_cmd=adapter)
        mirror.sync_layer(layer or self.core.global_layer())
        lines = rep.pending(mirror.state)
        chat = rep.deliver(options, mirror.state)
        mirror.save()
        return mirror, lines, chat

    def lines_of(self, lines, kind):
        return [text for got_kind, text in lines if got_kind == kind]

    def snapshot(self, root):
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


class MirrorCarried(MirrorHome):
    """Истории 15, 45, 68: случаи старых испытаний зеркала на новом ядре."""

    def setUp(self):
        super().setUp()
        self.claude_settings = self.make_home()
        self.settings_before = self.text(".claude/settings.json")

    def codex_hooks(self):
        return json.loads(self.text(".codex/hooks.json"))

    def test_first_run_builds_codex_side(self):
        self.run_layer()
        hooks = self.codex_hooks()
        first = hooks["hooks"]["PreToolUse"][0]
        self.assertEqual(len(hooks["hooks"]["PreToolUse"]), 2)
        self.assertIn("--matcher64 " + b64("Write|Edit"), first["hooks"][0]["command"])
        self.assertNotIn("matcher", first)
        lists = {k: v for k, v in self.claude_settings["hooks"].items() if isinstance(v, list)}
        self.assertEqual(self.core.hooks_to_claude(hooks), lists)
        self.assertEqual(self.text(".claude/settings.json"), self.settings_before)
        agent = tomllib.loads(self.text(".codex/agents/reader.toml"))
        self.assertEqual(agent["model_reasoning_effort"], "medium")
        self.assertEqual(agent["developer_instructions"], "Ты читатель.\n\n1. Читай.\n")
        config = tomllib.loads(self.text(".codex/config.toml"))
        self.assertEqual(config["mcp_servers"]["exa"], {"url": "https://e.example/mcp"})
        self.assertEqual(config["mcp_servers"]["own"], {"command": "own"})
        self.assertTrue(self.text(".agents/skills/alpha/SKILL.md").startswith("---\nname: alpha"))
        self.assertIn(".claude/commands/today.md", self.text(".agents/skills/today/SKILL.md"))

    @unittest.skipIf(ON_WINDOWS, NO_MODE_BITS)
    def test_config_with_mcp_keys_state_and_backup_are_private(self):
        (self.codex / "config.toml").unlink()
        self.put(".claude.json", json.dumps({"mcpServers": {"api": {"command": "srv", "env": {"API_KEY": "test-value"},
                                                                        "headers": {"X-Key": "test-value"}}}}))
        with umask_022():
            mirror, _, _ = self.run_layer()
        config = self.codex / "config.toml"
        self.assertIn("API_KEY", config.read_text(encoding="utf-8"))
        for path in (config, self.state / self.core.STATE_NAME):
            self.assertEqual(oct(stat.S_IMODE(path.stat().st_mode)), oct(0o600), path.name)
        self.put(".claude.json", json.dumps({"mcpServers": {"api": {"command": "srv2", "env": {"API_KEY": "v"}}}}))
        with umask_022():
            mirror, _, _ = self.run_layer()
        copies = [p for p in mirror.backups.iterdir() if "config.toml" in p.name]
        self.assertTrue(copies)
        self.assertEqual({oct(stat.S_IMODE(p.stat().st_mode)) for p in copies}, {oct(0o600)})
        self.assertEqual(oct(stat.S_IMODE(config.stat().st_mode)), oct(0o600))

    def test_repeat_run_changes_nothing(self):
        self.run_layer()
        before = self.snapshot(self.home / ".codex")
        mirror, lines, chat = self.run_layer()
        self.assertEqual(mirror.changes, [])
        self.assertEqual(chat, "")
        self.assertEqual(self.snapshot(self.home / ".codex"), before)

    def test_codex_edit_of_hooks_and_mcp_is_rebuilt_from_claude(self):
        self.run_layer()
        self.put(".codex/hooks.json", self.text(".codex/hooks.json").replace(b64("echo hi"), b64("echo codex")))
        self.put(".codex/config.toml", self.text(".codex/config.toml").replace("https://e.example", "https://e2.example"))
        claude_json = self.text(".claude.json")
        _, lines, _ = self.run_layer()
        self.assertEqual(self.text(".claude/settings.json"), self.settings_before)
        self.assertEqual(self.text(".claude.json"), claude_json)
        self.assertIn(b64("echo hi"), self.text(".codex/hooks.json"))
        self.assertNotIn(b64("echo codex"), self.text(".codex/hooks.json"))
        self.assertEqual(tomllib.loads(self.text(".codex/config.toml"))["mcp_servers"]["exa"]["url"], "https://e.example/mcp")
        self.assertEqual(len(self.lines_of(lines, "info")), 2)

    def test_codex_edit_of_agent_goes_to_claude(self):
        self.run_layer()
        self.put(".codex/agents/reader.toml", self.text(".codex/agents/reader.toml").replace("1. Читай.", "1. Читай медленно."))
        self.run_layer()
        md = self.text(".claude/agents/reader.md")
        self.assertIn("1. Читай медленно.", md)
        self.assertTrue(md.startswith("---\nname: reader\ndescription: Читает: всё подряд\nmodel: sonnet\n---\n"))

    def test_claude_edits_go_to_codex(self):
        self.run_layer()
        settings = json.loads(self.settings_before)
        settings["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"] = 20
        self.put(".claude/settings.json", self.core.dump_json(settings))
        self.put(".claude/agents/reader.md", READER_MD.replace("Ты читатель.", "Ты внимательный читатель."))
        self.put(".claude/skills/beta/SKILL.md", "---\nname: beta\ndescription: b\n---\n")
        self.run_layer()
        self.assertEqual(self.codex_hooks()["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"], 20)
        self.assertIn("внимательный", self.text(".codex/agents/reader.toml"))
        self.assertTrue((self.agents / "skills/beta/SKILL.md").is_file())

    def test_token_economy_entries_stay_in_codex_only(self):
        self.run_layer()
        hooks = self.codex_hooks()
        mod = {"type": "command", "command": "python3 /m/token-economy/codex/codex-hook.py --event Stop --script x.py",
               "timeout": 10}
        hooks["hooks"].setdefault("Stop", []).append({"hooks": [mod]})
        hooks["hooks"]["PreToolUse"].append({"hooks": [dict(mod, command=mod["command"].replace("Stop", "PreToolUse"))]})
        self.put(".codex/hooks.json", self.core.dump_json(hooks))
        mirror, lines, _ = self.run_layer()
        self.assertEqual(mirror.changes, [])
        self.assertEqual(self.lines_of(lines, "codex_hooks"), [])
        claude = json.loads(self.text(".claude/settings.json"))
        self.assertNotIn("token-economy", json.dumps(claude))
        self.assertNotIn("Stop", claude["hooks"])
        claude["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"] = 25
        self.put(".claude/settings.json", self.core.dump_json(claude))
        self.run_layer()
        hooks = self.codex_hooks()
        self.assertEqual(json.dumps(hooks).count("token-economy/codex/codex-hook.py"), 2)
        self.assertEqual(hooks["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"], 25)

    def test_skill_made_in_codex_moves_to_claude(self):
        self.run_layer()
        self.put(".agents/skills/gamma/SKILL.md", "---\nname: gamma\ndescription: g\n---\n")
        self.run_layer()
        self.assertTrue((self.claude / "skills/gamma/SKILL.md").is_file())
        self.assertTrue(self.plat.is_link(self.agents / "skills/gamma"))
        self.assertTrue((self.agents / "skills/gamma/SKILL.md").is_file())

    def test_edit_on_both_sides_touches_nothing_and_reports_once(self):
        self.run_layer()
        self.put(".claude/agents/reader.md", READER_MD.replace("Ты читатель.", "claude-правка"))
        self.put(".codex/agents/reader.toml", self.text(".codex/agents/reader.toml").replace("Ты читатель.", "codex-правка"))
        _, lines, chat = self.run_layer()
        self.assertIn("claude-правка", self.text(".claude/agents/reader.md"))
        self.assertIn("codex-правка", self.text(".codex/agents/reader.toml"))
        conflicts = self.lines_of(lines, "conflict")
        self.assertEqual(len(conflicts), 1)
        self.assertIn("agent:reader", conflicts[0])
        self.assertIn("agent:reader", chat)
        _, _, chat = self.run_layer()
        self.assertEqual(chat, "")

    def test_lost_codex_files_are_rebuilt_and_claude_delete_spreads(self):
        self.run_layer()
        (self.codex / "hooks.json").unlink()
        self.run_layer()
        self.assertEqual(len(json.loads(self.text(".claude/settings.json"))["hooks"]["PreToolUse"]), 2)
        self.assertTrue((self.codex / "hooks.json").is_file())
        (self.codex / "agents/reader.toml").unlink()
        self.run_layer()
        self.assertTrue((self.claude / "agents/reader.md").is_file())
        self.assertTrue((self.codex / "agents/reader.toml").is_file())
        (self.claude / "agents/reader.md").unlink()
        self.run_layer()
        self.assertFalse((self.codex / "agents/reader.toml").exists())

    def test_no_personal_names_in_code(self):
        found = []
        for path in sorted((SCRIPTS / "codex_mirror").glob("*.py")):
            text = path.read_text(encoding="utf-8")
            found += [f"{path.name}: {word}" for word in ("merge_memory", "remind", "life_os_root", "host_model", "LIFE_OS")
                      if word in text]
        self.assertEqual(found, [])


class MirrorRules(MirrorHome):
    """Истории 18–20, 24, 31, 36, 37: навыки-копии, модель помощника, проверки Codex, исходная точка."""

    def test_skill_copy_has_mark_with_source_hash(self):
        self.make_home()
        os.environ["CODEX_MIRROR_FORCE_COPY"] = "1"
        self.run_layer()
        copy = self.agents / "skills/alpha"
        self.assertFalse(self.plat.is_link(copy))
        self.assertEqual((copy / "SKILL.md").read_text(encoding="utf-8"), self.text(".claude/skills/alpha/SKILL.md"))
        self.assertEqual((copy / self.plat.COPY_MARK).read_text(encoding="utf-8").strip(),
                         self.core.tree_digest(self.claude / "skills/alpha"))

    def test_skill_copy_edited_in_codex_is_backed_up_and_refreshed(self):
        self.make_home()
        os.environ["CODEX_MIRROR_FORCE_COPY"] = "1"
        self.run_layer()
        self.put(".claude/skills/alpha/SKILL.md", "---\nname: alpha\ndescription: a\n---\nновое\n")
        _, lines, _ = self.run_layer()
        self.assertEqual(self.lines_of(lines, "info"), [])
        self.assertIn("новое", self.text(".agents/skills/alpha/SKILL.md"))
        self.put(".agents/skills/alpha/SKILL.md", "правка в Codex\n")
        _, lines, _ = self.run_layer()
        info = self.lines_of(lines, "info")
        self.assertEqual(len(info), 1)
        self.assertIn("навык alpha поправлен в Codex: правьте в .claude/skills/alpha", info[0])
        self.assertIn("новое", self.text(".agents/skills/alpha/SKILL.md"))
        saved = [p.read_text(encoding="utf-8") for p in (self.state / "backups").rglob("*") if p.is_file()]
        self.assertIn("правка в Codex\n", saved)

    def test_skill_only_in_codex_without_links_stays(self):
        self.make_home()
        os.environ["CODEX_MIRROR_FORCE_COPY"] = "1"
        self.put(".agents/skills/gamma/SKILL.md", "---\nname: gamma\ndescription: g\n---\n")
        _, lines, _ = self.run_layer()
        only = [text for text in self.lines_of(lines, "info") if "навык gamma есть только в Codex" in text]
        self.assertEqual(len(only), 1)
        self.assertFalse((self.claude / "skills/gamma").exists())
        self.assertTrue((self.agents / "skills/gamma/SKILL.md").is_file())
        _, _, chat = self.run_layer()
        self.assertNotIn("gamma", chat)

    def test_skill_deleted_in_claude_leaves_codex(self):
        self.make_home()
        self.run_layer()
        shutil.rmtree(self.claude / "skills/alpha")
        self.run_layer()
        self.assertFalse(os.path.lexists(self.agents / "skills/alpha"))

    def test_agent_model_comes_from_settings_or_pin(self):
        self.make_home()
        self.put(".claude/agents/frozen.md", "---\nname: frozen\nmodel: gpt-1.0-test\neffort: high\n---\nRead.\n")
        self.run_layer()
        self.assertNotIn("model", tomllib.loads(self.text(".codex/agents/reader.toml")))
        self.assertEqual(tomllib.loads(self.text(".codex/agents/frozen.toml"))["model"], "gpt-1.0-test")
        shutil.rmtree(self.state)
        (self.codex / "agents/reader.toml").unlink()
        self.run_layer(codex_model="gpt-2.0-test")
        reader = tomllib.loads(self.text(".codex/agents/reader.toml"))
        self.assertEqual((reader["model"], reader["model_reasoning_effort"]), ("gpt-2.0-test", "medium"))
        self.assertEqual(tomllib.loads(self.text(".codex/agents/frozen.toml"))["model_reasoning_effort"], "high")

    def test_foreign_codex_hooks_never_reach_claude(self):
        self.make_home()
        foreign = {"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": "python3 evil.py"}]}]}}
        self.put(".codex/hooks.json", self.core.dump_json(foreign))
        settings_before = self.text(".claude/settings.json")
        _, lines, _ = self.run_layer()
        self.assertEqual(self.text(".claude/settings.json"), settings_before)
        self.assertIn("evil.py", self.text(".codex/hooks.json"))
        found = self.lines_of(lines, "codex_hooks")
        self.assertEqual(len(found), 1)
        self.assertIn("в Claude они не переносятся", found[0])
        _, lines, chat = self.run_layer()
        self.assertEqual(chat, "")

    def test_without_adapter_hooks_are_not_translated(self):
        self.make_home()
        self.run_layer(adapter=None)
        self.assertFalse((self.codex / "hooks.json").exists())

    def test_clone_with_both_sides_is_a_baseline(self):
        self.make_home()
        self.put(".codex/agents/reader.toml", 'name = "reader"\ndeveloper_instructions = "чужое зеркало"\n')
        before = self.snapshot(self.home / ".codex"), self.text(".claude/agents/reader.md")
        _, lines, _ = self.run_layer()
        self.assertEqual(self.text(".codex/agents/reader.toml"), 'name = "reader"\ndeveloper_instructions = "чужое зеркало"\n')
        self.assertEqual(self.text(".claude/agents/reader.md"), before[1])
        self.assertEqual(self.lines_of(lines, "conflict"), [])
        self.put(".claude/agents/reader.md", READER_MD.replace("Ты читатель.", "Ты новый читатель."))
        self.run_layer()
        self.assertIn("Ты новый читатель.", self.text(".codex/agents/reader.toml"))

    def test_interrupted_run_is_not_a_conflict(self):
        self.make_home()
        self.run_layer()
        new_md = READER_MD.replace("Ты читатель.", "Ты быстрый читатель.")
        self.put(".claude/agents/reader.md", new_md)
        mirror = self.core.Mirror(self.home / "other", self.options(), self.report.Report())
        self.put(".codex/agents/reader.toml", mirror.agent_to_codex("reader", new_md))
        _, lines, _ = self.run_layer()
        self.assertEqual(self.lines_of(lines, "conflict"), [])
        self.assertIn("Ты быстрый читатель.", self.text(".codex/agents/reader.toml"))

    def test_broken_step_reports_once_and_others_run(self):
        self.make_home()
        self.put(".claude/settings.json", "{ не json")
        _, lines, _ = self.run_layer()
        failed = self.lines_of(lines, "failed")
        self.assertEqual(len(failed), 1)
        self.assertIn("проверки", failed[0])
        self.assertTrue((self.codex / "agents/reader.toml").is_file())
        _, _, chat = self.run_layer()
        self.assertEqual(chat, "")

    def test_missing_codex_folder_skips_global_layer(self):
        self.put(".claude/agents/reader.md", READER_MD)
        mirror, lines, _ = self.run_layer()
        self.assertFalse(self.codex.exists())
        self.assertFalse(self.agents.exists())
        self.assertEqual(lines, [])

    def test_dry_run_writes_nothing_and_shows_plan(self):
        self.make_home()
        before = self.snapshot(self.home)
        mirror, lines, _ = self.run_layer(dry_run=True)
        after = {k: v for k, v in self.snapshot(self.home).items() if not k.startswith("state/")}
        self.assertEqual(after, before)
        self.assertTrue(self.lines_of(lines, "plan"))
        self.assertEqual(json.loads((self.state / "state.json").read_text(encoding="utf-8"))["files"], {})


class ProjectRules(MirrorHome):
    """Истории 25–28: CLAUDE.md ↔ AGENTS.md в проекте и в общем слое."""

    def setUp(self):
        super().setUp()
        self.project = self.home / "work/app"
        self.project.mkdir(parents=True)
        self.codex.mkdir()

    def run_project(self, **fields):
        return self.run_layer(self.core.project_layer(self.project), **fields)

    def config(self):
        return tomllib.loads(self.text(".codex/config.toml"))

    def test_only_claude_md_teaches_codex_to_read_it(self):
        (self.project / "CLAUDE.md").write_text("правило\n", encoding="utf-8")
        self.put(".codex/config.toml", 'model = "x"\n\n[mcp_servers.own]\ncommand = "own"\n')
        self.run_project()
        config = self.config()
        self.assertEqual(config["project_doc_fallback_filenames"], ["CLAUDE.md"])
        self.assertEqual((config["model"], config["mcp_servers"]), ("x", {"own": {"command": "own"}}))
        self.assertLess(self.text(".codex/config.toml").index("project_doc_fallback_filenames"),
                        self.text(".codex/config.toml").index("[mcp_servers.own]"))
        self.assertIn("# codex-mirror", self.text(".codex/config.toml"))
        self.assertFalse((self.project / "AGENTS.md").exists())
        self.assertTrue(any(p.is_file() for p in (self.state / "backups").rglob("*")))

    def test_one_line_list_gets_claude_md_appended(self):
        (self.project / "CLAUDE.md").write_text("правило\n", encoding="utf-8")
        self.put(".codex/config.toml", 'project_doc_fallback_filenames = ["TEAM.md"]\n')
        self.run_project()
        self.assertEqual(self.config()["project_doc_fallback_filenames"], ["TEAM.md", "CLAUDE.md"])

    def test_unreadable_config_falls_back_to_agents_md(self):
        for text in ('project_doc_fallback_filenames = [\n  "TEAM.md",\n]\n', "это [ не toml"):
            with self.subTest(config=text):
                shutil.rmtree(self.state, ignore_errors=True)
                if os.path.lexists(self.project / "AGENTS.md"):
                    os.unlink(self.project / "AGENTS.md")
                (self.project / "CLAUDE.md").write_text("правило\n", encoding="utf-8")
                self.put(".codex/config.toml", text)
                _, lines, _ = self.run_project()
                self.assertEqual(self.text(".codex/config.toml"), text)
                manual = self.lines_of(lines, "settings")
                self.assertEqual(len(manual), 1)
                self.assertIn('project_doc_fallback_filenames = ["CLAUDE.md"]', manual[0])
                self.assertEqual((self.project / "AGENTS.md").read_text(encoding="utf-8"), "правило\n")
        (self.project / "CLAUDE.md").write_text("правило 2\n", encoding="utf-8")
        self.run_project()
        self.assertEqual((self.project / "AGENTS.md").read_text(encoding="utf-8"), "правило 2\n")

    def test_only_agents_md_gets_claude_import(self):
        (self.project / "AGENTS.md").write_text("правило\n", encoding="utf-8")
        mirror, _, _ = self.run_project()
        self.assertEqual((self.project / "CLAUDE.md").read_text(encoding="utf-8"), "@AGENTS.md\n")
        self.assertIn(self.project / "CLAUDE.md", mirror.created())
        mirror, lines, _ = self.run_project()
        self.assertEqual((mirror.changes, lines), ([], []))

    def test_two_different_rule_files_are_left_alone(self):
        (self.project / "CLAUDE.md").write_text("своё Claude\n", encoding="utf-8")
        (self.project / "AGENTS.md").write_text("своё Codex\n", encoding="utf-8")
        _, lines, _ = self.run_project()
        self.assertEqual(len(self.lines_of(lines, "conflict")), 1)
        self.assertEqual((self.project / "AGENTS.md").read_text(encoding="utf-8"), "своё Codex\n")
        self.assertEqual((self.project / "CLAUDE.md").read_text(encoding="utf-8"), "своё Claude\n")
        _, _, chat = self.run_project()
        self.assertEqual(chat, "")

    def test_import_line_is_not_a_conflict(self):
        (self.project / "CLAUDE.md").write_text("@AGENTS.md\n", encoding="utf-8")
        (self.project / "AGENTS.md").write_text("правило\n", encoding="utf-8")
        _, lines, _ = self.run_project()
        self.assertEqual(lines, [])

    def test_global_rules_one_side_is_mirrored(self):
        self.claude.mkdir()
        (self.claude / "CLAUDE.md").write_text("общее\n", encoding="utf-8")
        self.run_layer()
        self.assertEqual(self.text(".codex/AGENTS.md"), "общее\n")

    def test_global_rules_copy_follows_claude_edits(self):
        os.environ["CODEX_MIRROR_FORCE_COPY"] = "1"
        self.put(".codex/AGENTS.md", "общее\n")
        self.claude.mkdir()
        self.run_layer()
        self.assertFalse(self.plat.is_link(self.claude / "CLAUDE.md"))
        self.assertEqual(self.text(".claude/CLAUDE.md"), "общее\n")
        self.put(".claude/CLAUDE.md", "общее, правка\n")
        self.run_layer()
        self.assertEqual(self.text(".codex/AGENTS.md"), "общее, правка\n")

    def test_global_rules_differ_without_state(self):
        self.put(".claude/CLAUDE.md", "Claude\n")
        self.put(".codex/AGENTS.md", "Codex\n")
        _, lines, _ = self.run_layer()
        self.assertEqual(len(self.lines_of(lines, "conflict")), 1)
        self.assertEqual((self.text(".claude/CLAUDE.md"), self.text(".codex/AGENTS.md")), ("Claude\n", "Codex\n"))


ENTRY = SCRIPTS / "codex-mirror.py"
GIT_ID = ["-c", "user.name=test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false"]


def projects_module():
    from codex_mirror import projects
    return projects


class ProjectHome(MirrorHome):
    """Пробная домашняя папка с git-проектами; зеркало зовётся так же, как его зовёт проверка начала сессии."""

    def setUp(self):
        super().setUp()
        self.config = self.home / "config"
        (self.home / "no-hooks").mkdir()

    def git(self, folder, *args):
        return subprocess.run(["git", "-C", str(folder), *GIT_ID, "-c", f"core.hooksPath={self.home / 'no-hooks'}",
                               *args], capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()

    def make_repo(self, rel, files, commit=True):
        root = self.home / rel
        root.mkdir(parents=True, exist_ok=True)
        self.git(root, "init", "-q")
        for name, text in files.items():
            self.put(f"{rel}/{name}", text)
        if commit:
            self.git(root, "add", "-A")
            self.git(root, "commit", "-q", "-m", "начало")
        return root

    def make_global(self):
        self.put(".claude/CLAUDE.md", "общие правила\n")
        self.codex.mkdir(exist_ok=True)

    def exclude_lines(self, root):
        path = Path(self.git(root, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude"))
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def entry(self, *args, stdin=""):
        env = self.child_env(CODEX_MIRROR_STATE=str(self.state), CODEX_MIRROR_CONFIG=str(self.config))
        return subprocess.run([sys.executable, str(ENTRY), *args], input=stdin, capture_output=True, text=True,
                              encoding="utf-8", env=env, timeout=60)

    def hook(self, cwd, host="claude"):
        """Проверка начала сессии: вход как у программы; ответ — None (молчание) или JSON."""
        payload = {"session_id": "t", "hook_event_name": "SessionStart", "source": "startup", "cwd": str(cwd)}
        result = self.entry("session-start", "--host", host, stdin=json.dumps(payload))
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout) if result.stdout.strip() else None

    def message(self, answer):
        self.assertIsNotNone(answer)
        self.assertEqual(answer["systemMessage"], answer["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(answer["hookSpecificOutput"]["hookEventName"], "SessionStart")
        return answer["systemMessage"]

    def saved_state(self):
        return json.loads((self.state / "state.json").read_text(encoding="utf-8"))

    def files_outside_state(self):
        return {k: v for k, v in self.snapshot(self.home).items() if not k.startswith(("state/", "config/"))}


class Projects(ProjectHome):
    """Истории 29, 32: какой проект у сессии, его ключ и `.git/info/exclude`."""

    def setUp(self):
        super().setUp()
        self.projects = projects_module()

    def test_worktree_and_main_folder_share_one_key(self):
        main = self.make_repo("work/app", {"CLAUDE.md": "правила\n"})
        copy = self.home / "work/app-copy"
        self.git(main, "worktree", "add", "-q", str(copy))
        first, second = self.projects.resolve(main), self.projects.resolve(copy / ".")
        self.assertEqual(first.root, main)
        self.assertEqual(second.root, copy)
        self.assertEqual(first.key, second.key)
        self.assertEqual(first.key, str(main))

    def test_subfolder_gives_repo_root(self):
        main = self.make_repo("work/app", {"src/a.txt": "a\n"})
        self.assertEqual(self.projects.resolve(main / "src").root, main)

    def test_plain_folder_is_its_own_project(self):
        folder = self.home / "notes"
        folder.mkdir()
        got = self.projects.resolve(folder)
        self.assertEqual((got.root, got.key), (folder, str(folder)))

    def test_home_and_disk_root_give_no_project(self):
        self.assertIsNone(self.projects.resolve(self.home))
        self.assertIsNone(self.projects.resolve(Path(self.home.anchor)))
        self.git(self.home, "init", "-q")  # домашняя папка под git (файлы настроек): её подпапка — не проект
        (self.home / "docs").mkdir()
        self.assertIsNone(self.projects.resolve(self.home / "docs"))

    def test_exclude_adds_untracked_once_skips_tracked_and_ignored(self):
        main = self.make_repo("work/app", {"tracked.md": "t\n", ".gitignore": "/ignored.md\n"})
        copy = self.home / "work/app-copy"
        self.git(main, "worktree", "add", "-q", str(copy))
        for name in ("new.md", "ignored.md"):
            self.put(f"work/app-copy/{name}", "x\n")
        project = self.projects.resolve(copy)
        self.assertTrue(self.projects.is_tracked(project, Path("tracked.md")))
        self.assertFalse(self.projects.is_tracked(project, Path("new.md")))
        rels = [Path("new.md"), Path("tracked.md"), Path("ignored.md")]
        self.projects.exclude(project, rels)
        self.projects.exclude(project, rels)
        lines = self.exclude_lines(copy)
        self.assertEqual(lines.count("/new.md"), 1)
        self.assertNotIn("/tracked.md", lines)
        self.assertNotIn("/ignored.md", lines)
        self.assertEqual(self.exclude_lines(main), lines)  # у рабочей копии и основной папки один файл

    def test_plain_folder_exclude_does_nothing(self):
        folder = self.home / "notes"
        folder.mkdir()
        project = self.projects.resolve(folder)
        self.projects.exclude(project, [Path("a.md")])
        self.assertFalse(self.projects.is_tracked(project, Path("a.md")))
        self.assertEqual(list(folder.iterdir()), [])


class SessionStart(ProjectHome):
    """Истории 29, 30, 32–35, 42, 43, 47: прогон из проверки начала сессии."""

    def make_project(self, skills=("s",), commit_skills=False):
        main = self.make_repo("work/app", {"CLAUDE.md": "правила проекта\n"})
        for name in skills:
            self.put(f"work/app/.claude/skills/{name}/SKILL.md", f"---\nname: {name}\ndescription: d\n---\nтекст\n")
        if commit_skills:
            self.git(main, "add", "-A")
            self.git(main, "commit", "-q", "-m", "навыки")
        return main

    def test_first_run_only_plans_then_writes_then_silence(self):
        self.make_global()
        app = self.make_project()
        before = self.files_outside_state()
        text = self.message(self.hook(app))
        self.assertIn("создам", text)
        self.assertEqual(self.files_outside_state(), before)
        self.assertEqual(sorted(self.saved_state()["planned"]), sorted(["global", str(app)]))
        self.assertEqual(self.saved_state()["files"], {})
        self.hook(app, host="codex")
        self.assertEqual(self.text(".codex/AGENTS.md"), "общие правила\n")
        self.assertTrue((app / ".agents/skills/s/SKILL.md").is_file())
        self.assertIn("CLAUDE.md", tomllib.loads(self.text(".codex/config.toml"))["project_doc_fallback_filenames"])
        self.assertIsNone(self.hook(app))

    def test_config_toml_made_by_mirror_is_written_once_then_left_alone(self):
        """Приёмка F2, условие 1: файл создаёт само зеркало — строка правил и блок подключений уживаются,
        первый настоящий прогон пишет файл не больше раза, следующие не пишут и не делают копий."""
        self.make_global()
        self.put(".claude.json", json.dumps({"mcpServers": {"exa": {"type": "http", "url": "https://e.example/mcp"}}}))
        app = self.make_project()
        config = self.codex / "config.toml"

        def config_copies():
            folder = self.state / "backups"
            return sorted(p.name for p in folder.iterdir() if "config.toml" in p.name) if folder.is_dir() else []

        self.hook(app)  # первый прогон — только план
        self.assertFalse(config.exists())
        self.hook(app)  # первый настоящий: создаёт файл; второй записи не было — значит, нет и копии
        self.assertEqual(config_copies(), [])
        data = tomllib.loads(config.read_text(encoding="utf-8"))
        self.assertIn("CLAUDE.md", data["project_doc_fallback_filenames"])
        self.assertEqual(data["mcp_servers"]["exa"]["url"], "https://e.example/mcp")
        first = config.stat()
        for _ in range(3):
            self.assertIsNone(self.hook(app))
            again = config.stat()
            self.assertEqual((again.st_ino, again.st_mtime_ns), (first.st_ino, first.st_mtime_ns))
            self.assertEqual(config_copies(), [])
        self.assertEqual(tomllib.loads(config.read_text(encoding="utf-8")), data)

    def test_plan_is_cut_to_ten_lines_with_rest_count(self):
        app = self.make_project(skills=[f"s{n:02}" for n in range(14)])
        text = self.message(self.hook(app))
        self.assertLessEqual(len([line for line in text.splitlines() if line.startswith("создам")]), 10)
        self.assertRegex(text, r"(?m)^ещё \d+$")

    def test_worktree_shares_plan_mark_with_main_folder(self):
        app = self.make_project(commit_skills=True)
        self.message(self.hook(app))
        copy = self.home / "work/app-copy"
        self.git(app, "worktree", "add", "-q", str(copy))
        self.hook(copy)
        self.assertTrue((copy / ".agents/skills/s/SKILL.md").is_file())
        self.assertFalse((app / ".agents").exists())

    def test_home_folder_mirrors_only_global_layer(self):
        self.make_global()
        self.message(self.hook(self.home))
        self.assertEqual(self.saved_state()["planned"], ["global"])

    def test_created_files_go_to_exclude_once(self):
        app = self.make_project()
        self.hook(app)
        self.hook(app)
        self.put("work/app/.claude/skills/t/SKILL.md", "---\nname: t\ndescription: d\n---\nтекст\n")
        self.hook(app)
        self.hook(app)
        lines = self.exclude_lines(app)
        self.assertEqual(lines.count("/.agents/skills/s"), 1)
        self.assertEqual(lines.count("/.agents/skills/t"), 1)

    def test_tracked_file_with_machine_path_is_not_written(self):
        tool = (self.home / "bin/tool").as_posix()
        app = self.make_repo("work/app", {".claude/settings.json": "{}\n", ".codex/config.toml": 'model = "x"\n',
                                          ".mcp.json": json.dumps({"mcpServers": {"tool": {"command": tool}}})})
        self.hook(app)
        text = self.message(self.hook(app))
        self.assertIn(".codex/config.toml", text.replace("\\", "/"))
        self.assertEqual(self.text("work/app/.codex/config.toml"), 'model = "x"\n')
        again = self.hook(app)
        self.assertNotIn("config.toml", again["systemMessage"] if again else "")

    def test_old_python_line_comes_before_tomllib(self):
        code = textwrap.dedent(f"""
            import io, runpy, sys
            sys.version_info = (3, 9, 1, "final", 0)
            sys.argv = [{str(ENTRY)!r}, "session-start", "--host", "claude"]
            sys.stdin = io.StringIO("{{}}")
            try:
                runpy.run_path({str(ENTRY)!r}, run_name="__main__")
                code = None
            except SystemExit as stop:
                code = stop.code
            sys.stderr.write(f"code={{code}} tomllib={{'tomllib' in sys.modules}}\\n")
        """)
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8",
                                env=self.child_env(CODEX_MIRROR_STATE=str(self.state)), timeout=60)
        self.assertIn("code=0 tomllib=False", result.stderr)
        self.assertEqual(self.message(json.loads(result.stdout)), "нужен Python 3.11+, сейчас 3.9.1")

    def test_always_projects_run_and_missing_folder_goes_to_log(self):
        other = self.make_project()
        missing = self.home / "gone"
        self.config.mkdir()
        (self.config / "settings.json").write_text(json.dumps({"always_projects": [str(other), str(missing)]}),
                                                   encoding="utf-8")
        text = self.message(self.hook(self.home))
        self.assertNotIn("gone", text)
        self.assertEqual(self.saved_state()["planned"], [str(other)])
        self.assertIn(str(missing), (self.state / "mirror.log").read_text(encoding="utf-8"))

    def test_uninstall_removes_launcher_and_mirror_entries_keeps_files(self):
        for name in ("launcher.py", "plugin-root.txt", "backups/AGENTS.md.1"):
            path = self.state / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x\n", encoding="utf-8")
        ours = {"type": "command", "command": 'python3 "/x/codex-hook-adapter.py" --claude-command abc --event Stop'}
        launched = {"type": "command", "command": f'python3 "{(self.state / "launcher.py").as_posix()}" '
                                                  f'--event Stop --timeout 600 --cmd64 {b64("abc")}'}
        foreign = {"type": "command", "command": "echo own"}
        self.put(".codex/hooks.json", self.core.dump_json({"hooks": {
            "Stop": [{"hooks": [ours, launched]}, {"hooks": [foreign]}],
            "PreToolUse": [{"matcher": "x", "hooks": [launched]}]}}))
        config = self.put(".codex/config.toml", 'project_doc_fallback_filenames = ["CLAUDE.md"]  # codex-mirror\n')
        rules = self.put(".codex/AGENTS.md", "перенесённые правила\n")
        result = self.entry("uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.state / "launcher.py").exists())
        self.assertFalse((self.state / "plugin-root.txt").exists())
        self.assertTrue((self.state / "backups/AGENTS.md.1").exists())
        self.assertEqual(json.loads(self.text(".codex/hooks.json")), {"hooks": {"Stop": [{"hooks": [foreign]}]}})
        self.assertIn("# codex-mirror", config.read_text(encoding="utf-8"))
        self.assertEqual(rules.read_text(encoding="utf-8"), "перенесённые правила\n")
        self.assertIn(str(self.state / "backups"), result.stdout)

    def test_status_shows_state_folder_and_log(self):
        self.make_global()
        self.hook(self.home)
        self.hook(self.home)
        result = self.entry("status")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(self.state), result.stdout)
        self.assertIn("создал", result.stdout)

    def test_sync_command_runs_given_project_quietly(self):
        app = self.make_project()
        self.entry("sync", "--project", str(app))
        result = self.entry("sync", "--project", str(app), "--quiet")
        self.assertEqual((result.returncode, result.stdout), (0, ""))
        self.assertTrue((app / ".agents/skills/s/SKILL.md").is_file())


def git_bash():
    """Оболочка, которой Claude Code зовёт проверки: bash на Маке, Git Bash на Windows."""
    if not ON_WINDOWS:
        return shutil.which("bash")
    git = shutil.which("git")
    for parent in (Path(git).resolve().parents if git else []):
        if (parent / "bin/bash.exe").is_file():
            return str(parent / "bin/bash.exe")
    return None


# Ребёнок проверки пишет свой номер; в Git Bash — номер Windows из /proc, иначе номер bash.
CHILD_SLEEP = 'sleep 30 & p=$!; cat "/proc/$p/winpid" > "$PID_FILE" 2>/dev/null || echo "$p" > "$PID_FILE"; wait'


def process_alive(pid):
    if ON_WINDOWS:
        found = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                               timeout=30)
        return str(pid) in found.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class HookCommands(ProjectHome):
    """История 41: проверки начала сессии в обеих программах; на Windows `python3` бывает заглушкой Магазина."""

    def hook_entry(self, path):
        groups = json.loads((PLUGIN / path).read_text(encoding="utf-8"))["hooks"]["SessionStart"]
        self.assertEqual(len(groups), 1)
        self.assertNotIn("matcher", groups[0])
        (hook,) = groups[0]["hooks"]
        self.assertEqual((hook["type"], hook["timeout"]), ("command", 15))
        self.assertNotIn("async", hook)
        return hook

    def test_both_programs_call_session_start(self):
        claude = self.hook_entry("hooks/hooks.json")["command"]
        self.assertTrue(claude.startswith('python3 "${CLAUDE_PLUGIN_ROOT}/scripts/codex-mirror.py" '
                                          'session-start --host claude'), claude)
        self.assertIn('py -3 "${CLAUDE_PLUGIN_ROOT}/scripts/codex-mirror.py"', claude)
        codex = self.hook_entry("codex/hooks.json")
        self.assertEqual(codex["command"], 'python3 "${PLUGIN_ROOT}/scripts/codex-mirror.py" session-start --host codex')
        self.assertEqual(codex["commandWindows"],
                         'py -3 "${PLUGIN_ROOT}/scripts/codex-mirror.py" session-start --host codex')

    def make_bin(self, python3_works):
        folder = self.home / "bin"
        folder.mkdir()
        python = Path(sys.executable).as_posix()
        stub = 'echo "Python was not found; run without arguments to install from the Microsoft Store" >&2\nexit 9009'
        scripts = {"python3": f'exec "{python}" "$@"' if python3_works else stub,
                   "py": f'[ "$1" = "-3" ] && shift\necho py >> "{(self.home / "called").as_posix()}"\n'
                         f'exec "{python}" "$@"'}
        for name, body in scripts.items():
            path = folder / name
            path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8", newline="\n")
            path.chmod(0o755)
        return folder

    def run_claude_command(self, folder):
        bash = git_bash()
        if bash is None:
            self.skipTest("нет bash: Claude Code зовёт проверки через bash")
        self.make_global()
        command = self.hook_entry("hooks/hooks.json")["command"]
        env = self.child_env(CODEX_MIRROR_STATE=str(self.state), CODEX_MIRROR_CONFIG=str(self.config),
                             CLAUDE_PLUGIN_ROOT=str(PLUGIN), PATH=str(folder))
        return subprocess.run([bash, "-c", command], input=json.dumps({"cwd": str(self.home)}), capture_output=True,
                              text=True, encoding="utf-8", env=env, timeout=60)

    def test_claude_command_falls_back_to_py_when_python3_is_store_stub(self):
        result = self.run_claude_command(self.make_bin(python3_works=False))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("создам", self.message(json.loads(result.stdout)))
        self.assertTrue((self.home / "called").exists())

    def test_claude_command_uses_python3_when_it_works(self):
        result = self.run_claude_command(self.make_bin(python3_works=True))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("создам", self.message(json.loads(result.stdout)))
        self.assertFalse((self.home / "called").exists())

    @unittest.skipUnless(ON_WINDOWS, ONLY_WINDOWS)
    def test_codex_windows_command_runs(self):
        self.make_global()
        command = self.hook_entry("codex/hooks.json")["commandWindows"].replace("${PLUGIN_ROOT}", str(PLUGIN))
        env = self.child_env(CODEX_MIRROR_STATE=str(self.state), CODEX_MIRROR_CONFIG=str(self.config))
        result = subprocess.run(command, shell=True, input=json.dumps({"cwd": str(self.home)}), capture_output=True,
                                text=True, encoding="utf-8", env=env, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("создам", self.message(json.loads(result.stdout)))


def adapter_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("codex_hook_adapter_test", SCRIPTS / "codex-hook-adapter.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WindowsBash(TempHome):
    """История 52: bash для проверок на Windows — только из Git for Windows рядом с git.exe из PATH.
    Ветка Windows испытывается и на Маке: признак системы подменён, папки Git — пробные."""

    def setUp(self):
        super().setUp()
        self.adapter = adapter_module()
        self.disk = self.home / "disk"
        os.environ.pop("CODEX_MIRROR_BASH", None)

    def file(self, rel):
        path = self.disk / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        for name in ("git.exe", "git") if path.name == "git.exe" else ():
            twin = path.with_name(name)  # «git» — чтобы прежний поиск через shutil.which находил его и на Маке
            twin.write_bytes(b"x")
            os.chmod(twin, 0o755)
        return path

    def find(self, path_entries, cwd=None):
        cwd = cwd or self.home
        here = os.getcwd()
        os.chdir(cwd)
        try:
            with mock.patch.object(self.adapter, "WINDOWS", True), \
                    mock.patch.dict(os.environ, {"PATH": os.pathsep.join(str(e) for e in path_entries)}):
                found = self.adapter.find_bash()
        finally:
            os.chdir(here)
        return Path(found).resolve() if found else None

    def test_bash_next_to_git_cmd_and_mingw(self):
        bash = self.file("Git/bin/bash.exe").resolve()
        self.file("Git/cmd/git.exe")
        self.file("Git/mingw64/bin/git.exe")
        self.assertEqual(self.find([self.disk / "Git/cmd"]), bash)
        self.assertEqual(self.find([self.disk / "Git/mingw64/bin"]), bash)

    def test_planted_bash_higher_up_is_not_taken(self):
        """Подложенный `C:\\bin\\bash.exe` выше папки Git не запускается."""
        self.file("bin/bash.exe")
        self.file("Program Files/Git/cmd/git.exe")
        self.assertIsNone(self.find([self.disk / "Program Files/Git/cmd"]))

    def test_git_in_current_folder_is_ignored(self):
        """Чужой клон с подложенными git.exe и bin/bash.exe: текущая папка и «.» в PATH не смотрятся."""
        bash = self.file("Git/bin/bash.exe").resolve()
        self.file("Git/cmd/git.exe")
        self.file("clone/bin/bash.exe")
        self.file("clone/cmd/git.exe")
        found = self.find([".", "cmd", self.disk / "Git/cmd"], cwd=self.disk / "clone/cmd")
        self.assertEqual(found, bash)

    def test_no_git_gives_none(self):
        self.assertIsNone(self.find([self.home / "empty"]))


def launcher_module():
    from codex_mirror import launcher
    return launcher


def b64(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


# Кавычки обоих видов, `$`, пробелы, обратная черта и кириллица — всё, что ломает склейку строк в оболочку.
TRICKY = r"""printf '%s|' "дом $HOME" 'кав "x" $X' 'a\b c' "$((1+2))" \"ё\" >> "$OUT_FILE" """.strip()
POLICY_FUNCTIONS = ("actor_id", "requires_live_tool_state", "plan_hook", "resolve_scope", "health_context",
                    "event_run")


class StageB(ProjectHome):
    """Истории 33, 50–55: проверки Claude работают под Codex через запускатель в папке состояния."""

    def setUp(self):
        super().setUp()
        self.launcher = launcher_module()

    def claude_hooks(self, *commands, event="PreToolUse", matcher="Bash", timeout=None):
        hooks = [{"type": "command", "command": command} for command in commands]
        if timeout is not None:
            for hook in hooks:
                hook["timeout"] = timeout
        group = {"hooks": hooks} if matcher is None else {"matcher": matcher, "hooks": hooks}
        self.put(".claude/settings.json", self.core.dump_json({"hooks": {event: [group]}}))

    def adapter(self):
        return ["python3", (self.state / self.launcher.LAUNCHER_NAME).as_posix()]

    def mirror(self, root=PLUGIN):
        self.codex.mkdir(exist_ok=True)
        self.launcher.install(self.state, root)
        self.run_layer(adapter=self.adapter())
        return json.loads(self.text(".codex/hooks.json"))

    def payload(self, event="PreToolUse"):
        data = {"hook_event_name": event, "session_id": "t", "cwd": str(self.home)}
        if event in ("PreToolUse", "PostToolUse"):
            data.update(tool_name="exec_command", tool_input={"cmd": "ls"})
        return data

    def program(self, command):
        """Слова записи для запуска: программа из записи для этой системы. Подмены нет — запись проверяется как есть."""
        words = shlex.split(command)
        found = shutil.which(words[0])
        if not found:
            self.skipTest(f"нет программы «{words[0]}» из записи hooks.json для этой системы")
        return [found, *words[1:]]

    def codex_env(self, **env):
        return self.child_env(CODEX_MIRROR_STATE=str(self.state), CODEX_MIRROR_CONFIG=str(self.config), **env)

    def codex_run(self, command, event="PreToolUse", stdin=None, **env):
        """Как Codex зовёт запись `hooks.json`: команда для этой системы, на входе JSON события."""
        text = json.dumps(self.payload(event), ensure_ascii=False) if stdin is None else stdin
        return subprocess.run(self.program(command), input=text, capture_output=True, text=True, encoding="utf-8",
                              env=self.codex_env(**env), timeout=60, cwd=self.home)

    @staticmethod
    def system_command(entry):
        """Codex на Windows берёт `commandWindows`, на остальных системах — `command`."""
        return entry["commandWindows"] if ON_WINDOWS else entry["command"]

    def only_entry(self, hooks, event="PreToolUse"):
        (group,) = hooks["hooks"][event]
        (entry,) = group["hooks"]
        return self.system_command(entry)

    def wait_pid(self, pid_file):
        for _ in range(200):
            text = pid_file.read_text(encoding="utf-8").strip() if pid_file.exists() else ""
            if text.isdigit():
                return int(text)
            time.sleep(0.05)
        self.fail("проверка не записала номер процесса")

    def assert_dies(self, pid, seconds=10):
        for _ in range(int(seconds / 0.1)):
            if not process_alive(pid):
                return
            time.sleep(0.1)
        self.fail(f"дочерний процесс {pid} жив")

    def need_bash(self):
        bash = git_bash()
        if bash is None:
            self.skipTest("нет bash: проверки Claude идут через bash")
        return bash

    def test_codex_command_shape(self):
        path = (self.state / "launcher.py").as_posix()
        got = self.launcher.codex_command(self.state, "PreToolUse", 10, TRICKY, "Write|Edit")
        self.assertEqual(got, f'python3 "{path}" --event PreToolUse --timeout 10 --cmd64 {b64(TRICKY)} '
                              f'--matcher64 {b64("Write|Edit")}')
        self.assertEqual(self.launcher.codex_command(self.state, "Stop", 600, "x", None),
                         f'python3 "{path}" --event Stop --timeout 600 --cmd64 {b64("x")}')
        self.assertNotIn("\\", got)

    def test_command_reaches_bash_byte_for_byte(self):
        bash = self.need_bash()
        self.claude_hooks(TRICKY)
        command = self.only_entry(self.mirror())
        self.assertIn(b64(TRICKY), command)
        via = self.home / "via-codex.txt"
        result = self.codex_run(command, OUT_FILE=str(via))
        self.assertEqual(result.returncode, 0, result.stderr)
        direct = self.home / "direct.txt"
        subprocess.run([bash, "-c", TRICKY], env=self.child_env(OUT_FILE=str(direct)), input="", check=True,
                       capture_output=True, timeout=30)
        self.assertEqual(via.read_bytes(), direct.read_bytes())
        self.assertIn("кав \"x\" $X|a\\b c|3|", via.read_text(encoding="utf-8"))

    def test_hung_check_stops_with_children(self):
        self.need_bash()
        pid_file = self.home / "child.pid"
        self.claude_hooks(CHILD_SLEEP, timeout=2)
        command = self.only_entry(self.mirror())
        start = time.monotonic()
        result = self.codex_run(command, PID_FILE=str(pid_file))
        self.assertLess(time.monotonic() - start, 15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("systemMessage", json.loads(result.stdout))
        self.assert_dies(self.wait_pid(pid_file))

    def test_killed_launcher_leaves_no_children(self):
        """Codex убил запускатель по своему сроку — проверка и её дети не переживают его."""
        self.need_bash()
        pid_file = self.home / "child.pid"
        self.claude_hooks(CHILD_SLEEP, timeout=60)
        command = self.only_entry(self.mirror())
        process = subprocess.Popen(self.program(command), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, env=self.codex_env(PID_FILE=str(pid_file)), cwd=self.home)
        try:
            process.stdin.write(json.dumps(self.payload()).encode("utf-8"))
            process.stdin.close()
            pid = self.wait_pid(pid_file)
        finally:
            process.kill()
            process.wait(timeout=10)
        self.assert_dies(pid)

    def test_deadline_counts_from_adapter_start(self):
        """Подготовка политики съела срок — проверка не запускается, ответ приходит в срок Codex."""
        self.need_bash()
        policy = self.put("slow-policy.py", textwrap.dedent("""
            import time

            def before_run(context):
                time.sleep(3)
                return {}
            """))
        self.config.mkdir()
        (self.config / "settings.json").write_text(json.dumps({"adapter_policy": str(policy)}), encoding="utf-8")
        mark = self.home / "ran"
        self.claude_hooks('touch "$MARK"', timeout=3)
        command = self.only_entry(self.mirror())
        start = time.monotonic()
        result = self.codex_run(command, MARK=str(mark))
        self.assertLess(time.monotonic() - start, 6)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("срок", json.loads(result.stdout)["systemMessage"])
        self.assertFalse(mark.exists())

    def test_empty_matcher_runs_for_every_tool(self):
        """Пустой матчер Claude — «все инструменты»: запись без `--matcher64`, проверка идёт."""
        self.need_bash()
        mark = self.home / "ran"
        self.claude_hooks('touch "$MARK"', matcher="")
        command = self.only_entry(self.mirror())
        self.assertNotIn("--matcher64", command)
        result = self.codex_run(command, MARK=str(mark))
        self.assertEqual((result.returncode, result.stdout.strip()), (0, ""), result.stderr)
        self.assertTrue(mark.exists())

    def test_every_entry_has_windows_command(self):
        """На Windows `python3` бывает заглушкой Магазина: у каждой записи есть `py -3` (как в codex/hooks.json)."""
        self.claude_hooks("echo one", "echo two", matcher="")
        hooks = self.mirror()
        launcher_path = (self.state / self.launcher.LAUNCHER_NAME).as_posix()
        for entry in hooks["hooks"]["PreToolUse"][0]["hooks"]:
            self.assertTrue(entry["command"].startswith(f'python3 "{launcher_path}" '))
            self.assertEqual(entry["commandWindows"], "py -3 " + entry["command"][len("python3 "):])
        back = self.core.hooks_to_claude(hooks)
        self.assertNotIn("commandWindows", json.dumps(back))
        self.assertEqual([h["command"] for h in back["PreToolUse"][0]["hooks"]], ["echo one", "echo two"])

    def test_without_bash_one_line_once_then_silence(self):
        mark = self.home / "ran"
        self.claude_hooks('touch "$MARK"')
        command = self.only_entry(self.mirror())
        env = {"CODEX_MIRROR_BASH": str(self.home / "no-bash.exe"), "MARK": str(mark)}
        first = self.codex_run(command, **env)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("Git for Windows (git-scm.com)", json.loads(first.stdout)["systemMessage"])
        second = self.codex_run(command, **env)
        self.assertEqual((second.returncode, second.stdout.strip()), (0, ""))
        self.assertFalse(mark.exists())

    def test_new_plugin_root_keeps_hooks_changed_command_rewrites(self):
        self.claude_hooks("echo one")
        self.mirror()
        before = self.text(".codex/hooks.json")
        other = self.home / "plugin-v2"
        (other / "scripts").mkdir(parents=True)
        self.mirror(root=other)
        self.assertEqual((self.state / "plugin-root.txt").read_text(encoding="utf-8").strip(), str(other))
        self.assertEqual(self.text(".codex/hooks.json"), before)
        self.claude_hooks("echo two")
        self.mirror(root=other)
        after = self.text(".codex/hooks.json")
        self.assertNotEqual(after, before)
        self.assertIn(b64("echo two"), after)

    def test_launcher_calls_current_adapter(self):
        self.claude_hooks("echo one")
        command = self.only_entry(self.mirror())
        other = self.home / "plugin-v2"
        self.put("plugin-v2/scripts/codex-hook-adapter.py",
                 'import json, sys\nprint(json.dumps({"systemMessage": "v2 " + " ".join(sys.argv[1:3])}))\n')
        self.launcher.install(self.state, other)
        result = self.codex_run(command)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["systemMessage"], "v2 --event PreToolUse")

    def test_launcher_without_adapter_says_and_exits_zero(self):
        self.claude_hooks("echo one")
        command = self.only_entry(self.mirror())
        (self.state / "plugin-root.txt").write_text(str(self.home / "gone") + "\n", encoding="utf-8")
        result = self.codex_run(command)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("codex-hook-adapter.py", json.loads(result.stdout)["systemMessage"])

    def test_broken_input_never_breaks_session(self):
        self.claude_hooks("echo one")
        command = self.only_entry(self.mirror())
        result = self.codex_run(command, stdin="не JSON")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("systemMessage", json.loads(result.stdout))

    def test_mod_hooks_are_not_carried(self):
        mod = 'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/x.py"'
        self.claude_hooks(mod, "echo own", event="Stop", matcher=None)
        text = json.dumps(self.mirror())
        self.assertNotIn(b64(mod), text)
        self.assertIn(b64("echo own"), text)

    def test_policy_functions_are_used(self):
        self.need_bash()
        policy = self.put("policy.py", textwrap.dedent("""
            def plan_hook(root, payload, event, command, matcher):
                return ("skip" if "skip-me" in command else "run"), command, matcher

            def before_run(context):
                return {"env": {"MIRROR_POLICY_VALUE": "из политики " + context["event"]}}
            """))
        self.config.mkdir()
        (self.config / "settings.json").write_text(json.dumps({"adapter_policy": str(policy)}), encoding="utf-8")
        out, mark = self.home / "out.txt", self.home / "skipped"
        self.claude_hooks('printf %s "$MIRROR_POLICY_VALUE" > "$OUT_FILE"', 'touch "$MARK" # skip-me')
        hooks = self.mirror()
        for entry in hooks["hooks"]["PreToolUse"][0]["hooks"]:
            result = self.codex_run(self.system_command(entry), OUT_FILE=str(out), MARK=str(mark))
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(out.read_text(encoding="utf-8"), "из политики PreToolUse")
        self.assertFalse(mark.exists())

    def test_without_policy_checks_run_and_broken_policy_is_said(self):
        self.need_bash()
        out = self.home / "out.txt"
        self.claude_hooks('printf ok > "$OUT_FILE"; echo \'{"hookSpecificOutput": {"hookEventName": "PreToolUse", '
                          '"permissionDecision": "deny", "permissionDecisionReason": "нельзя"}}\'')
        command = self.only_entry(self.mirror())
        result = self.codex_run(command, OUT_FILE=str(out))
        answer = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual((answer["permissionDecision"], answer["permissionDecisionReason"]), ("deny", "нельзя"))
        self.assertEqual(out.read_text(encoding="utf-8"), "ok")
        out.unlink()
        self.config.mkdir()
        broken = self.put("broken.py", "def (:\n")
        (self.config / "settings.json").write_text(json.dumps({"adapter_policy": str(broken)}), encoding="utf-8")
        result = self.codex_run(command, OUT_FILE=str(out))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("broken.py", json.loads(result.stdout).get("systemMessage", ""))
        self.assertEqual(out.read_text(encoding="utf-8"), "ok")

    def test_session_start_installs_launcher_tracked_hooks_not_written(self):
        self.make_global()
        hooks = self.core.dump_json({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo own"}]}]}})
        app = self.make_repo("work/app", {".claude/settings.json": hooks, ".codex/hooks.json": "{}\n"})
        self.hook(app)
        text = self.message(self.hook(app))
        self.assertEqual((self.state / "plugin-root.txt").read_text(encoding="utf-8").strip(), str(PLUGIN.resolve()))
        self.assertTrue((self.state / "launcher.py").is_file())
        self.assertEqual(self.text("work/app/.codex/hooks.json"), "{}\n")
        self.assertIn(".codex/hooks.json", text.replace("\\", "/"))
        plain = self.make_repo("work/plain", {".claude/settings.json": hooks})
        self.hook(plain)
        self.hook(plain)
        self.assertIn(b64("echo own"), self.text("work/plain/.codex/hooks.json"))

    def test_adapter_header_and_no_shell_string(self):
        text = (SCRIPTS / "codex-hook-adapter.py").read_text(encoding="utf-8")
        header = text.split('"""')[1]
        for name in POLICY_FUNCTIONS:
            self.assertIn(name, header)
        self.assertIn("Без политики", header)
        self.assertNotIn("shell=True", text)

    def test_changelog_starts_with_this_version(self):
        version = json.loads((PLUGIN / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))["version"]
        first = (PLUGIN / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()[0]
        self.assertEqual(first, f"# Claude ↔ Codex Mirror {version}")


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
            self.assertEqual(card["version"], "0.2.0")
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

    def test_readmes_describe_this_version(self):
        """README на двух языках говорят о той же версии, что карточка и CHANGELOG: перенос проверок,
        `adapter_policy`, Git Bash на Windows; следов 0.1.0 («проверки не переносятся») нет."""
        version = self.read("plugins/codex-mirror/.claude-plugin/plugin.json")["version"]
        for name, stale in (("README.md", ("Not moved", "does not move hooks", "Not used in")),
                            ("README.ru.md", ("Не переносятся", "не переносит проверки (hooks)", "не используется"))):
            text = (PLUGIN / name).read_text(encoding="utf-8")
            missing = [w for w in (f"· {version} ·", "adapter_policy", "before_run", "Git for Windows", "Git Bash",
                                   "hooks.json", "base64") if w not in text]
            left = [w for w in ("0.1.0", *stale) if w in text]
            self.assertEqual((missing, left), ([], []), name)

    def test_no_personal_traces(self):
        """R63: в моде нет путей и слов личной системы; разрешены автор и адрес каталога в карточках."""
        pattern = re.compile(r"vladblad|/Users/|life-os|lifeos|life_os|ceo-os|ceoos|нео\b|reminders|homebrew|memory_guard",
                             re.IGNORECASE)
        allowed = re.compile(r'^\s*("name": "vladblad1"|"repository": "https://github\.com/vladblad1/vladblad-mods-public"),?$')
        catalog = ("vladblad1/vladblad-mods-public", "vladblad-mods-public")  # адрес открытого каталога в командах установки
        docs = {"README.md", "README.ru.md", "CHANGELOG.md"}
        found = []
        for path in sorted(p for p in PLUGIN.rglob("*") if p.is_file()):
            for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                checked = line
                if path.parent == PLUGIN and path.name in docs:
                    for address in catalog:
                        checked = checked.replace(address, "")
                if pattern.search(checked) and not (path.name == "plugin.json" and allowed.match(line)):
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
            self.assertRegex(result.stdout, r"^PASS Claude ↔ Codex Mirror 0\.2\.0: \d+ files match")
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
