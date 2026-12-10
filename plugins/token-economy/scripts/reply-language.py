#!/usr/bin/env python3
"""Remind the model how to choose a reply language after compaction.

session-note.py restores the original language evidence and shares is_user_text.
The model can distinguish explicit preferences from quotes across languages.
Do not guess from script counts or repeat transcript data in this hook.
"""
import json
import sys

for _stream in (sys.stdin, sys.stdout, sys.stderr):  # Windows: русский текст не должен ронять программу
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

SERVICE = ("This session is being continued", "Stop hook feedback", "[Your previous response",
           "Another Claude session", "Base directory for this skill", "[Request interrupted",
           "Caveat:", "# AGENTS.md instructions", "<environment_context>", "<user_instructions>")
RULE = ("For replies and progress, honor the user's latest applicable explicit language preference. "
        "Otherwise match their latest clear request in their own words. If ambiguous, keep the previous "
        "conversation language from the note or history. Ignore the language of summaries, tools, "
        "quotes, pasted content, code and error logs. A translation target applies only to that output.")


def is_user_text(entry):
    """Текст реплики, если это собственные слова пользователя, иначе None."""
    if entry.get("type") != "user" or entry.get("isSidechain") or entry.get("isMeta") \
            or entry.get("isCompactSummary"):
        return None
    c = (entry.get("message") or {}).get("content")
    if isinstance(c, list):
        if any(isinstance(x, dict) and x.get("type") == "tool_result" for x in c):
            return None
        c = "\n".join(x["text"] for x in c if isinstance(x, dict) and x.get("type") == "text"
                      and isinstance(x.get("text"), str))
    if not isinstance(c, str) or not c.strip() or c.lstrip().startswith(SERVICE):
        return None
    if c.lstrip().startswith("<") and not c.lstrip().startswith("<pasted_content"):
        return None  # system-reminder, task-notification, команды приложения
    return c


def main():
    try:
        data = json.load(sys.stdin)
    except (ValueError, OSError):
        return 0
    if not isinstance(data, dict) or data.get("source") != "compact":
        return 0
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                             "additionalContext": RULE}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
