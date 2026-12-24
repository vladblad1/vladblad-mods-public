"""Check the local Communication Culture package. Run from any directory."""
import json
import re
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[1]
NAME = "communication-culture"
SKILL = ROOT / "skills" / NAME / "SKILL.md"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check_catalogs():
    metadata = SKILL.read_text(encoding="utf-8").split("---", 2)[1].splitlines()
    if [line for line in metadata if line.startswith("name:")] != ["name: " + NAME]:
        raise ValueError("Incorrect skill name")
    for client, folder in (("claude", ".claude-plugin"), ("codex", ".agents/plugins")):
        catalog = read_json(REPO / folder / "marketplace.json")
        if client == "claude" and catalog.get("renames", {}).get("clear-writing") != NAME:
            raise ValueError("Claude marketplace rename missing or incorrect")
        if any(e["name"] == "clear-writing" for e in catalog["plugins"]):
            raise ValueError(f"{client}: retired plugin still listed")
        entries = [e for e in catalog["plugins"] if e["name"] == NAME]
        if len(entries) != 1:
            raise ValueError(f"{client}: expected one Communication Culture entry, found {len(entries)}")
        source = entries[0]["source"]
        expected = f"./plugins/{NAME}"
        if source != (expected if client == "claude" else {"source": "local", "path": expected}):
            raise ValueError(f"{client}: incorrect plugin path")
        if sum(e["source"] == source for e in catalog["plugins"]) != 1:
            raise ValueError(f"{client}: duplicate plugin source")
        manifest = read_json(ROOT / f".{client}-plugin/plugin.json")
        if [line for line in metadata if line.startswith("description: ")] != ["description: " + manifest["description"]]:
            raise ValueError(f"{client}: inconsistent skill description")
        if "version" in entries[0] and entries[0]["version"] != manifest["version"]:
            raise ValueError(f"{client}: catalog and manifest versions differ")
        if manifest["name"] != entries[0]["name"]:
            raise ValueError(f"{client}: plugin name mismatch")


RESOURCES = {"ru", "ru-examples", "en", "en-examples", "instruction", "table", "handoff", "communication",
             "decision", "purchase", "stock", "reply", "reply-examples", "reader", "version"}
REFS = SKILL.parent / "references"
MANIFESTS = [ROOT / f".{client}-plugin/plugin.json" for client in ("claude", "codex")]


def check_release():
    missing = sorted(name for name in RESOURCES if not (REFS / f"{name}.md").is_file())
    if missing:
        raise ValueError(f"Missing resources: {missing}")
    versions = {read_json(path)["version"] for path in MANIFESTS}
    if len(versions) != 1 or not re.fullmatch(r"\d+\.\d+\.\d+", next(iter(versions))):
        raise ValueError(f"Invalid release versions: {versions}")
    version = versions.pop()
    marker = f"# Communication Culture {version}"
    for path in [SKILL, ROOT / "agents/reader.md", *REFS.glob("*.md")]:
        body = path.read_text(encoding="utf-8")
        if body.startswith("---\n"):
            _, delimiter, body = body[4:].partition("\n---\n")
            if not delimiter:
                raise ValueError(f"{path.relative_to(ROOT)}: unterminated front matter")
        lines = body.lstrip("\n").splitlines()
        headings = [line for line in lines if re.match(r"^\s*#\s+Communication Culture\b", line)]
        if not lines or lines[0] != marker or headings != [marker]:
            raise ValueError(f"{path.relative_to(ROOT)}: expected one leading {marker}")
    helper = (SKILL.parent / "scripts/reader.py").read_text(encoding="utf-8")
    if helper.splitlines().count(f'VERSION = "{version}"') != 1:
        raise ValueError("Helper version mismatch")
    if read_json(MANIFESTS[1])["skills"] != "./skills/":
        raise ValueError("Invalid Codex skill directory")
    if set(ROOT.rglob("SKILL.md")) != {SKILL}:
        raise ValueError("Expected exactly one shared skill")
    print(f"PASS release {version}, {len(RESOURCES)} resources")


def check_contents():
    allowed = {ROOT / "tests/test_reader.py", SKILL.parent / "scripts/reader.py", ROOT / "tests/regression.py", ROOT / "CHANGELOG.md", SKILL, *MANIFESTS, ROOT / "agents/reader.md", ROOT / "tests/check.py",
               ROOT / "README.md", ROOT / "README.ru.md"}
    allowed.update(REFS / f"{name}.md" for name in RESOURCES)
    actual = set()
    for path in ROOT.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Unexpected link: {path.relative_to(ROOT)}")
        if not path.is_dir():
            actual.add(path)
    if actual != allowed:
        changes = sorted(str(p.relative_to(ROOT)) for p in actual ^ allowed)
        raise ValueError(f"Unexpected or missing package files: {changes}")
    for doc in ("README.md", "README.ru.md"):
        if f"(plugins/communication-culture/{doc})" not in (REPO / "README.md").read_text(encoding="utf-8"):
            raise ValueError(f"Missing catalog link to {doc}")
        text = (ROOT / doc).read_text(encoding="utf-8")
        for target in re.findall(r"\]\(([^)]+)\)", text):
            if target.startswith("https://"):
                continue
            path = (ROOT / target.split("#")[0]).resolve()
            if path not in allowed:
                raise ValueError(f"Invalid package link in {doc}: {target}")
    print(f"PASS package inventory ({len(actual)} files), catalog and local links")


if __name__ == "__main__":
    check_catalogs()
    print("PASS catalogs")
    check_release()
    check_contents()
