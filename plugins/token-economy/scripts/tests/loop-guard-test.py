#!/usr/bin/env python3
"""Тесты loop-guard.py. Запуск: python3 scripts/tests/loop-guard-test.py"""
import json
from pathlib import Path
import subprocess
import sys

HOOK = Path(__file__).resolve().parent.parent / "loop-guard.py"

DENY = [
    'cd $R; until rsync --partial --timeout=60 -e "$K" image.tar release.tar frappe@h:$stage/; do sleep 15; done',
    "while true; do curl -s http://x; sleep 5; done",
    "while :; do date; sleep 1; done",
    "while ! ssh h true; do sleep 10; done",
    "until [ -f /tmp/done ]; do sleep 5; done",
    "while sleep 30; do ps aux | grep rsync; done",
    "python3 - <<'PY'\nprint(1)\nPY\nuntil [ -f x ]; do sleep 1; done",
    "bash <<'EOF'\nuntil false; do sleep 1; done\nEOF",
    "timeout 10s ssh h true; until rsync a h:$s/; do sleep 15; done",
    'echo "$SECONDS"; until rsync a h:$s/; do sleep 15; done',
    "cat <<<note\nuntil rsync a h:$s/; do sleep 15; done",
    "cat <<'END-TEXT'\nx\nEND\nuntil rsync a h:$s/; do sleep 15; done\nEND-TEXT\nuntil rsync a h:$s/; do sleep 15; done",
]
ALLOW = [
    'n=0; until rsync a h:/x/; do n=$((n+1)); [ $n -ge 20 ] && exit 1; sleep 15; done',
    "timeout 2h bash -c 'until [ -f /tmp/done ]; do sleep 5; done'",
    "until [ -f x ] || [ $SECONDS -gt 600 ]; do sleep 5; done",
    "for i in 1 2 3; do echo $i; done",
    "while read -r line; do echo $line; done < file",
    "while [ $i -lt 5 ]; do i=$((i+1)); done",
    "git status && ls",
    'grep -n "until" docs/server.md',
    "for i in $(seq 1 10); do curl x && break; sleep 5; done",
    "python3 - <<'PY'\nold='until [ -f x ]; do sleep 15; done'\nPY",
    "cat > f.md <<EOF\nwhile true; do x; done\nEOF",
    "rg -n 'until .* do' docs/server.md",
    "timeout -k 5 2h sh -c 'while true; do x; sleep 1; done'",
    "until [ -f x ] || (( SECONDS > 600 )); do sleep 5; done",
]


def run(cmd, tool="Bash"):
    r = subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"tool_name": tool, "tool_input": {"command": cmd}}),
                       capture_output=True, text=True, encoding="utf-8")
    return r.returncode


def main():
    failed = 0
    for cmd in DENY:
        if run(cmd) != 2:
            failed += 1
            print("FAIL should deny:", cmd)
    for cmd in ALLOW:
        if run(cmd) != 0:
            failed += 1
            print("FAIL should allow:", cmd)
    if run(DENY[0], tool="Monitor") != 0:
        failed += 1
        print("FAIL other tools pass")
    print("all ok" if not failed else f"{failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
