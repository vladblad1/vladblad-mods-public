#!/usr/bin/env python3
"""Переходник: запускает программы мода token-economy из Codex.

Codex зовёт программы-проверки почти так же, как Claude Code, но называет инструменты
иначе (exec_command вместо Bash) и пишет запись разговора в своём формате. Переходник:
  1. переводит вызов Codex в вид Claude: exec_command/shell → Bash, `cat <файл>` → ещё и Read;
  2. пропускает только вызовы, подходящие под маску (--matcher, как в Claude);
  3. переводит запись разговора Codex в формат Claude во временный файл
     (нужно заметке сессии и языку ответа);
  4. запускает программу из ../scripts и переводит ответ обратно:
     код 2 у PreToolUse → отказ Codex; additionalContext и systemMessage — как есть.
Сбой самого переходника никогда ничего не запрещает — только systemMessage.

    python3 codex-hook.py --event PreToolUse --matcher Bash --script loop-guard.py
    python3 codex-hook.py --event PreCompact --script read-repeat-guard.py compact
"""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

for _stream in (sys.stdin, sys.stdout, sys.stderr):  # Windows: русский текст не должен ронять программу
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
# Маски Claude по программе: в команде их нет, чтобы скобки и | не ломала оболочка Windows
MATCHERS = {
    "read-repeat-guard.py": "^Read$",
    "loop-guard.py": "^Bash$",
    "screenshot-guard.py": "mcp__.*__(computer|browser_batch|app_screenshot|computer_batch|app_batch)",
}
TOOL_EVENTS = {"PreToolUse", "PostToolUse"}


JS_STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'')


def js_literal(text):
    """Строка JS в кавычках → её значение; непонятное — None."""
    body = text[1:-1]
    if text[0] == "'":
        body = re.sub(r'(?<!\\)"', '\\"', body.replace("\\'", "'"))
    try:
        return json.loads('"' + body + '"')
    except ValueError:
        return None


def js_exec_calls(code):
    """Найти в JS вызовы exec_command({...}) и достать поля cmd и workdir.
    Комментарии убираются; поле, собранное склейкой или шаблоном, не берётся — вызов пропускается."""
    code = re.sub(r"/\*.*?\*/", " ", code, flags=re.S)
    code = re.sub(r"(?m)^\s*//.*$", " ", code)
    out = []
    for match in re.finditer(r"exec_command\s*\(\s*\{", code):
        i, depth, body = match.end(), 1, []
        while i < len(code) and depth:
            string = JS_STRING.match(code, i)
            if string:
                body.append(string.group(0)); i = string.end(); continue
            ch = code[i]
            depth += ch == "{"
            depth -= ch == "}"
            if depth:
                body.append(ch)
            i += 1
        text, fields = "".join(body), {}
        for key in ("cmd", "workdir"):
            m = re.search(r'(?:^|[,{\s])["\']?' + key + r'["\']?\s*:\s*', text)
            if not m:
                continue
            value = JS_STRING.match(text, m.end())
            if not value or re.match(r"\s*[+`]", text[value.end():]):
                fields = {}
                break
            literal = js_literal(value.group(0))
            if literal is None:
                fields = {}
                break
            fields[key] = literal
        if fields:
            out.append(fields)
    return out


def normalize_calls(name, data):
    """Вызов Codex → список вызовов в виде Claude (tool_name, tool_input)."""
    short = (name or "").rsplit(".", 1)[-1]
    if short == "exec":  # Codex в режиме кода: команды терминала внутри JS — tools.exec_command({cmd: "..."})
        code = data if isinstance(data, str) else str((data or {}).get("input", data))
        calls = []
        for fields in js_exec_calls(code):
            if "cmd" in fields:
                calls += normalize_calls("exec_command", fields)
        return calls or [(name, data if isinstance(data, dict) else {"input": data})]
    if short in {"exec_command", "shell", "shell_command", "Bash"}:
        if not isinstance(data, dict):
            data = {"command": str(data)}
        command = data.get("cmd", data.get("command", ""))
        if isinstance(command, list):
            command = shlex.join(str(c) for c in command)
        calls = [("Bash", {**data, "command": command})]
        try:
            words = shlex.split(command)
        except ValueError:
            words = []
        # Only a plain, single-file cat is equivalent to Read. A match on
        # one operand must not suppress other files or a numbered listing.
        if (len(words) == 2 and words[0] == "cat" and not words[1].startswith("-")
                and not re.search(r"[\n\r]", command.strip())
                and not re.search(r"[$`|;&<>*?\n]", words[1])):
            where = {"workdir": data["workdir"]} if data.get("workdir") else {}
            calls.append(("Read", {"file_path": words[1], **where}))
        return calls
    return [(name or "", data if isinstance(data, dict) else {"input": data})]


def convert_transcript(source, directory):
    """Запись разговора Codex → копия в формате Claude; уже Claude — как есть."""
    if not source or not Path(source).is_file():
        return ""
    records = []
    for line in Path(source).read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("type") in {"user", "assistant"} and "message" in row:
            records.append(row)
            continue
        if row.get("type") != "response_item":
            continue
        item = row.get("payload") or {}
        kind, stamp = item.get("type"), row.get("timestamp")
        if kind == "message" and item.get("role") in {"user", "assistant"}:
            role = item["role"]
            text = "\n".join(c.get("text", "") for c in item.get("content", [])
                             if c.get("type") in {"input_text", "output_text", "text"})
            content = text if role == "user" else [{"type": "text", "text": text}]
            records.append({"type": role, "timestamp": stamp, "message": {"role": role, "content": content}})
        elif kind in {"function_call", "custom_tool_call"}:
            data = item.get("arguments", item.get("input", {}))
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except ValueError:
                    pass
            uses = [{"type": "tool_use", "id": item.get("call_id", ""), "name": n, "input": i}
                    for n, i in normalize_calls(item.get("name", ""), data)]
            records.append({"type": "assistant", "timestamp": stamp, "message": {"role": "assistant", "content": uses}})
        elif kind in {"function_call_output", "custom_tool_call_output"}:
            out = item.get("output", "")
            records.append({"type": "user", "timestamp": stamp, "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": item.get("call_id", ""), "content": out}]}})
    if not records:
        return ""
    target = Path(directory) / "transcript.jsonl"
    target.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    return str(target)


def deny(reason):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def absolute(call, cwd):
    """Относительный путь чтения — от папки команды (workdir), она — от папки сессии."""
    name, data = call
    if name != "Read" or not isinstance(data, dict) or not data.get("file_path"):
        return call
    data = dict(data)
    base = Path(cwd or os.getcwd()) / os.path.expanduser(data.pop("workdir", "") or "")
    data["file_path"] = str(base / os.path.expanduser(data["file_path"]))
    return name, data


def run(args, payload):
    event = payload.get("hook_event_name") or args.event
    payload["hook_event_name"] = event
    if event in TOOL_EVENTS:
        calls = normalize_calls(payload.get("tool_name"), payload.get("tool_input") or {})
        matcher = args.matcher or MATCHERS.get(args.script, "")
        if matcher:
            calls = [c for c in calls if re.search(matcher, c[0])]
        if not calls:
            return {}
        calls = [absolute(c, payload.get("cwd")) for c in calls]
    else:
        calls = [None]
    script = SCRIPTS / args.script
    env = dict(os.environ, AGENTS_HARNESS="codex", PYTHONDONTWRITEBYTECODE="1")
    if args.notes:
        env["SESSION_NOTES_DIR"] = args.notes
    elif args.script == "session-note.py" and not env.get("SESSION_NOTES_DIR"):
        # Preserve an existing notes folder when switching from the legacy installer.
        settings = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"
        try:
            folder = json.loads(settings.read_text(encoding="utf-8"))["env"]["SESSION_NOTES_DIR"]
            if isinstance(folder, str) and folder:
                env["SESSION_NOTES_DIR"] = folder
        except (OSError, ValueError, TypeError, KeyError):
            pass
    messages, context = [], []
    with tempfile.TemporaryDirectory(prefix="token-economy-") as directory:
        # Only session notes read conversation history.
        transcript = (convert_transcript(payload.get("transcript_path"), directory)
                      if args.script == "session-note.py" else "")
        for call in calls:
            data = dict(payload, transcript_path=transcript)
            if call:
                data["tool_name"], data["tool_input"] = call
            proc = subprocess.run([sys.executable, str(script), *args.args], input=json.dumps(data, ensure_ascii=False),
                                  capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=args.timeout, env=env,
                                  cwd=payload.get("cwd") or None)
            if proc.returncode == 2 and event == "PreToolUse":
                return deny(proc.stderr.strip() or "Blocked by token-economy")
            if proc.returncode not in (0, 2):
                messages.append(f"token-economy/{args.script}: exit code {proc.returncode}: {proc.stderr.strip()[:500]}")
                continue
            try:
                parsed = json.loads(proc.stdout) if proc.stdout.strip() else {}
            except ValueError:
                context.append(proc.stdout.strip())
                continue
            specific = parsed.get("hookSpecificOutput") or {}
            if specific.get("permissionDecision") == "deny":
                return deny(specific.get("permissionDecisionReason", ""))
            if specific.get("additionalContext"):
                context.append(specific["additionalContext"])
            if parsed.get("systemMessage"):
                messages.append(parsed["systemMessage"])
    output = {}
    if messages:
        output["systemMessage"] = "\n".join(messages)
    if context:
        output["hookSpecificOutput"] = {"hookEventName": event, "additionalContext": "\n".join(context)}
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event", required=True)
    parser.add_argument("--matcher", default="")
    parser.add_argument("--timeout", type=float, default=9)
    parser.add_argument("--notes", default="", help="папка заметок сессии, если не по умолчанию")
    parser.add_argument("--script", required=True)
    parser.add_argument("args", nargs="*")
    args = parser.parse_args()
    try:
        payload = json.load(sys.stdin)
        output = run(args, payload if isinstance(payload, dict) else {})
    except Exception as error:  # переходник не должен мешать работе
        output = {"systemMessage": f"token-economy: Codex adapter error: {error}"}
    if output:
        print(json.dumps(output, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
