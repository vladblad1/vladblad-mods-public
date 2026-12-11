#!/usr/bin/env python3
"""Переходник: проверка Claude под Codex (мод «Claude ↔ Codex Mirror», стадия Б).

Codex зовёт запускатель из папки состояния, запускатель — эту программу:
`--event E --timeout N --cmd64 <проверка Claude в base64> [--matcher64 <матчер в base64>]`,
на входе JSON события Codex. Переходник переводит вход Codex (apply_patch, exec_command,
транскрипт) в вид Claude, фильтрует по матчеру Claude, запускает проверку через bash
(Мак — /bin/bash, Windows — bash.exe из Git for Windows) и переводит ответ обратно.
Срок проверки соблюдается: по таймауту дерево процессов убивается (Мак — `killpg`; Windows — задание
Windows (Job Object), куда bash попадает до первой команды; без задания — `taskkill /T`).
Сбой переходника не роняет сессию Codex: строка в systemMessage и выход 0.

Политика — необязательный файл `adapter_policy` из настроек мода. Из него берутся функции
(какой нет — работает заглушка):
- `actor_id(payload)` — кто действует; заглушка: `session_id`;
- `requires_live_tool_state(root, event, command)` — сбой проверки = запрет; заглушка: нет;
- `plan_hook(root, payload, event, command, matcher)` → (`run` | `skip` | `baseline-only`, команда, матчер);
- `resolve_scope(root, payload)` — особая область сессии; заглушка: None;
- `health_context(root, payload, event, normalize)` — зовётся, только если область задана;
- `event_run(root, payload, event, command, matcher)` — защита от повтора одного события;
- `before_run(context)` (в context есть `remaining` — секунды до срока) → {"env": {имя: значение или None}, "deny": причина, "missing_transcript": строка}.
Без политики проверки Claude просто выполняются. Сломанная политика — строка в systemMessage
с путём файла, и проверки идут на заглушках.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time

STARTED = time.monotonic()  # срок Codex идёт с запуска: git, политика и подготовка входят в него

try:  # Windows: русский текст не должен ронять программу
    sys.stdout.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

sys.path.insert(0, str(Path(__file__).resolve().parent))
from codex_mirror import platform, settings  # noqa: E402

WINDOWS = os.name == "nt"
NO_BASH_MARK = "no-bash.mark"
NO_BASH_TEXT = ("зеркало Claude ↔ Codex: не нашёл bash — поставьте Git for Windows (git-scm.com), "
                "без него проверки Claude в Codex не работают")
SESSION_END_LIMIT = 2.5  # Codex закрывается быстро: проверка конца сессии не дольше
KILL_WAIT = 2
DEFAULT_TIMEOUT = 600

ACTIVE_PROCESS = None

# Сторож проверки — отдельный процесс в своей группе. Переходник держит его вход открытым;
# конец входа без слова `done` значит, что Codex убил запускатель, и сторож гасит проверку с детьми.
WATCH_CODE = """
import os, signal, subprocess, sys
pid = int(sys.argv[1])
if sys.stdin.buffer.read():
    sys.exit(0)
if os.name == "nt":
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, timeout=30)
else:
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        pass
"""


class Stubs:
    """Поведение без политики: проверки Claude выполняются как есть."""

    @staticmethod
    def actor_id(payload):
        return payload.get("session_id")

    @staticmethod
    def requires_live_tool_state(root, event, command):
        return False

    @staticmethod
    def plan_hook(root, payload, event, command, matcher):
        return "run", command, matcher

    @staticmethod
    def resolve_scope(root, payload):
        return None

    @staticmethod
    @contextmanager
    def event_run(root, payload, event, command, matcher):
        yield None


POLICY_NAMES = ("actor_id", "requires_live_tool_state", "plan_hook", "resolve_scope", "health_context",
                "event_run", "before_run")


def load_policy():
    """Функции политики поверх заглушек и строка о сбое (или None)."""
    policy = {name: getattr(Stubs, name) for name in POLICY_NAMES if hasattr(Stubs, name)}
    path = settings.load(platform.config_dir()).adapter_policy
    if path is None:
        return policy, None
    try:
        spec = importlib.util.spec_from_file_location("codex_mirror_adapter_policy", path)
        if spec is None or spec.loader is None:
            raise ImportError("не модуль Python")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except BaseException as error:  # noqa: BLE001 — сломанная политика не должна ронять сессию Codex
        return policy, f"зеркало Claude ↔ Codex: политика {path} не загрузилась ({error!r}); проверки идут без неё"
    for name in POLICY_NAMES:
        if callable(getattr(module, name, None)):
            policy[name] = getattr(module, name)
    return policy, None


POLICY: dict = {}


def find_bash():
    """bash для проверок Claude или None. `CODEX_MIRROR_BASH` задан — только он."""
    custom = os.environ.get("CODEX_MIRROR_BASH")
    if custom:
        return custom if Path(custom).is_file() else None
    if not WINDOWS:
        return "/bin/bash" if Path("/bin/bash").is_file() else shutil.which("bash")
    git = git_on_path()
    if git is None:
        return None
    folder = git.resolve().parent  # Git for Windows: <Git>\cmd\git.exe, <Git>\bin\git.exe, <Git>\mingw64\bin\git.exe
    for candidate in (folder.parent / "bin" / "bash.exe", folder.parent.parent / "bin" / "bash.exe"):
        if candidate.is_file():
            return str(candidate)
    return None


def git_on_path():
    """git.exe из папок PATH, или None. Текущая папка и относительные строки PATH не смотрятся:
    `shutil.which` на Windows ищет сначала в текущей папке, и подложенный там git.exe тянул бы свой bash."""
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        folder = folder.strip().strip('"')
        if not folder or not Path(folder).is_absolute():
            continue
        candidate = Path(folder) / "git.exe"
        if candidate.is_file():
            return candidate
    return None


def no_bash_once():
    """Нет bash: одна строка за всё время, дальше тишина."""
    mark = platform.state_dir() / NO_BASH_MARK
    if mark.exists():
        return {}
    error = platform.write_atomic(mark, b"1\n")
    if error:
        platform.log(error)
    return {"systemMessage": NO_BASH_TEXT}


class JobBasicLimits(ctypes.Structure):
    """JOBOBJECT_BASIC_LIMIT_INFORMATION."""
    _fields_ = [("user_time", ctypes.c_int64), ("job_time", ctypes.c_int64), ("flags", ctypes.c_uint32),
                ("min_set", ctypes.c_size_t), ("max_set", ctypes.c_size_t), ("processes", ctypes.c_uint32),
                ("affinity", ctypes.c_size_t), ("priority", ctypes.c_uint32), ("scheduling", ctypes.c_uint32)]


class JobLimits(ctypes.Structure):
    """JOBOBJECT_EXTENDED_LIMIT_INFORMATION."""
    _fields_ = [("basic", JobBasicLimits), ("io", ctypes.c_uint64 * 6), ("process_memory", ctypes.c_size_t),
                ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]


class WindowsJob:
    """Задание Windows (Job Object) с KILL_ON_JOB_CLOSE: в нём bash и все его потомки, в том числе фоновые.

    `taskkill /T` их не находит: Git\\bin\\bash.exe — обёртка, дерево процессов MSYS для Windows рвётся.
    Ручка задания есть только у переходника: Codex убил запускатель — Windows закрывает ручку и гасит задание.
    """

    KILL_ON_CLOSE = 0x2000
    EXTENDED_LIMITS = 9
    ACCESS = 0x0001 | 0x0100 | 0x0800 | 0x1000  # завершить, квота (задание), пауза, запрос сведений
    SUSPENDED = 0x00000004

    def __init__(self):
        from ctypes import wintypes
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.ntdll = ctypes.WinDLL("ntdll")
        handle, boolean, dword = wintypes.HANDLE, wintypes.BOOL, wintypes.DWORD
        for name, result, args in (("CreateJobObjectW", handle, [ctypes.c_void_p, ctypes.c_void_p]),
                                   ("SetInformationJobObject", boolean, [handle, ctypes.c_int, ctypes.c_void_p, dword]),
                                   ("AssignProcessToJobObject", boolean, [handle, handle]),
                                   ("TerminateJobObject", boolean, [handle, ctypes.c_uint]),
                                   ("OpenProcess", handle, [dword, boolean, dword]),
                                   ("CloseHandle", boolean, [handle])):
            function = getattr(self.kernel, name)
            function.restype, function.argtypes = result, args
        self.ntdll.NtResumeProcess.restype, self.ntdll.NtResumeProcess.argtypes = ctypes.c_long, [handle]
        self.handle = self.kernel.CreateJobObjectW(None, None)
        if not self.handle:
            raise OSError("задание Windows не создано")
        if not self.set_flags(self.KILL_ON_CLOSE):
            self.kernel.CloseHandle(self.handle)
            raise OSError("задание Windows не настроено")

    def set_flags(self, flags):
        info = JobLimits()
        info.basic.flags = flags
        return bool(self.kernel.SetInformationJobObject(self.handle, self.EXTENDED_LIMITS, ctypes.byref(info),
                                                        ctypes.sizeof(info)))

    def adopt(self, pid):
        """Процесс запущен на паузе: в задание, потом пуск. Не вышло пуститься — OSError."""
        process = self.kernel.OpenProcess(self.ACCESS, False, pid)
        if not process:
            raise OSError("нет доступа к процессу проверки")
        try:
            joined = bool(self.kernel.AssignProcessToJobObject(self.handle, process))
            if self.ntdll.NtResumeProcess(process) != 0:
                raise OSError("проверка не запустилась после паузы")
        finally:
            self.kernel.CloseHandle(process)
        return joined

    def kill(self):
        self.kernel.TerminateJobObject(self.handle, 1)

    def release(self):
        """Проверка кончилась сама: её фоновые дети живут, как на Маке; ручку закрыть."""
        self.set_flags(0)
        self.kernel.CloseHandle(self.handle)


def start_check(bash, command, env, cwd):
    """bash для проверки: Мак — своя группа процессов; Windows — задание Windows, без него — `taskkill /T`."""
    if not WINDOWS:
        return subprocess.Popen([bash, "-c", command], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=env,
                                cwd=cwd, start_new_session=True), None
    try:
        job = WindowsJob()
    except (OSError, AttributeError, ValueError):
        job = None
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | (WindowsJob.SUSPENDED if job else 0)
    process = subprocess.Popen([bash, "-c", command], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=env,
                               cwd=cwd, creationflags=flags)
    if job is None:
        return process, None
    try:
        joined = job.adopt(process.pid)
    except BaseException:
        process.kill()
        job.release()
        raise
    if not joined:
        job.release()
        return process, None
    return process, job


def kill_tree(process, job=None):
    """Убить проверку вместе с детьми: группа процессов на Маке, задание или дерево на Windows."""
    if job is not None:
        job.kill()
    if process.poll() is not None:
        return
    try:
        if WINDOWS:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, timeout=10)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        process.kill()
    except OSError:
        pass


def budget(event, timeout):
    """Секунды на всю работу переходника: Codex обрывает запись по тому же сроку — на секунду короче."""
    seconds = max(1.0, float(DEFAULT_TIMEOUT if timeout is None else timeout) - 1)
    return min(seconds, SESSION_END_LIMIT) if event == "SessionEnd" else seconds


def start_watch(pid):
    """Сторож дерева проверки; None — сторожа нет, проверка всё равно идёт."""
    options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"start_new_session": True}
    try:
        return subprocess.Popen([sys.executable, "-I", "-S", "-c", WATCH_CODE, str(pid)], stdin=subprocess.PIPE,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
    except OSError:
        return None


def stop_watch(watch):
    """Проверка кончилась сама или убита переходником: сторожу — `done`, дерево не трогать."""
    if watch is None:
        return
    try:
        watch.stdin.write(b"done")
        watch.stdin.close()
        watch.wait(timeout=KILL_WAIT)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass


def stop_child(signum=None, frame=None):
    if ACTIVE_PROCESS is not None:
        kill_tree(ACTIVE_PROCESS)
    if signum is not None:
        raise TimeoutError("Переходник прерван; проверка остановлена")


class TranslationError(ValueError):
    pass


def patch_calls(patch):
    if not isinstance(patch, str) or not patch.startswith("*** Begin Patch"):
        raise TranslationError("Неизвестный формат apply_patch")
    result = []
    current = None
    for line in patch.splitlines():
        match = re.match(r"\*\*\* (Add|Update|Delete) File: (.+)$", line)
        if match:
            kind, path = match.groups()
            current = {"tool_name": "Write" if kind == "Add" else "Edit", "tool_input": {"file_path": path, "new_string": "", "old_string": "", "content": "", "operation": kind.lower()}}
            result.append(current)
        elif line.startswith("*** Move to: ") and current:
            result.append({"tool_name": "Write", "tool_input": {"file_path": line[len("*** Move to: "):], "content": "", "operation": "move"}})
        elif current and not line.startswith("***"):
            if line.startswith("+"):
                current["tool_input"]["new_string"] += line[1:] + "\n"
                current["tool_input"]["content"] += line[1:] + "\n"
            elif line.startswith("-"):
                current["tool_input"]["old_string"] += line[1:] + "\n"
    if not result:
        raise TranslationError("apply_patch не содержит распознаваемых файлов")
    return result


def normalize_calls(payload):
    name = payload.get("tool_name", "")
    short = name.rsplit(".", 1)[-1]
    data = payload.get("tool_input") or {}
    if short in {"exec"} or name in {"functions.exec"}:
        raise TranslationError("Составной JS-вызов не имеет подтверждённого покрытия вложенных хуков. Используйте отдельный поддержанный вызов; обход проверки запрещён.")
    if short in {"js", "js_repl"} or name == "mcp__cua_repl__js":
        # Браузер и экран Codex: код целиком идёт как скрипт страницы Claude, каждый адрес
        # из кода — как переход. Так их видят проверки браузера Claude; остальные — по своим матчерам.
        code = data.get("code", data.get("input", "")) if isinstance(data, dict) else str(data)
        code = code if isinstance(code, str) else json.dumps(code, ensure_ascii=False)
        prefix = name.rsplit("__", 1)[0] if name.startswith("mcp__") else "mcp__codex_js"
        # склейка строк `"https://www.youtube." + "com/"` проверяется как один адрес
        code += "\n" + re.sub(r"[\"'`]\s*\+\s*[\"'`]", "", code)
        calls = [{"tool_name": prefix + "__navigate", "tool_input": {"url": url}}
                 # адрес обрезается до вставки `${…}`: `https://www.youtube.com${path}` — это youtube.com
                 for url in re.findall(r"https?://[^\s\"'`)$]+", code)]
        calls.append({"tool_name": prefix + "__javascript_tool", "tool_input": {"action": "javascript_exec", "text": code}})
    elif short in {"apply_patch"}:
        patch = data if isinstance(data, str) else data.get("patch", data.get("input", data.get("command", "")))
        calls = patch_calls(patch)
    elif short in {"exec_command", "shell", "shell_command", "Bash"}:
        if not isinstance(data, dict):
            data = {"command": str(data)}
        command = data.get("cmd", data.get("command", ""))
        if isinstance(command, list):
            command = shlex.join(command)
        calls = [{"tool_name": "Bash", "tool_input": {**data, "command": command}}]
        # Прямой cat и перенаправление вывода: только однозначные литералы.
        try:
            words = shlex.split(command)
        except ValueError:
            words = []
        if words and words[0] == "cat" and all(not re.search(r"[$`|;&<>*?\n]", w) for w in words[1:]):
            calls += [{"tool_name": "Read", "tool_input": {"file_path": p}} for p in words[1:] if not p.startswith("-")]
        if words and any(w in words for w in [">", ">>"]):
            for index, word in enumerate(words[:-1]):
                if word in {">", ">>"} and not re.search(r"[$`|;&<>*?]", words[index + 1]):
                    calls.append({"tool_name": "Write", "tool_input": {"file_path": words[index + 1], "content": command, "operation": "shell-redirection"}})
        if "*** Begin Patch\n" in command and "*** End Patch" in command:
            start = command.index("*** Begin Patch\n")
            end = command.index("*** End Patch", start) + len("*** End Patch")
            calls += patch_calls(command[start:end])
    elif short in {"request_user_input", "request_user_input_async"}:
        questions = data.get("questions", [])
        translated = []
        for q in questions:
            translated.append({**q, "question": q.get("question", q.get("title", "")), "options": [{"label": x, "description": ""} if isinstance(x, str) else x for x in q.get("options", [])]})
        calls = [{"tool_name": "AskUserQuestion", "tool_input": {"questions": translated}}]
    elif short == "spawn_agent":
        calls = [{"tool_name": "Agent", "tool_input": data}]
    else:
        calls = [{"tool_name": name, "tool_input": data}]
    base = {k: v for k, v in payload.items() if k not in {"tool_name", "tool_input"}}
    effective_cwd = (data.get("workdir") or data.get("cwd")) if isinstance(data, dict) else None
    effective_cwd = Path(effective_cwd or payload.get("cwd") or os.getcwd())
    if not effective_cwd.is_absolute():
        effective_cwd = Path(payload.get("cwd") or os.getcwd()) / effective_cwd
    normalized = []
    for call in calls:
        call = {**base, **call, "cwd": str(effective_cwd)}
        if isinstance(call["tool_input"], dict) and call["tool_input"].get("file_path"):
            path = Path(call["tool_input"]["file_path"])
            if not path.is_absolute():
                call["tool_input"] = {**call["tool_input"], "file_path": str(effective_cwd / path)}
        normalized.append(call)
    return normalized


def convert_transcript(source, directory):
    if not source or not Path(source).is_file():
        return None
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
        item = row.get("payload", {})
        kind = item.get("type")
        timestamp = row.get("timestamp")
        if kind == "message" and item.get("role") in {"user", "assistant"}:
            role = item["role"]
            content = item.get("content", [])
            text = "\n".join(c.get("text", "") for c in content if c.get("type") in {"input_text", "output_text", "text"})
            records.append({"type": role, "timestamp": timestamp, "message": {"role": role, "content": text if role == "user" else [{"type": "text", "text": text}]}})
        elif kind in {"function_call", "custom_tool_call"}:
            data = item.get("arguments", item.get("input", {}))
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except ValueError:
                    pass
            try:
                calls = normalize_calls({"tool_name": item.get("name", ""), "tool_input": data})
            except TranslationError:
                calls = [{"tool_name": item.get("name", ""), "tool_input": data}]
            records.append({"type": "assistant", "timestamp": timestamp, "message": {"role": "assistant", "content": [{"type": "tool_use", "id": item.get("call_id", ""), "name": c["tool_name"], "input": c["tool_input"]} for c in calls]}})
        elif kind in {"function_call_output", "custom_tool_call_output"}:
            records.append({"type": "user", "timestamp": timestamp, "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": item.get("call_id", ""), "content": item.get("output", "")}]}})
    if not records:
        return None
    destination = directory / "claude-transcript.jsonl"
    destination.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    return str(destination)


def project_root(cwd):
    try:
        return Path(subprocess.check_output(["git", "-C", str(cwd), "rev-parse", "--show-toplevel"], text=True,
                                            stderr=subprocess.DEVNULL, timeout=5).strip())
    except (subprocess.SubprocessError, OSError):
        return Path(cwd)


def decision(event, reason, failure=False):
    if failure and event != "PreToolUse":
        # Сбой самого переходника не должен зациклить Stop: только сообщение.
        return {"systemMessage": reason}, 0
    if event == "PreToolUse":
        output = {"hookSpecificOutput": {"hookEventName": event, "permissionDecision": "deny",
                                         "permissionDecisionReason": reason}}
        if failure:
            output["systemMessage"] = reason
        return output, 0
    if event in {"Stop", "UserPromptSubmit", "PostToolUse"}:
        # PostToolUse не отменит действие, но Codex заменит его результат этим ответом;
        # одна systemMessage молча потеряла бы запрет.
        return {"decision": "block", "reason": reason}, 0
    # SessionEnd и PreCompact не допускают блокирующего ответа.
    return {"systemMessage": reason}, 0


def execute(bash, command, payload, env, timeout, cwd):
    """Проверка Claude: `bash -c <команда>` без склейки строк, на входе JSON. Возвращает (код, вывод, ошибки)."""
    global ACTIVE_PROCESS
    process, job = start_check(bash, command, env, cwd)
    ACTIVE_PROCESS = process
    # Задание Windows гасит проверку само, когда умирает переходник; без него нужен сторож.
    watch = start_watch(process.pid) if job is None else None
    timed_out = False
    try:
        out, err = process.communicate(json.dumps(payload, ensure_ascii=False), timeout=timeout)
        return process.returncode, out, err
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_tree(process, job)
        try:
            out, err = process.communicate(timeout=KILL_WAIT)
        except (subprocess.TimeoutExpired, ValueError, OSError):
            out, err = "", ""
        return 124, out or "", f"Проверка не уложилась в {timeout:g} с и остановлена. " + (err or "")
    finally:
        stop_child()
        stop_watch(watch)
        if job is not None:
            if not timed_out and process.poll() is None:
                job.kill()
            job.release()
        ACTIVE_PROCESS = None


def _run_hooks(spec, payload, deadline, root, bash, execution, prepared):
    event = payload.get("hook_event_name") or spec["event"]
    payload["hook_event_name"] = event
    payload["session_id"] = POLICY["actor_id"](payload) or payload.get("session_id")
    cwd = Path(payload.get("cwd") or os.getcwd())
    env = os.environ.copy()
    env["CLAUDE_PROJECT_DIR"] = str(root)
    env["CLAUDE_SESSION_ID"] = str(payload.get("session_id") or "unknown")
    env["CODEX_SESSION_ID"] = env["CLAUDE_SESSION_ID"]
    env["AGENTS_HARNESS"] = "codex"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for name, value in (prepared.get("env") or {}).items():
        if value is None:
            env.pop(str(name), None)
        else:
            env[str(name)] = str(value)
    calls = prepared["calls"]
    if calls is None:
        return decision(event, prepared["translation_error"])
    if event == "PreToolUse" and prepared.get("deny"):
        return decision(event, str(prepared["deny"]))
    matcher = spec.get("matcher", "")
    if event in {"PreToolUse", "PostToolUse"}:
        calls = [c for c in calls if matcher in {"", "*"} or re.search(matcher, c.get("tool_name", ""))]
    if not calls:
        return {}, 0
    command = spec["hook"]["command"]
    messages, context = [], []
    cache = platform.state_dir() / "transcripts"
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix="hook-", dir=cache) as directory:
        transcript = convert_transcript(payload.get("transcript_path"), Path(directory))
        if prepared.get("missing_transcript") and not transcript:
            messages.append(str(prepared["missing_transcript"]))
        for call in calls:
            call["transcript_path"] = transcript or ""
            call.setdefault("stop_hook_active", False)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                execution["successful"] = False
                return decision(event, "Истёк общий срок переходника", failure=True)
            code, out, err = execute(bash, command, call, env, remaining, call.get("cwd", cwd))
            execution["executed"] = True
            if code == 2:
                return decision(event, err.strip() or out.strip() or "Проверка Claude запретила действие")
            if code != 0:
                if POLICY["requires_live_tool_state"](root, event, command):
                    return decision(event, err.strip() or "Проверка Claude не смогла проверить действие.")
                execution["successful"] = False
                # Как в Claude: код, отличный от 0 и 2, — сбой проверки, а не запрет.
                messages.append(f"Проверка завершилась с кодом {code}: {err.strip()[:1000]}")
                continue
            parsed = None
            if out.strip():
                try:
                    parsed = json.loads(out)
                except ValueError:
                    context.append(out.strip())
            if isinstance(parsed, dict):
                specific = parsed.get("hookSpecificOutput", {})
                if not isinstance(specific, dict):
                    specific = {}
                permission = specific.get("permissionDecision")
                if permission in {"deny", "ask"}:
                    reason = specific.get("permissionDecisionReason", "Требуется решение владельца")
                    if permission == "ask":
                        reason = "approval_policy=never: требуется подтверждение, действие не разрешено. " + reason
                    return decision(event, reason)
                if parsed.get("decision") == "block" or parsed.get("continue") is False:
                    return decision(event, parsed.get("reason", parsed.get("stopReason",
                                                                           "Проверка Claude запретила завершение")))
                if specific.get("additionalContext"):
                    context.append(specific["additionalContext"])
                if parsed.get("systemMessage"):
                    messages.append(parsed["systemMessage"])
                if specific.get("updatedInput"):
                    return decision(event, "Проверка Claude меняет аргументы; обратный перевод updatedInput "
                                           "не сделан.")
            if err.strip():
                messages.append(err.strip())
    output = {}
    if messages:
        output["systemMessage"] = "\n".join(dict.fromkeys(messages))
    if context:
        output["hookSpecificOutput"] = {"hookEventName": event, "additionalContext": "\n".join(dict.fromkeys(context))}
    return output, 0


def mapped_command(command, root):
    """Абсолютный путь СВОЕГО проекта переводим в текущую рабочую копию git; чужие не подменяем."""
    try:
        common = Path(subprocess.check_output(["git", "-C", str(root), "rev-parse", "--path-format=absolute",
                                               "--git-common-dir"], text=True, stderr=subprocess.DEVNULL,
                                              timeout=5).strip()).parent
        if common != root:
            home_relative = str(common).replace(str(Path.home()), "$HOME", 1)
            suffix = str(root.relative_to(common)) + "/" if root.is_relative_to(common) else ""
            for prefix in {str(common), home_relative}:
                pattern = re.escape(prefix + "/")
                if suffix:
                    pattern += "(?!" + re.escape(suffix) + ")"
                command = re.sub(pattern, lambda _: str(root) + "/", command)
    except (OSError, subprocess.SubprocessError):
        pass
    return command


def prepare(root, payload, event, command, matcher, action, deadline):
    """Вход Codex → вызовы Claude и ответ `before_run` политики (до защиты от повтора)."""
    prepared = {"calls": [payload], "env": {}}
    if event in {"PreToolUse", "PostToolUse"}:
        try:
            prepared["calls"] = normalize_calls(payload)
        except TranslationError as error:
            prepared["calls"], prepared["translation_error"] = None, str(error)
    health = None
    if POLICY["resolve_scope"](root, payload) is not None and "health_context" in POLICY:
        health = POLICY["health_context"](root, payload, event, normalize_calls)
    hook = POLICY.get("before_run")
    if hook is not None:
        answer = hook({"root": root, "payload": dict(payload), "event": event, "command": command,
                       "matcher": matcher, "calls": prepared["calls"] or [], "health": health,
                       "quiet": action == "baseline-only", "remaining": max(0.0, deadline - time.monotonic())})
        if isinstance(answer, dict):
            prepared.update({key: answer[key] for key in ("env", "deny", "missing_transcript") if key in answer})
    return prepared


def run(spec, payload, deadline=None):
    """Единственный исполнитель: назначение и личность читаются до перевода транскрипта."""
    payload = dict(payload)
    event = payload.get("hook_event_name") or spec["event"]
    if deadline is None:
        deadline = STARTED + budget(event, spec["hook"].get("timeout"))
    root = project_root(Path(payload.get("cwd") or os.getcwd()))
    command = mapped_command(spec["hook"]["command"], root)
    action, command, matcher = POLICY["plan_hook"](root, payload, event, command, spec.get("matcher", ""))
    if action == "skip":
        return {}, 0
    bash = find_bash()
    if bash is None:
        return no_bash_once(), 0
    try:
        (platform.state_dir() / NO_BASH_MARK).unlink()
    except OSError:
        pass
    prepared = prepare(root, payload, event, command, matcher, action, deadline)
    spec = {**spec, "matcher": matcher, "hook": {**spec["hook"], "command": command}}
    with POLICY["event_run"](root, payload, event, command, matcher) as current:
        if current and current.repeated:
            return {}, 0
        execution = {"successful": True, "executed": False}
        result, code = _run_hooks(spec, payload, deadline, root, bash, execution, prepared)
        specific = result.get("hookSpecificOutput", {})
        blocked = result.get("decision") == "block" or specific.get("permissionDecision") in {"ask", "deny"}
        if current and execution["executed"] and not blocked and execution["successful"]:
            current.complete()
        return result, code


def decode(text):
    return base64.b64decode(text.encode("ascii"), validate=True).decode("utf-8")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Проверка Claude под Codex")
    parser.add_argument("--event", required=True)
    parser.add_argument("--timeout", type=float, help="Срок проверки Claude, секунды")
    parser.add_argument("--cmd64", required=True, help="Команда проверки Claude в base64")
    parser.add_argument("--matcher64", help="Матчер группы Claude в base64; нет ключа — нет и флага")
    return parser.parse_args(argv)


def merge_message(output, line):
    if line:
        output = dict(output)
        output["systemMessage"] = "\n".join(filter(None, [line, output.get("systemMessage")]))
    return output


def main(argv=None):
    global POLICY
    event = "unknown"
    policy_problem = None
    try:
        args = parse_args(argv)
        event = args.event
        POLICY, policy_problem = load_policy()
        hook = {"command": decode(args.cmd64)}
        if args.timeout is not None:
            hook["timeout"] = args.timeout
        spec = {"event": event, "matcher": decode(args.matcher64) if args.matcher64 else "", "hook": hook}
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            raise ValueError("вход проверки не объект JSON")
        if payload.get("hook_event_name", event) != event:
            raise ValueError("событие входа не совпадает с записью")
        output, code = run(spec, payload, STARTED + budget(event, args.timeout))
    except SystemExit:
        output, code = decision(event, "Ошибка переходника: неверные аргументы записи hooks.json", failure=True)
    except BaseException as error:  # noqa: BLE001 — сбой переходника не должен ронять сессию Codex
        output, code = decision(event, f"Ошибка переходника: {error}", failure=True)
    output = merge_message(output, policy_problem)
    if output:
        sys.stdout.write(json.dumps(output, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    return code


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop_child)
    signal.signal(signal.SIGINT, stop_child)
    sys.exit(main())
