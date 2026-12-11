#!/usr/bin/env python3
"""Ядро зеркала Claude ↔ Codex: двусторонняя правка по отпечаткам и шаги переноса.

Главный — формат Claude. Изменилась одна сторона — правка переносится на другую.
Изменились обе с прошлого прогона — файлы не трогаются, человеку строка.
Из Codex в Claude не переносятся проверки и подключения (MCP): Claude запускает
проверки проекта без спроса, а клонированный чужой репозиторий может их подложить.

Шаги слоя: правила, навыки, ритуалы, проверки (перевод — только с переходником),
помощники, подключения. Состояние — `state.json` в папке состояния
(`files` — отпечатки сторон, `shown` — строки, показанные один раз,
`planned` — слои, где пробный план уже показан), журнал `mirror.log`, `backups/`.
"""
import copy
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import tomllib

from codex_mirror import launcher, platform

TOOL_EVENTS = {"PreToolUse", "PostToolUse", "PermissionRequest"}
EFFORT_BY_MODEL = {"haiku": "low", "sonnet": "medium"}
EFFORTS = {"minimal", "low", "medium", "high", "xhigh"}
WRITING_TOOLS = re.compile(r"\b(Write|Edit|MultiEdit|NotebookEdit|Bash)\b")
BLOCK_START = "# >>> codex-mirror: подключения из Claude. Правьте их в Claude: правка здесь будет заменена."
OLD_BLOCK_STARTS = ("# >>> codex-mirror: подключения из Claude. Правка здесь переносится в Claude.",)
BLOCK_STARTS = (BLOCK_START, *OLD_BLOCK_STARTS)
BLOCK_END = "# <<< codex-mirror"
MOD_MARK = "token-economy/codex/codex-hook.py"  # проверки соседнего мода ставит его установщик
ADAPTER_NAME = "codex-hook-adapter.py"
STATE_NAME = "state.json"
BACKUPS_NAME = "backups"
PROBE_NAME = "probe"
SKIP = object()  # перевод невозможен


# ---------- общее ----------

def digest(value) -> str:
    """Короткий отпечаток значения; None — «absent»."""
    if value is None:
        return "absent"
    if not isinstance(value, (bytes, str)):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()[:16]


def tree_digest(folder: Path) -> str:
    """Отпечаток папки навыка: имена и содержимое файлов, без метки копии."""
    hasher = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file() and p.name != platform.COPY_MARK):
        hasher.update(path.relative_to(folder).as_posix().encode("utf-8") + b"\0")
        hasher.update(path.read_bytes() + b"\0")
    return hasher.hexdigest()[:16]


def read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return None


def dump_json(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def parse_adapter(command) -> dict | None:
    """Запись зеркала в Codex → её поля (`claude-command`, `event`, `matcher`, …); чужая — None.

    Узнаёт запись запускателя (`--cmd64`, `--matcher64` в base64) и прежнего переходника (`--claude-command`).
    """
    try:
        words = shlex.split(command or "")
    except ValueError:
        return None
    names = (ADAPTER_NAME, launcher.LAUNCHER_NAME)
    start = next((i for i, word in enumerate(words) if word.replace("\\", "/").endswith(names)), None)
    if start is None:
        return None
    found, index = {}, start + 1
    while index < len(words) - 1:
        if words[index].startswith("--"):
            found[words[index][2:]] = words[index + 1]
            index += 2
        else:
            index += 1
    for coded, plain in (("cmd64", "claude-command"), ("matcher64", "matcher")):
        if coded in found:
            text = launcher.decode(found.pop(coded))
            if text is None:
                return None
            found[plain] = text
    return found if "claude-command" in found else None


def is_mod_hook(command) -> bool:
    """Проверку поставил мод (свою папку он знает через `CLAUDE_PLUGIN_ROOT`) — её не переносим."""
    text = str(command or "")
    return "CLAUDE_PLUGIN_ROOT" in text or MOD_MARK in text


def hooks_to_claude(codex: dict) -> dict:
    """Записи зеркала в Codex → проверки Claude. Зеркало её не зовёт: проверки из Codex в Claude не переносятся.

    Нужна, чтобы испытания видели, что перевод в Codex ничего не теряет.
    """
    out = {}
    for event, groups in (codex.get("hooks") or {}).items():
        translated = []
        for group in groups:
            matcher = group.get("matcher")
            items = []
            for hook in group.get("hooks", []):
                parsed = parse_adapter(hook.get("command"))
                if parsed is None:
                    items.append(dict(hook))
                    continue
                if event in TOOL_EVENTS and "matcher" in parsed:
                    matcher = parsed["matcher"]
                items.append({k: (parsed["claude-command"] if k == "command" else v) for k, v in hook.items()
                              if k != "commandWindows"})
            new = {} if matcher is None else {"matcher": matcher}
            new["hooks"] = items
            new.update({k: v for k, v in group.items() if k not in {"matcher", "hooks"}})
            translated.append(new)
        out[event] = translated
    return out


def split_codex_hooks(codex: dict | None):
    """Файл проверок Codex → (записи зеркала, что сохранить как есть, чужие проверки).

    Записи зеркала — {"hooks": {событие: [группы]}} или None. Сохраняется: прочие поля файла,
    проверки соседнего мода и чужие проверки. Чужие — {событие: [группы]}.
    """
    if not codex:
        return None, {"extra": {}, "hooks": {}}, {}
    ours, keep, foreign = {}, {}, {}
    for event, groups in (codex.get("hooks") or {}).items():
        for group in groups or []:
            hooks = group.get("hooks") or []
            mine = [h for h in hooks if parse_adapter(h.get("command"))]
            mod = [h for h in hooks if h not in mine and MOD_MARK in str(h.get("command", ""))]
            other = [h for h in hooks if h not in mine and h not in mod]
            if mine or not hooks:
                ours.setdefault(event, []).append({**group, "hooks": mine})
            for part in (mod, other):
                if part:
                    keep.setdefault(event, []).append({**group, "hooks": part})
            if other:
                foreign.setdefault(event, []).append({**group, "hooks": other})
    extra = {k: v for k, v in codex.items() if k != "hooks"}
    return ({"hooks": ours} if ours else None), {"extra": extra, "hooks": keep}, foreign


def parse_agent_md(text: str):
    match = re.match(r"---\n(.*?)\n---\n?(.*)", text, re.S)
    if not match:
        return {}, text
    meta = {}
    for line in match.group(1).splitlines():
        if ": " in line or line.endswith(":"):
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip()
    return meta, match.group(2)


def agent_md(meta: dict, body: str) -> str:
    lines = ["---"] + [f"{k}: {v}" for k, v in meta.items()] + ["---"]
    return "\n".join(lines) + "\n" + body


def effort_for(meta: dict) -> str:
    effort = meta.get("effort", "")
    if effort == "max":
        return "xhigh"
    if effort in EFFORTS:
        return effort
    return EFFORT_BY_MODEL.get(meta.get("model", ""), "high")


def toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def toml_value(value) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{json.dumps(k, ensure_ascii=False)} = {toml_value(v)}" for k, v in value.items()) + " }"
    raise TypeError(type(value))


def mcp_to_codex(server: dict):
    kind = server.get("type", "stdio" if "command" in server else "http")
    if kind == "stdio":
        out = {"command": server["command"]}
        if server.get("args"):
            out["args"] = list(server["args"])
        if server.get("env"):
            out["env"] = dict(server["env"])
        return out
    if kind == "http":
        out = {"url": server["url"]}
        if server.get("headers"):
            out["http_headers"] = dict(server["headers"])
        return out
    return None  # sse и прочее Codex не понимает


def split_block(text: str):
    """config.toml → (текст до блока зеркала, текст после блока)."""
    for start_mark in BLOCK_STARTS:
        if start_mark in text and BLOCK_END in text[text.index(start_mark):]:
            start = text.index(start_mark)
            end = text.index(BLOCK_END, start) + len(BLOCK_END)
            return text[:start].rstrip("\n"), text[end:].lstrip("\n")
    return text.rstrip("\n"), ""


def same(text):
    return text


# ---------- слои ----------

class Layer:
    """Одна пара «Claude — Codex»: общий слой (домашняя папка) или проект."""

    def __init__(self, claude_root: Path, codex_root: Path, agents_root: Path, kind: str, key: str):
        if kind not in ("global", "project"):
            raise ValueError(f"неизвестный вид слоя: {kind}")
        self.claude_root = Path(claude_root)
        self.codex_root = Path(codex_root)
        self.agents_root = Path(agents_root)
        self.kind = kind
        self.key = key

    @property
    def root(self) -> Path | None:
        return self.claude_root.parent if self.kind == "project" else None

    @property
    def where(self) -> str:
        return "общие настройки" if self.kind == "global" else f"проект {self.root.name}"

    @property
    def claude_settings(self) -> Path:
        return self.claude_root / "settings.json"

    @property
    def codex_hooks(self) -> Path:
        return self.codex_root / "hooks.json"

    @property
    def claude_agents(self) -> Path:
        return self.claude_root / "agents"

    @property
    def codex_agents(self) -> Path:
        return self.codex_root / "agents"

    @property
    def claude_mcp(self) -> Path:
        return platform.claude_json() if self.kind == "global" else self.root / ".mcp.json"

    @property
    def codex_config(self) -> Path:
        return self.codex_root / "config.toml"

    @property
    def claude_skills(self) -> Path:
        return self.claude_root / "skills"

    @property
    def codex_skills(self) -> Path:
        return self.agents_root / "skills"

    @property
    def commands(self) -> Path:
        return self.claude_root / "commands"


def global_layer() -> Layer:
    return Layer(platform.claude_home(), platform.codex_home(), platform.agents_home(), "global", "global")


def project_layer(root: Path, key: str | None = None) -> Layer:
    root = Path(root)
    return Layer(root / ".claude", root / ".codex", root / ".agents", "project", key or str(root))


# ---------- зеркало ----------

class Mirror:
    def __init__(self, state_dir: Path, settings, report, dry_run: bool = False,
                 adapter_cmd: list[str] | None = None):
        self.state_dir = Path(state_dir)
        self.settings = settings
        self.report = report
        self.dry_run = dry_run
        self.adapter_cmd = list(adapter_cmd) if adapter_cmd else None
        self.backups = self.state_dir / BACKUPS_NAME
        self.changes: list[str] = []      # что изменено за прогон — в журнал
        self._created: list[Path] = []
        self._pending: dict[Path, str] = {}  # общий config.toml Codex: два шага, одна запись за прогон
        self._links_work: bool | None = None
        self.state = self._load()
        self._files_before = copy.deepcopy(self.state["files"])
        for line in getattr(settings, "problems", []):
            report.add("settings", line, once_key="settings:" + line)

    # ----- состояние и журнал -----

    def _load(self) -> dict:
        try:
            data = json.loads((self.state_dir / STATE_NAME).read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError):
            self.changes.append("состояние не читается — начинаю с исходной точки")
            data = {}
        if not isinstance(data, dict):
            data = {}
        for name, kind in (("files", dict), ("shown", list), ("planned", list)):
            if not isinstance(data.get(name), kind):
                data[name] = kind()
        return data

    def known(self, key: str) -> bool:
        return key in self.state["files"]

    def created(self) -> list[Path]:
        """Что создано в этом прогоне — для `.git/info/exclude`."""
        return list(self._created)

    def save(self) -> None:
        self.flush()
        data = dict(self.state)
        if self.dry_run:
            data["files"] = self._files_before  # пробный прогон отпечатков не запоминает
        error = platform.write_atomic(self.state_dir / STATE_NAME, dump_json(data).encode("utf-8"))
        if error:
            self.report.add("write_error", error)
        if self.changes:
            self._log(self.changes)

    def _log(self, lines: list[str]) -> None:
        path = self.state_dir / platform.LOG_NAME
        try:
            old = path.read_bytes()
        except OSError:
            old = b""
        stamp = datetime.now().isoformat(timespec="seconds")
        new = old + "".join(f"{stamp} {line}\n" for line in lines).encode("utf-8")
        if len(new) > platform.LOG_LIMIT:
            new = new[-platform.LOG_LIMIT // 2:]
            new = new[new.find(b"\n") + 1:]
        platform.write_atomic(path, new)

    # ----- запись -----

    @staticmethod
    def _target(path: Path) -> Path:
        """Пишем в цель ссылки, а не заменяем саму ссылку файлом."""
        return path.resolve() if path.is_symlink() and path.exists() else path

    def write_text(self, path: Path, text: str) -> bool:
        """Записать файл: резервная копия прежнего вида, атомарная запись; пробный прогон — строка плана."""
        existed = path.exists()
        if self.dry_run:
            self.report.add("plan", f"{'изменю' if existed else 'создам'} {path}")
            return True
        target = self._target(path)
        if existed:
            platform.backup(target, self.backups)
        error = platform.write_atomic(target, text.encode("utf-8"))
        if error:
            self.report.add("write_error", error)
            return False
        if not existed:
            self._created.append(path)
        self.changes.append(f"{'изменил' if existed else 'создал'} {path}")
        return True

    def read_text(self, path: Path) -> str | None:
        """Текст файла с учётом отложенной записи этого прогона."""
        path = Path(path)
        return self._pending[path] if path in self._pending else read(path)

    def stage_text(self, path: Path, text: str) -> bool:
        """Отложить запись до `flush`: файл правят несколько шагов, а пишется он один раз за прогон."""
        if self.dry_run:
            return self.write_text(path, text)
        self._pending[Path(path)] = text
        return True

    def flush(self) -> None:
        """Записать отложенное: файл, чей текст не изменился, не трогается (ни записи, ни резервной копии)."""
        pending, self._pending = self._pending, {}
        for path, text in pending.items():
            if read(path) != text:
                self.write_text(path, text)

    def remove_file(self, path: Path) -> bool:
        if not path.exists():
            return True
        if self.dry_run:
            self.report.add("plan", f"удалю {path}")
            return True
        platform.backup(path, self.backups)
        try:
            path.unlink()
        except OSError as error:
            self.report.add("write_error", f"не смог удалить файл {path}: {error.strerror or error}")
            return False
        self.changes.append(f"удалил {path}")
        return True

    def _put(self, path: Path, value) -> bool:
        return self.remove_file(path) if value is None else self.write_text(path, value)

    def links_work(self) -> bool:
        """Можно ли на этой системе сделать ссылку или связку папок (проба в папке состояния)."""
        if self._links_work is None:
            probe = self.state_dir / PROBE_NAME
            target, link = probe / "target", probe / "link"
            try:
                if platform.is_link(link):
                    platform.remove_link(link)
                shutil.rmtree(probe, ignore_errors=True)
                target.mkdir(parents=True, exist_ok=True)
                self._links_work = platform.link_dir(link, target) != "copy"
                if platform.is_link(link):
                    platform.remove_link(link)
            except (OSError, ValueError):
                self._links_work = False
            shutil.rmtree(probe, ignore_errors=True)
        return self._links_work

    def link_file(self, link: Path, target: Path) -> bool:
        """Файл `link` — символьная ссылка на `target`. False — ссылки нет (система не даёт или режим копии)."""
        if os.path.lexists(link) or not self.links_work():
            return False
        if self.dry_run:
            self.report.add("plan", f"создам ссылку {link} → {target}")
            return True
        try:
            os.symlink(platform.rel_or_abs(link, target), link)
        except OSError:
            return False
        self._created.append(link)
        self.changes.append(f"создал ссылку {link} → {target}")
        return True

    # ----- двусторонний шаг -----

    def pair(self, key: str, claude_path: Path, codex_path: Path, to_codex, to_claude, *,
             label: str | None = None, codex_may_delete: bool = True) -> None:
        """Пара файлов. to_codex(текст Claude) → текст Codex; to_claude(текст Codex) → текст Claude или SKIP.

        to_claude=None — перенос только из Claude в Codex: правка в Codex заменяется собранным из Claude.
        """
        self._pair(key, label or key, read(claude_path), read(codex_path), to_codex, to_claude,
                   lambda value: self._put(claude_path, value), lambda value: self._put(codex_path, value),
                   codex_may_delete)

    def _pair(self, key, label, claude_value, codex_value, to_codex, to_claude, apply_claude, apply_codex,
              codex_may_delete=True):
        st = self.state["files"].get(key)
        hc, hx = digest(claude_value), digest(codex_value)
        expected = to_codex(claude_value) if claude_value is not None else None
        if st is None:
            if claude_value is not None and codex_value is not None:
                # Исходная точка: обе стороны уже есть — ничего не пишем и не сообщаем.
                self._remember(key, hc, hx, base=digest(expected) != hx)
                return
            if claude_value is None and codex_value is not None:
                if to_claude is None:
                    return  # своё у Codex, в Claude не переносится
                back = to_claude(codex_value)
                if back is SKIP:
                    self.report.add("failed", f"{label}: есть только у Codex, перевести нельзя — не трогаю",
                                    once_key=f"skip:{key}:{hx}")
                    return
                if not apply_claude(back):
                    return
                self.changes.append(f"{label}: перенёс из Codex в Claude (новое)")
                hc, expected = digest(back), to_codex(back)
            if expected is not None and digest(expected) != hx and not apply_codex(expected):
                return
            self._remember(key, hc, digest(expected))
            return
        claude_changed = hc != st["claude"]
        codex_changed = hx != st["codex"]
        if codex_changed and codex_value is None and not codex_may_delete:
            # Файл Codex пропал целиком: не повод стирать у Claude — собираем заново.
            if expected is not None and not apply_codex(expected):
                return
            self.changes.append(f"{label}: у Codex пропало, собрал заново")
            self._remember(key, hc, digest(expected))
            return
        if claude_changed and codex_changed:
            back = to_claude(codex_value) if to_claude is not None and codex_value is not None else SKIP
            if digest(expected) == hx or (back is not SKIP and digest(back) == hc):
                self._remember(key, hc, hx)  # обе стороны пришли к одному (например, прерванный прогон)
                return
            self.report.add("conflict", f"{label}: правили и в Claude, и в Codex — оставил обе версии как есть",
                            once_key=f"conflict:{key}:{hc}:{hx}")
            return
        if codex_changed:
            if to_claude is None:
                if not apply_codex(expected):
                    return
                self.report.add("info", f"{label}: правка в Codex в Claude не переносится — собрал заново из Claude, "
                                        "прежний вид в резервных копиях; правьте в Claude", once_key=f"oneway:{key}:{hx}")
                self._remember(key, hc, digest(expected))
                return
            back = to_claude(codex_value) if codex_value is not None else None
            if back is SKIP:
                self.report.add("failed", f"{label}: правка в Codex не переводится в Claude — не трогаю",
                                once_key=f"skip:{key}:{hx}")
                return
            if not apply_claude(back):
                return
            self.changes.append(f"{label}: перенёс правку Codex в Claude")
            hc = digest(back)
            expected = to_codex(back) if back is not None else None
            if digest(expected) != hx and not apply_codex(expected):
                return
            self._remember(key, hc, digest(expected))
            return
        if claude_changed or (digest(expected) != hx and not st.get("base")):
            if not apply_codex(expected):
                return
            self.changes.append(f"{label}: перенёс правку Claude в Codex")
            self._remember(key, hc, digest(expected))
            return
        self._remember(key, hc, hx, base=bool(st.get("base")))

    def _remember(self, key, hc, hx, base=False):
        files = self.state["files"]
        if hc == "absent" and hx == "absent":
            files.pop(key, None)
            return
        files[key] = {"claude": hc, "codex": hx}
        if base:
            files[key]["base"] = True

    def _keys(self, layer: Layer, prefix: str) -> set[str]:
        start = f"{layer.key}|{prefix}"
        return {key[len(start):] for key in self.state["files"] if key.startswith(start)}

    # ----- проверки -----

    def hooks_to_codex(self, hooks: dict) -> dict:
        """Проверки Claude → записи Codex через запускатель (командные проверки, кроме проверок модов)."""
        out = {}
        for event, groups in hooks.items():
            translated = []
            for group in groups:
                items = []
                for hook in group.get("hooks", []):
                    if hook.get("type") != "command" or is_mod_hook(hook.get("command")):
                        continue
                    line = launcher.command_line(self.adapter_cmd, event, hook.get("timeout"), hook["command"],
                                                 group.get("matcher"))
                    item = {}
                    for key, value in hook.items():
                        item[key] = line if key == "command" else value
                        windows = launcher.windows_line(line) if key == "command" else None
                        if windows:
                            item["commandWindows"] = windows
                    items.append(item)
                if not items:
                    continue
                new = {}
                if "matcher" in group and event not in TOOL_EVENTS:
                    new["matcher"] = group["matcher"]
                new["hooks"] = items
                for key, value in group.items():
                    if key not in {"matcher", "hooks"}:
                        new[key] = value
                translated.append(new)
            if translated:
                out[event] = translated
        return {"hooks": out}

    def sync_hooks(self, layer: Layer) -> None:
        codex_text = read(layer.codex_hooks)
        codex = json.loads(codex_text) if codex_text else None
        ours, keep, foreign = split_codex_hooks(codex)
        if foreign:
            self.report.add("codex_hooks", f"{layer.where}: в Codex есть свои проверки ({layer.codex_hooks}), "
                                           "в Claude они не переносятся",
                            once_key=f"codex_hooks:{layer.codex_hooks}:{digest(foreign)}")
        if self.adapter_cmd is None:
            return  # без переходника проверки Claude в Codex не работают — не переводим
        text = read(layer.claude_settings)
        claude = None
        if text:
            claude = {k: v for k, v in (json.loads(text).get("hooks") or {}).items() if isinstance(v, list) and v}
            claude = claude or None

        def to_codex(value):
            translated = self.hooks_to_codex(value)
            return translated if translated["hooks"] else None

        def apply_codex(value):
            hooks = {event: list(groups) for event, groups in ((value or {}).get("hooks") or {}).items()}
            for event, groups in keep["hooks"].items():
                hooks.setdefault(event, []).extend(groups)
            if not hooks and not layer.codex_hooks.exists():
                return True
            return self.write_text(layer.codex_hooks, dump_json({**keep["extra"], "hooks": hooks}))

        self._pair(f"{layer.key}|hooks", f"{layer.where}, проверки", claude, ours, to_codex, None,
                   None, apply_codex, codex_may_delete=False)

    # ----- помощники -----

    def agent_to_codex(self, name: str, text: str) -> str:
        meta, body = parse_agent_md(text)
        lines = [
            f"# Помощник Claude `.claude/agents/{name}.md` в формате Codex (мод «Зеркало Claude ↔ Codex»).",
            "# Правка здесь переносится в файл Claude, и наоборот.",
            f"name = {toml_str(meta.get('name', name))}",
            f"description = {toml_str(meta.get('description', ''))}",
        ]
        pinned = str(meta.get("model", ""))
        model = pinned if pinned.startswith("gpt-") else getattr(self.settings, "codex_model", None)
        if model:
            lines.append(f"model = {toml_str(model)}")
        lines.append(f"model_reasoning_effort = {toml_str(effort_for(meta))}")
        tools = meta.get("tools")
        if tools and not WRITING_TOOLS.search(tools):
            lines.append('sandbox_mode = "read-only"')
        if "'''" in body:
            lines.append(f"developer_instructions = {toml_str(body)}")
        else:
            lines.append("developer_instructions = '''\n" + body + "'''")
        return "\n".join(lines) + "\n"

    @staticmethod
    def agent_to_claude(name: str, toml_text: str, old_md: str | None):
        try:
            data = tomllib.loads(toml_text)
        except tomllib.TOMLDecodeError:
            return SKIP
        meta, _ = parse_agent_md(old_md) if old_md else ({}, "")
        meta = dict(meta) or {"name": name}
        meta["name"] = data.get("name", meta.get("name", name))
        meta["description"] = data.get("description", meta.get("description", ""))
        effort = data.get("model_reasoning_effort")
        if effort and effort != effort_for(meta):
            meta["effort"] = effort
        return agent_md(meta, data.get("developer_instructions", ""))

    def sync_agents(self, layer: Layer) -> None:
        names = set()
        for folder, suffix in ((layer.claude_agents, ".md"), (layer.codex_agents, ".toml")):
            if folder.is_dir():
                names |= {p.stem for p in folder.glob(f"*{suffix}")}
        names |= self._keys(layer, "agent:")
        for name in sorted(names):
            md_path = layer.claude_agents / f"{name}.md"
            self.pair(f"{layer.key}|agent:{name}", md_path, layer.codex_agents / f"{name}.toml",
                      lambda text, name=name: self.agent_to_codex(name, text),
                      lambda text, name=name, md_path=md_path: self.agent_to_claude(name, text, read(md_path)),
                      label=f"{layer.where}, agent:{name}", codex_may_delete=False)  # удалять — только у Claude

    # ----- подключения -----

    def sync_mcp(self, layer: Layer) -> None:
        raw = read(layer.claude_mcp)
        claude_all = (json.loads(raw).get("mcpServers") or {}) if raw else {}
        config_text = self.read_text(layer.codex_config) or ""
        try:
            codex_all = tomllib.loads(config_text).get("mcp_servers", {}) if config_text else {}
        except tomllib.TOMLDecodeError:
            self.report.add("failed", f"{layer.where}: {layer.codex_config} не читается — подключения не переношу",
                            once_key=f"mcp-toml:{layer.codex_config}:{digest(config_text)}")
            return
        before, after = split_block(config_text)
        outside = set(tomllib.loads(before + "\n" + after).get("mcp_servers", {})) if config_text else set()
        known = self._keys(layer, "mcp:")
        managed = {}
        for name in sorted(set(claude_all) | known):
            if name in outside and name not in known:
                continue  # своё подключение Codex с тем же именем — не трогаю
            claude = claude_all.get(name)
            codex = codex_all.get(name) if name not in outside else None
            if claude is not None and mcp_to_codex(claude) is None:
                self.changes.append(f"{layer.where}, подключение {name}: вид {claude.get('type')} Codex не понимает")
                continue
            if codex is not None:
                managed[name] = codex

            def apply_codex(value, name=name):
                if value is None:
                    managed.pop(name, None)
                else:
                    managed[name] = value
                return True

            self._pair(f"{layer.key}|mcp:{name}", f"{layer.where}, подключение {name}", claude, codex,
                       mcp_to_codex, None, None, apply_codex, codex_may_delete=False)
        block = ""
        if managed:
            parts = [BLOCK_START]
            for name, server in sorted(managed.items()):
                parts.append(f"[mcp_servers.{json.dumps(name, ensure_ascii=False)}]")
                parts += [f"{k} = {toml_value(v)}" for k, v in server.items()]
                parts.append("")
            parts.append(BLOCK_END)
            block = "\n".join(parts)
        if not config_text and not block:
            return
        new_text = before + ("\n\n" + block if block else "") + ("\n\n" + after if after else "") + "\n"
        if new_text.lstrip("\n").strip() != config_text.strip():
            tomllib.loads(new_text)  # не записываем то, что Codex не прочтёт
            # Общий config.toml правит и шаг правил (строка project_doc_fallback_filenames) — пишем раз за прогон.
            write = self.stage_text if layer.kind == "global" else self.write_text
            write(layer.codex_config, new_text.lstrip("\n"))

    # ----- навыки -----

    def sync_skills(self, layer: Layer) -> None:
        rituals = {p.stem for p in layer.commands.glob("*.md")} if layer.commands.is_dir() else set()
        if layer.codex_skills.is_dir():
            for item in sorted(layer.codex_skills.iterdir()):
                if (item.name.startswith(".") or platform.is_link(item) or not (item / "SKILL.md").is_file()
                        or (item / platform.COPY_MARK).exists() or item.name in rituals):
                    continue
                self._skill_from_codex(layer, item)
        if layer.claude_skills.is_dir():
            for skill in sorted(layer.claude_skills.iterdir()):
                if (skill / "SKILL.md").is_file():
                    self._skill_to_codex(layer, skill, layer.codex_skills / skill.name)
        if layer.codex_skills.is_dir():
            for item in sorted(layer.codex_skills.iterdir()):
                source = layer.claude_skills / item.name
                if platform.is_link(item) and not item.exists():
                    self._unlink(item, f"{layer.where}, навык {item.name}: у Claude удалён, убрал ссылку")
                elif (not platform.is_link(item) and (item / platform.COPY_MARK).is_file()
                      and not (source / "SKILL.md").is_file()):
                    self._drop_copy(item, f"{layer.where}, навык {item.name}: у Claude удалён, убрал копию")

    def _skill_from_codex(self, layer: Layer, item: Path) -> None:
        """Навык, созданный в Codex настоящей папкой, переезжает к Claude, у Codex — ссылка."""
        target = layer.claude_skills / item.name
        if target.exists():
            self.report.add("conflict", f"{layer.where}, навык {item.name}: создан в Codex, а у Claude есть свой — "
                                        "оставил оба", once_key=f"skill-both:{layer.key}:{item.name}:{tree_digest(item)}")
            return
        if not self.links_work():
            self.report.add("info", f"{layer.where}, навык {item.name} есть только в Codex: на этой системе нет "
                                    f"ссылок, поэтому не переношу; чтобы он был и в Claude, перенесите папку в "
                                    f"{layer.claude_skills}", once_key=f"skill-only:{layer.key}:{item.name}")
            return
        if self.dry_run:
            self.report.add("plan", f"перенесу навык {item} в {target}")
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(item), target)
        self.changes.append(f"{layer.where}, навык {item.name}: создан в Codex, перенёс к Claude")

    def _skill_to_codex(self, layer: Layer, source: Path, link: Path) -> None:
        if platform.is_link(link):
            if link.exists():
                return
            self._unlink(link, f"{layer.where}, навык {link.name}: ссылка вела в пустоту, убрал")
        if not platform.is_link(link) and (link / platform.COPY_MARK).is_file():
            self._refresh_copy(layer, source, link)
            return
        if os.path.lexists(link):
            return  # настоящая папка: обёртка ритуала или свой навык Codex
        if self.dry_run:
            self.report.add("plan", f"создам ссылку {link} → {source}")
            return
        kind = platform.link_dir(link, source)
        if kind == "copy":
            self._mark_copy(link, source)
        self._created.append(link)
        self.changes.append(f"{layer.where}, навык {source.name}: {kind} для Codex")

    def _mark_copy(self, link: Path, source: Path) -> None:
        error = platform.write_atomic(link / platform.COPY_MARK, f"{tree_digest(source)}\n".encode("utf-8"))
        if error:
            self.report.add("write_error", error)

    def _refresh_copy(self, layer: Layer, source: Path, link: Path) -> None:
        """Копия навыка (Windows без связок): обновляется только из Claude; правка в Codex — в резервные копии."""
        mark = (read(link / platform.COPY_MARK) or "").strip()
        current = tree_digest(link)
        edited = current != mark
        if not edited and current == tree_digest(source):
            return
        if edited:
            self.report.add("info", f"{layer.where}: навык {source.name} поправлен в Codex: правьте в "
                                    f".claude/skills/{source.name}, копия обновлена из Claude",
                            once_key=f"skill-copy:{link}:{current}")
        if self.dry_run:
            self.report.add("plan", f"обновлю копию {link} из {source}")
            return
        self._drop_copy(link, None)
        kind = platform.link_dir(link, source)
        if kind == "copy":
            self._mark_copy(link, source)
        self.changes.append(f"{layer.where}, навык {source.name}: копия обновлена из Claude")

    def _drop_copy(self, folder: Path, note: str | None) -> None:
        if self.dry_run:
            self.report.add("plan", f"удалю копию {folder}")
            return
        for path in sorted(p for p in folder.rglob("*") if p.is_file() and p.name != platform.COPY_MARK):
            platform.backup(path, self.backups)
        shutil.rmtree(folder)
        if note:
            self.changes.append(note)

    def _unlink(self, link: Path, note: str) -> None:
        if self.dry_run:
            self.report.add("plan", f"уберу ссылку {link}")
            return
        platform.remove_link(link)
        self.changes.append(note)

    # ----- ритуалы -----

    @staticmethod
    def wrapper(layer: Layer, name: str, description: str) -> str:
        if layer.kind == "project":
            place = f"`.claude/commands/{name}.md` этого проекта"
            edit = f"`.claude/commands/{name}.md`"
        else:
            place = edit = f"`{(layer.commands / f'{name}.md').as_posix()}`"
        return (f"---\nname: {name}\ndescription: {json.dumps(description, ensure_ascii=False)}\n---\n\n"
                f"Выполни ритуал `/{name}` по файлу {place}: прочитай его "
                f"целиком и делай по нему так, как Claude делает по команде `/{name}`. Текст ритуала живёт "
                f"только там — правку ритуала вноси в {edit}; этот файл собирает "
                f"мод «Зеркало Claude ↔ Codex».\n")

    def sync_rituals(self, layer: Layer) -> None:
        if not layer.commands.is_dir():
            return
        for command in sorted(layer.commands.glob("*.md")):
            text = command.read_text(encoding="utf-8")
            meta, _ = parse_agent_md(text)
            path = layer.codex_skills / command.stem / "SKILL.md"
            linked = platform.is_link(path.parent)
            current = None if linked else read(path)
            expected = self.wrapper(layer, command.stem, meta.get("description", ""))
            key = f"{layer.key}|ritual:{command.stem}"
            st = self.state["files"].get(key)
            if current is not None and current != expected:
                ours = f"commands/{command.stem}.md" in current
                if (st and digest(current) != st["codex"]) or (not st and not ours):
                    self.report.add("info", f"{layer.where}, ритуал {command.stem}: навык {path.parent} в Codex "
                                            f"правили или он свой — сам ритуал правится в .claude/commands/"
                                            f"{command.stem}.md, навык не трогаю",
                                    once_key=f"ritual:{key}:{digest(current)}")
                    continue
            if current != expected:
                if linked:
                    self._unlink(path.parent, f"{layer.where}, ритуал {command.stem}: убрал ссылку под обёртку")
                if not self.write_text(path, expected):
                    continue
            self.state["files"][key] = {"claude": digest(text), "codex": digest(expected)}

    # ----- слой целиком -----

    def _rules(self, layer: Layer) -> None:
        from codex_mirror import rules
        if layer.kind == "global":
            rules.sync_global_rules(self)
        else:
            rules.sync_project_rules(self, layer.root, platform.codex_home() / "config.toml", key=layer.key)

    def sync_layer(self, layer: Layer) -> None:
        """Все шаги слоя; один сломанный шаг не останавливает остальные. Нет папки программы — слой пропускается."""
        if layer.kind == "global" and not (layer.claude_root.is_dir() and layer.codex_root.is_dir()):
            return
        steps = [("правила", self._rules)]
        if layer.claude_root.is_dir():
            steps += [("навыки", self.sync_skills), ("ритуалы", self.sync_rituals)]
        steps.append(("проверки", self.sync_hooks))
        if layer.claude_root.is_dir():
            steps += [("помощники", self.sync_agents), ("подключения", self.sync_mcp)]
        for name, step in steps:
            try:
                step(layer)
            except Exception as error:  # noqa: BLE001 — один сломанный вид не останавливает остальные
                self.changes.append(f"{layer.where}, {name}: ошибка {error!r}")
                self.report.add("failed", f"{layer.where}: шаг «{name}» не выполнен: {error}",
                                once_key=f"failed:{layer.key}:{name}:{error!r}")
