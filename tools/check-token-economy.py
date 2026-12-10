"""Read-only release check for a maintainer using Claude Code and Codex together."""
import json
from pathlib import Path
import runpy
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]
PLUGIN = REPO / "plugins/token-economy"
NAME = "token-economy@vladblad-mods-public"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def git(*args):
    return subprocess.check_output(["git", "-C", str(REPO), *args], text=True).strip()


def verify():
    expected = read(PLUGIN / ".claude-plugin/plugin.json")["version"]
    setup = runpy.run_path(str(PLUGIN / "setup.py"))
    registry = setup["CLAUDE_HOME"] / "plugins/installed_plugins.json"
    installed = next((row for row in read(registry)["plugins"].get(NAME, [])
                      if row["scope"] == "user"), None)
    if not installed:
        sys.exit("No user installation in Claude Code")
    catalog = setup["CLAUDE_HOME"] / "plugins/marketplaces/vladblad-mods-public/plugins/token-economy"
    issues = []
    if installed["version"] != expected:
        issues.append("Claude registry reports " + installed["version"])
    files = git("ls-files", "--", "plugins/token-economy").splitlines()
    if not files or git("status", "--porcelain", "--", "plugins/token-economy"):
        sys.exit("Run from a clean release checkout")
    for label, root in (("Claude Code", Path(installed["installPath"])), ("Codex catalog", catalog)):
        for rel in files:
            source = REPO / rel
            target = root / source.relative_to(PLUGIN)
            if not target.is_file() or target.read_bytes() != source.read_bytes():
                issues.append(f"{label}: {rel}")
        print(label, read(root / ".claude-plugin/plugin.json")["version"])
    actual = read(setup["CODEX_HOME"] / "hooks.json")["hooks"]
    count = sum(1 for groups in actual.values() for group in groups for hook in group.get("hooks", [])
                if setup["is_mod"](hook.get("command", "")))
    if count != len(setup["CODEX_HOOKS"]):
        issues.append(f"Expected {len(setup['CODEX_HOOKS'])} Codex hooks, found {count}")
    for event, groups in setup["codex_entries"](catalog).items():
        for group in groups:
            if group not in actual.get(event, []):
                issues.append(f"Codex hook mismatch: {event} {group['hooks'][0]['command'].split('--script')[-1]}")
    for skill in (PLUGIN / "skills").iterdir():
        local = Path.home() / ".agents/skills" / skill.name
        if not (local / "SKILL.md").is_file():
            issues.append(f"Missing Codex skill: {skill.name}")
        elif not setup["is_mod_skill"](local):
            print("Separate local skill, verify its reference manually:", skill.name)
        elif (local / "SKILL.md").read_bytes() != (skill / "SKILL.md").read_bytes():
            issues.append(f"Stale Codex skill: {skill.name}")
    if issues:
        sys.exit("Installation mismatch:\n" + "\n".join(issues))
    print(f"Matched {len(files)} tracked files per copy and {len(setup['CODEX_HOOKS'])} Codex hooks to {expected}")


if __name__ == "__main__":
    verify()
