"""Regression checks for both catalogs and the reader contract. Offline only."""
import json
import runpy
from pathlib import Path
from unittest.mock import patch

CHECK = runpy.run_path(str(Path(__file__).with_name("check.py")))
ROOT = CHECK["ROOT"]
REPO = CHECK["REPO"]
CURRENT = CHECK["read_json"](ROOT / ".codex-plugin/plugin.json")["version"]


def expect_failure(check, cause):
    try:
        check()
    except ValueError:
        return
    raise AssertionError(cause)


def test_catalog_numbers():
    for folder in (".agents/plugins", ".claude-plugin"):
        catalog = REPO / folder / "marketplace.json"
        orig = CHECK["read_json"]
        def read(path):
            value = orig(path)
            if path == catalog:
                entry = next(e for e in value["plugins"] if e["name"] == "clear-writing")
                entry["version"] = "0.0.0" if CURRENT != "0.0.0" else "0.0.1"
            return value
        with patch.dict(CHECK["check_catalogs"].__globals__, read_json=read):
            expect_failure(CHECK["check_catalogs"], f"Stale catalog accepted in {folder}")


def test_reader_contract():
    agent = (ROOT / "agents/reader.md").read_text(encoding="utf-8")
    header = agent.split("---", 2)[1].splitlines()
    assert [s for s in header if s.startswith("tools:")] == ["tools: ToolSearch"], "Invalid Claude tool allowlist"
    assert "omitClaudeMd: true" in header
    assert "effort: medium" in header
    assert "Two adjacent amounts do not establish inclusion" in agent
    assert "who can use how much" in agent
    assert "two separate evidence lines" in agent
    assert "link or path" in (CHECK["REFS"] / "handoff.md").read_text()
    assert "link placeholder" in CHECK["SKILL"].read_text()
    assert "membership" in agent.lower() and "eligibility" in agent.lower()
    assert "for someone else" in agent
    assert "same location" in agent and "not evidence of inclusion" in agent
    assert "из них" in agent and "сколько доступно" in agent
    assert not any(s.startswith(("maxTurns:", "skills:", "mcpServers:", "hooks:")) for s in header)
    rules = (CHECK["REFS"] / "reader.md").read_text(encoding="utf-8")
    assert 'fork_turns="none"' in rules and 'clear-writing:reader' in rules
    assert "read-only sessions" in rules and "restricted network access" in rules
    assert "Do not probe or launch the helper" in rules
    assert "Both clients, before sending anything" in rules
    assert "real internal messages" in rules and '"scope":"internal"' in rules
    assert "Never substitute a fictional example" in rules and "chat history" in rules
    assert "real internal messages" in agent and "real internal messages" in CHECK["SKILL"].read_text()
    assert "Use only public or fictional" not in rules
    for doc, phrase in (("README.md", "real internal messages"), ("README.ru.md", "реальные рабочие сообщения")):
        assert phrase in (ROOT / doc).read_text()
    neutral = rules.split("## Neutral task")[1].lower()
    helper = (CHECK["SKILL"].parent / "scripts/reader.py").read_text().lower()
    for task in (agent.lower(), neutral, helper):
        assert "numeric label is not a quantity" in task and "full requested quantity" in task
        assert "inside or outside the total" in task and "who may use it" in task
    for clue in ("identifier", "reserve", "order number", "stock", "allocation"):
        assert clue not in neutral and clue not in agent.lower() and clue not in helper, "Reader receives an answer hint"


def test_release():
    original = Path.read_text
    for target in [CHECK["SKILL"], CHECK["SKILL"].parent / "scripts/reader.py", ROOT / "agents/reader.md", *CHECK["REFS"].glob("*.md"), *CHECK["MANIFESTS"]]:
        def read(p, *args, **kwargs):
            data = original(p, *args, **kwargs)
            return data.replace(CURRENT, "0.0.0-bad") if p == target else data
        with patch.object(Path, "read_text", read):
            expect_failure(CHECK["check_release"], f"Stale release accepted in {target.name}")


if __name__ == "__main__":
    for check in (test_reader_contract, test_catalog_numbers, test_release):
        check()
        print("PASS", check.__name__)
