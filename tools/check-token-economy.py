"""Compare both installed packages to a clean release. Trust is a separate runtime check."""
import json
from pathlib import Path
import runpy
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]
PLUGIN = REPO / "plugins/token-economy"
MARKET = "vladblad-mods-public"
NAME = "token-economy@" + MARKET


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def git(*args):
    return subprocess.check_output(["git", "-C", str(REPO), *args], text=True).strip()


def verify():
    expected = read(PLUGIN / ".claude-plugin/plugin.json")["version"]
    if read(PLUGIN / ".codex-plugin/plugin.json")["version"] != expected:
        sys.exit("Manifest versions differ")
    setup = runpy.run_path(str(PLUGIN / "setup.py"))
    registry = setup["CLAUDE_HOME"] / "plugins/installed_plugins.json"
    installed = next((row for row in read(registry)["plugins"].get(NAME, [])
                      if row["scope"] == "user"), None)
    if not installed or installed["version"] != expected:
        sys.exit("Missing or outdated Claude Code user installation")
    codex = setup["CODEX_HOME"]
    cache = codex / "plugins/cache" / MARKET / "token-economy" / expected
    files = git("ls-files", "--", "plugins/token-economy").splitlines()
    if not files or git("status", "--porcelain", "--", "plugins/token-economy"):
        sys.exit("Run from a clean release checkout")
    issues = []
    wanted = {(REPO / rel).relative_to(PLUGIN) for rel in files}
    for label, root in (("Claude Code", Path(installed["installPath"])), ("Codex", cache)):
        for rel in wanted:
            target = root / rel
            if not target.is_file() or target.read_bytes() != (PLUGIN / rel).read_bytes():
                issues.append(f"{label}: {rel}")
        for item in root.rglob("*"):
            rel = item.relative_to(root)
            if rel.match("scripts/__pycache__/reply-language.*.pyc"):
                continue
            if item.is_file() and rel not in wanted and rel.parts[0] != ".in_use":
                issues.append(f"{label}: unexpected {rel}")
    if (codex / "hooks.json").exists():
        legacy = read(codex / "hooks.json").get("hooks", {})
        if any(setup["is_mod"](h.get("command", "")) for groups in legacy.values()
               for group in groups for h in group.get("hooks", [])):
            issues.append("Legacy Codex hooks remain. Review native hooks before migration.")
    for skill in (PLUGIN / "skills").iterdir():
        if setup["is_mod_skill"](Path.home() / ".agents/skills" / skill.name):
            issues.append(f"Legacy skill remains: {skill.name}")
    if issues:
        sys.exit("\n".join(issues))
    print(f"Matched {len(files)} files per package at {expected}. Check active skills and hook trust in each client.")


if __name__ == "__main__":
    verify()
