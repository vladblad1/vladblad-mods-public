#!/usr/bin/env python3
"""Тесты read-repeat-guard.py на временной папке состояния."""
import json, os, subprocess, sys, tempfile, time
HOOK = os.path.join(os.path.dirname(__file__), "..", "read-repeat-guard.py")
tmp = tempfile.mkdtemp()
env = dict(os.environ, READ_GUARD_STATE=os.path.join(tmp, "state"))
f = os.path.join(tmp, "a.md"); open(f, "w").write("x")

def run(mode, **kw):
    d = {"session_id": "s1", "tool_name": "Read", "tool_input": {"file_path": f}}
    d.update(kw)
    return subprocess.run([sys.executable, HOOK, mode], input=json.dumps(d), env=env,
                          capture_output=True, text=True, encoding="utf-8").returncode

checks = []
checks.append(("первое чтение проходит", run("pre"), 0))
run("post")
checks.append(("повтор того же куска — отказ", run("pre"), 2))
checks.append(("другой кусок проходит", run("pre", tool_input={"file_path": f, "offset": 10}), 0))
checks.append(("сабагент читает свободно", run("pre", agent_id="ag1"), 0))
checks.append(("другая сессия читает свободно", run("pre", session_id="s2"), 0))
time.sleep(0.05); open(f, "w").write("y"); os.utime(f, (time.time() + 5, time.time() + 5))
checks.append(("файл изменился — проходит", run("pre"), 0))
run("post")
run("compact", hook_event_name="PreCompact")
checks.append(("после сжатия — проходит", run("pre"), 0))
st=os.path.join(tmp,"state","s1.json"); run("post"); d=json.load(open(st))
for k in d: d[k]-=3600
json.dump(d,open(st,"w"))
checks.append(("чтение старше получаса — проходит", run("pre"), 0))
checks.append(("несуществующий файл не трогаем", run("pre", tool_input={"file_path": "/nope"}), 0))
bad = [c for c in checks if c[1] != c[2]]
for name, got, want in bad:
    print(f"ПРОВАЛ: {name} → {got}, ждал {want}")
print(f"{len(checks) - len(bad)} из {len(checks)}")
sys.exit(1 if bad else 0)
