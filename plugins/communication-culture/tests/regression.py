"""Regression checks for both catalogs and the reader contract. Offline only."""
import re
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


def test_catalogs():
    CHECK["check_catalogs"]()
    # Change one catalog at a time, keeping the other client valid.
    for folder in (".agents/plugins", ".claude-plugin"):
        catalog = REPO / folder / "marketplace.json"
        stale = "0.0.0" if CURRENT != "0.0.0" else "0.0.1"
        wrong = "./plugins/other"
        if folder == ".agents/plugins":
            wrong = {"source": "local", "path": wrong}
        for problem, change in (
            ("stale version", lambda items, entry: entry.update(version=stale)),
            ("missing plugin", lambda items, entry: items.remove(entry)),
            ("duplicate plugin", lambda items, entry: items.append(entry.copy())),
            ("renamed duplicate", lambda items, entry: items.append(dict(entry, name="duplicate"))),
            ("retired plugin", lambda items, entry: items.append(dict(entry, name="clear-writing", source=wrong))),
            ("wrong source", lambda items, entry: entry.update(source=wrong)),
        ):
            def read(path):
                value = CHECK["read_json"](path)
                if path == catalog:
                    items = value["plugins"]
                    change(items, next(e for e in items if e["name"] == CHECK["NAME"]))
                return value
            with patch.dict(CHECK["check_catalogs"].__globals__, read_json=read):
                expect_failure(CHECK["check_catalogs"], f"{folder} accepted {problem}")

    for aliases in ({}, {"clear-writing": "other"}):
        def read(path):
            value = CHECK["read_json"](path)
            if path == REPO / ".claude-plugin/marketplace.json":
                value["renames"] = aliases
            return value
        with patch.dict(CHECK["check_catalogs"].__globals__, read_json=read):
            expect_failure(CHECK["check_catalogs"], "Claude accepted an invalid rename")


def test_reader_contract():
    agent = (ROOT / "agents/reader.md").read_text(encoding="utf-8")
    header = agent.split("---", 2)[1].splitlines()
    assert [s for s in header if s.startswith("tools:")] == ["tools: ToolSearch"], "Invalid Claude tool allowlist"
    assert "omitClaudeMd: true" in header
    assert "effort: medium" in header
    assert "Two adjacent amounts do not establish inclusion" in agent
    assert "who can use how much" in agent
    assert "two separate evidence lines" in agent
    assert "link or path" in (CHECK["REFS"] / "handoff.md").read_text(encoding="utf-8")
    assert "link placeholder" in (CHECK["REFS"] / "handoff.md").read_text(encoding="utf-8")
    assert "membership" in agent.lower() and "eligibility" in agent.lower()
    assert "for someone else" in agent
    assert "same location" in agent and "not evidence of inclusion" in agent
    assert "из них" in agent and "сколько доступно" in agent
    assert not any(s.startswith(("maxTurns:", "skills:", "mcpServers:", "hooks:")) for s in header)
    rules = (CHECK["REFS"] / "reader.md").read_text(encoding="utf-8")
    assert 'fork_turns="none"' in rules and 'communication-culture:reader' in rules
    assert "read-only sessions" in rules and "restricted network access" in rules
    assert "Do not probe or launch the helper" in rules
    assert "Both clients, before sending anything" in rules
    assert "real internal messages" in rules and '"scope":"internal"' in rules
    assert "Never substitute a fictional example" in rules and "chat history" in rules
    assert "real internal messages" in agent and "real internal messages" in CHECK["SKILL"].read_text(encoding="utf-8")
    assert "Use only public or fictional" not in rules
    for doc, phrase in (("README.md", "real internal messages"), ("README.ru.md", "реальные рабочие сообщения")):
        assert phrase in (ROOT / doc).read_text(encoding="utf-8")
    neutral = rules.split("## Neutral task")[1].lower()
    helper = (CHECK["SKILL"].parent / "scripts/reader.py").read_text(encoding="utf-8").lower()
    for task in (agent.lower(), neutral, helper):
        assert "who needs to respond" in task and "who expects progress or a result" in task
        assert "never infer agreement from silence" in task
        assert "numeric label is not a quantity" in task and "full requested quantity" in task
        assert "inside or outside the total" in task and "who may use it" in task
    for clue in ("identifier", "reserve", "order number", "stock", "allocation"):
        assert clue not in neutral and clue not in agent.lower() and clue not in helper, "Reader receives an answer hint"


def test_reply_rules():
    skill = CHECK["SKILL"].read_text(encoding="utf-8")
    assert "reply.md" in skill and "не понял" in skill.split("---", 2)[1], "Chat reply rules are unreachable"
    rules = (CHECK["REFS"] / "reply.md").read_text(encoding="utf-8")
    assert "For draft clarifications alone, skip it" in skill
    assert "Name the decision and what each answer changes" in skill
    assert "one sentence the exact point" in rules and "restart with a concrete example" in rules
    assert "only when asked for sample wording" in rules and "reply-examples.md" in rules
    assert "Fictional examples" not in rules and "reply-examples.md" not in skill
    assert "Fictional examples" in (CHECK["REFS"] / "reply-examples.md").read_text(encoding="utf-8")
    for phrase in ("First and last line", "Length follows the reader's decisions", "Position in long work",
                   "Questions stand alone", "After a second time", "Never hide a failure", "show every item"):
        assert phrase in rules, f"Missing chat reply rule: {phrase}"


def test_communication_rules():
    skill = CHECK["SKILL"].read_text(encoding="utf-8")
    rules = (CHECK["REFS"] / "communication.md").read_text(encoding="utf-8")
    handoff = (CHECK["REFS"] / "handoff.md").read_text(encoding="utf-8")
    assert re.search(r"(?im)^- .*(?:work|team|recipient|handoff|request).*communication\.md", skill), (
        "The work communication guide needs a route from the shared skill")

    # Look for related concepts within one instruction, allowing edits and reflow.
    def require(text, rule, *concepts):
        blocks = re.split(r"\n(?:\s*\n|(?=- |\d+\. ))", text.casefold().replace("**", ""))
        assert any(all(re.search(term, block) for term in concepts) for block in blocks), rule

    require(rules, "Individual acknowledgments", r"(each|every) (recipient|person|addressee)",
            "explicit|direct", "reply|respond|response|acknowledg|confirm")
    require(rules, "Silence cannot establish agreement", r"silence [^.]*\b(no|not|never|cannot)\b")
    require(rules, "Identify the intended audience", "group", "name|address|tag|mention", "response|reply|answer")
    require(rules, "Receipt alone is not acceptance", "receipt|seen", "not|never", "accept|responsib")
    require(rules, "Questions need an answer or return time", "question", "answer|respond", "when|time",
            "open|pending|unanswered")
    require(rules, "Only attributable votes on the specified proposal count", "reaction|emoji",
            "attribut|identif|whose", "(exact|same|specific) (proposal|decision)", "approv|permit")
    require(rules, "A changed proposal needs fresh votes", r"(never|not|cannot) [^.]*(vote|reaction)[^.]*(chang|revis)")
    require(rules, "Taking the task leaves work open", "accept", "next (update|report)", "open|pending",
            "result|outcome", "notif|inform")
    require(rules, "A handoff is actionable without extra context", "material|record", "remaining|outstanding",
            "timing|deadline", "verify|check", "handoff")
    require(rules, "The sender remains accountable until acceptance", "sender", "until", "accept", "responsib")
    require(rules, "Report progress without waiting for a reminder", "initiator", "partner",
            "proactive|without (waiting|a reminder)", "update|progress")
    require(rules, "Warn about delays and give promised updates even without news", "warn|alert",
            "delay", "promised|agreed", "nothing changed|no (news|change)")
    require(rules, "Completion and notifications are separate", "initiator", "partner", "informed|notifi",
            "distinguish|separate", "done|complete")
    require(rules, "No autonomous sending, monitoring or scheduling", "does not|never|cannot", "send",
            "monitor", "schedul")
    require(rules, "No invented notifications", r"\b(never|cannot|not)\b[^.]*notif[^.]*(evidence|proof)")
    require(handoff, "Specify the next action and completion criterion", "next (step|action)",
            "done|complete|finish")
    require(handoff, "No inferred acceptance or delivery", "never|not|cannot", "accept", "sent|deliver")
    require(skill, "Drafting must not transmit or edit", "never|not", "send", "access", "edit|original")


def test_conditional_guides():
    skill = CHECK["SKILL"].read_text(encoding="utf-8")
    routes = {
        "handoff": ("handoffs", ["one question", "same answer", "short draft", "exact deadline", "link placeholder", "who takes over"]),
        "purchase": ("purchase requests", ["what the item must do", "constraints", "alternatives", "prices are unknown", "commitment to investigate"]),
        "stock": ("stock", ["includes the reserve", "how much this request may use", "same location", "ask", "unconditional purchase or shipment"]),
    }
    assert "including purchase requests → decision.md" in skill
    assert "Skip both for a purchase mentioned in passing" in skill
    assert "what the item must do" not in (CHECK["REFS"] / "decision.md").read_text(encoding="utf-8")
    for name, (trigger, details) in routes.items():
        route = f"{trigger} → {name}.md"
        assert route in skill, f"Missing route {route}"
        content = (CHECK["REFS"] / f"{name}.md").read_text(encoding="utf-8")
        for phrase in details:
            assert phrase in content, f"{name} lost {phrase}"
    for phrase in ("same location", "includes the reserve", "link placeholder", "commitment to investigate"):
        assert phrase not in skill, f"Unexpected unconditional detail: {phrase}"
    for phrase in ("even in drafts", "every matching guide", "Never ask about facts already given",
                   "tentative date", "before answering", "even when facts are missing"):
        assert phrase in skill, f"Shared rule missing: {phrase}"
    version_guide = (CHECK["REFS"] / "version.md").read_text(encoding="utf-8")
    assert "out of " + str(len(CHECK["RESOURCES"])) in version_guide
    for name in CHECK["RESOURCES"]:
        assert f"{name}.md" in version_guide, f"{name} missing from version check"


def test_language_examples():
    skill = CHECK["SKILL"].read_text(encoding="utf-8")
    assert "For availability alone, skip decision.md" in skill
    for lang in ("ru", "en"):
        guide = (CHECK["REFS"] / f"{lang}.md").read_text(encoding="utf-8")
        examples = f"{lang}-examples.md"
        assert examples not in skill and "Fictional examples" not in guide
        assert f"{examples} only for requested examples" in guide
        assert "Keep all branches" in guide and "error messages" in guide
        content = (CHECK["REFS"] / examples).read_text(encoding="utf-8")
        assert "Fictional examples" in content and content.count("→") == 2
        assert ("Нет связи" if lang == "ru" else "Offline") in content


def test_release():
    CHECK["check_release"]()
    original = Path.read_text
    for target in [CHECK["SKILL"], CHECK["SKILL"].parent / "scripts/reader.py", ROOT / "agents/reader.md", *CHECK["REFS"].glob("*.md"), *CHECK["MANIFESTS"]]:
        def read(p, *args, **kwargs):
            data = original(p, *args, **kwargs)
            return data.replace(CURRENT, "0.0.0-bad") if p == target else data
        with patch.object(Path, "read_text", read):
            expect_failure(CHECK["check_release"], f"Stale release accepted in {target.name}")


if __name__ == "__main__":
    for check in (test_conditional_guides, test_language_examples, test_reader_contract, test_reply_rules,
                  test_communication_rules, test_catalogs, test_release):
        check()
        print("PASS", check.__name__)
