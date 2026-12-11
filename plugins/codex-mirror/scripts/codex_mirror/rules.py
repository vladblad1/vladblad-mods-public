#!/usr/bin/env python3
"""Правила для агента: `CLAUDE.md` Claude ↔ `AGENTS.md` Codex, в проекте и в общем слое.

В проекте Codex учится читать `CLAUDE.md` сам: в его `config.toml` ставится
`project_doc_fallback_filenames = ["CLAUDE.md"]`. Если так нельзя — `AGENTS.md`
становится ссылкой на `CLAUDE.md` или копией. Проект только с `AGENTS.md` получает
`CLAUDE.md` из одной строки `@AGENTS.md`. Два разных готовых файла не трогаются.
"""
from pathlib import Path
import re
import tomllib

from codex_mirror import core, platform

FALLBACK_KEY = "project_doc_fallback_filenames"
FALLBACK_LINE = f'{FALLBACK_KEY} = ["CLAUDE.md"]  # codex-mirror'
IMPORT_LINE = "@AGENTS.md"
ONE_LINE_LIST = re.compile(rf"^(\s*{FALLBACK_KEY}\s*=\s*\[)([^\]\n]*)(\].*)$", re.M)


def _manual(mirror, codex_config: Path, why: str) -> bool:
    mirror.report.add("settings", f"{codex_config}: {why} — впишите руками строку {FALLBACK_KEY} = "
                                  f'["CLAUDE.md"], тогда Codex будет читать CLAUDE.md проектов',
                      once_key=f"fallback:{codex_config}:{why}")
    return False


def ensure_fallback(codex_config: Path, mirror) -> bool:
    """Убедиться, что Codex читает `CLAUDE.md` проектов. True — читает (или Codex нет); False — нужен запасной путь."""
    codex_config = Path(codex_config)
    if not codex_config.parent.is_dir():
        return True
    text = mirror.read_text(codex_config) or ""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return _manual(mirror, codex_config, "файл не читается как TOML")
    current = data.get(FALLBACK_KEY)
    if isinstance(current, list) and "CLAUDE.md" in current:
        return True
    if current is not None:
        match = ONE_LINE_LIST.search(text)
        if not isinstance(current, list) or not match:
            return _manual(mirror, codex_config, f"ключ {FALLBACK_KEY} записан в несколько строк")
        items = match.group(2).strip().rstrip(",")
        new_items = f'{items}, "CLAUDE.md"' if items else '"CLAUDE.md"'
        new_text = text[:match.start()] + match.group(1) + new_items + match.group(3) + text[match.end():]
        expected = dict(data, **{FALLBACK_KEY: current + ["CLAUDE.md"]})
    else:
        lines = text.splitlines(keepends=True)
        # До первой таблицы и до блока подключений зеркала: внутри блока строку стёр бы шаг подключений.
        at = next((i for i, line in enumerate(lines)
                   if line.lstrip().startswith("[") or line.startswith(core.BLOCK_STARTS)), len(lines))
        head = "".join(lines[:at])
        if head and not head.endswith("\n"):
            head += "\n"
        new_text = head + FALLBACK_LINE + "\n" + ("\n" if at < len(lines) else "") + "".join(lines[at:])
        expected = dict(data, **{FALLBACK_KEY: ["CLAUDE.md"]})
    try:
        if tomllib.loads(new_text) != expected:
            return _manual(mirror, codex_config, "правка изменила бы другие настройки")
    except tomllib.TOMLDecodeError:
        return _manual(mirror, codex_config, "правка испортила бы файл")
    return mirror.stage_text(codex_config, new_text)


def _differ(mirror, key: str, where: str, claude_text: str, codex_text: str) -> None:
    mirror.report.add("conflict", f"{where}: CLAUDE.md и AGENTS.md разные — правили и в Claude, и в Codex; "
                                  "оставил оба как есть",
                      once_key=f"conflict:{key}:{core.digest(claude_text)}:{core.digest(codex_text)}")


def _copy_pair(mirror, key: str, claude_path: Path, codex_path: Path, where: str) -> None:
    mirror.pair(key, claude_path, codex_path, core.same, core.same, label=f"{where}, правила")


def sync_project_rules(mirror, project: Path, codex_config: Path, key: str | None = None) -> None:
    project = Path(project)
    key = f"{key or project}|rules"
    claude_path, codex_path = project / "CLAUDE.md", project / "AGENTS.md"
    where = f"проект {project.name}"
    claude_text, codex_text = core.read(claude_path), core.read(codex_path)
    if claude_text is None and codex_text is None:
        return
    if mirror.known(key):
        _copy_pair(mirror, key, claude_path, codex_path, where)  # запасной путь уже выбран прошлым прогоном
        return
    if codex_text is None:
        if ensure_fallback(codex_config, mirror):
            return
        if not mirror.link_file(codex_path, claude_path):
            _copy_pair(mirror, key, claude_path, codex_path, where)
        return
    if claude_text is None:
        mirror.write_text(claude_path, IMPORT_LINE + "\n")
        return
    if (claude_text.strip() == IMPORT_LINE or platform.is_link(codex_path) or platform.is_link(claude_path)
            or claude_text == codex_text):
        return
    _differ(mirror, key, where, claude_text, codex_text)


def sync_global_rules(mirror) -> None:
    """`~/.claude/CLAUDE.md` ↔ `~/.codex/AGENTS.md`."""
    claude_path = platform.claude_home() / "CLAUDE.md"
    codex_path = platform.codex_home() / "AGENTS.md"
    key, where = "global|rules", "общие настройки"
    if platform.is_link(claude_path) or platform.is_link(codex_path):
        return
    claude_text, codex_text = core.read(claude_path), core.read(codex_path)
    if mirror.known(key) or claude_text == codex_text:
        if claude_text is not None or codex_text is not None:
            _copy_pair(mirror, key, claude_path, codex_path, where)
        return
    if claude_text is not None and codex_text is not None:
        _differ(mirror, key, where, claude_text, codex_text)
        return
    if codex_text is None:
        linked = mirror.link_file(codex_path, claude_path)
    else:
        linked = mirror.link_file(claude_path, codex_path)
    if not linked:
        _copy_pair(mirror, key, claude_path, codex_path, where)
