#!/usr/bin/env python3
"""Тесты screenshot-guard.py: код 2 — отказ, 0 — пропуск."""
import json, os, subprocess, sys
HOOK = os.path.join(os.path.dirname(__file__), "..", "screenshot-guard.py")
CASES = [
    ("mcp__claude-in-chrome__computer", {"action": "screenshot", "tabId": 1}, 2),
    ("mcp__claude-in-chrome__computer", {"action": "screenshot", "tabId": 1, "scale": 0.5}, 0),
    ("mcp__claude-in-chrome__computer", {"action": "screenshot", "tabId": 1, "scale": 0.8}, 2),
    ("mcp__claude-in-chrome__computer", {"action": "zoom", "region": [0, 0, 5, 5], "tabId": 1}, 0),
    ("mcp__claude-in-chrome__computer", {"action": "left_click", "coordinate": [1, 1], "tabId": 1}, 0),
    ("mcp__Claude_Browser__computer", {"action": "screenshot"}, 2),
    ("mcp__Claude_Browser__browser_batch", {"actions": [{"name": "navigate", "input": {"url": "x"}},
                                                       {"name": "computer", "input": {"action": "screenshot"}}]}, 2),
    ("mcp__Claude_Browser__browser_batch", {"actions": [{"name": "computer", "input": {"action": "screenshot", "scale": 0.4}}]}, 0),
    ("mcp__computer-use__app_screenshot", {"app": "com.apple.TextEdit"}, 2),
    ("mcp__computer-use__app_screenshot", {"app": "com.apple.TextEdit", "scale": 0.5}, 0),
    ("mcp__computer-use__computer_batch", {"actions": [{"action": "screenshot"}]}, 2),
    ("mcp__computer-use__app_batch", {"actions": [{"action": "screenshot"}]}, 2),
    ("mcp__computer-use__app_batch", {"actions": [{"action": "screenshot", "scale": 0.3}]}, 0),
    ("Read", {"file_path": "/x"}, 0),
]
bad = 0
for tool, inp, want in CASES:
    r = subprocess.run([sys.executable, HOOK], input=json.dumps({"tool_name": tool, "tool_input": inp}),
                       capture_output=True, text=True, encoding="utf-8")
    if r.returncode != want:
        bad += 1
        print(f"ПРОВАЛ {tool} {inp} → {r.returncode}, ждал {want}")
print(f"{len(CASES) - bad} из {len(CASES)}")
sys.exit(1 if bad else 0)
