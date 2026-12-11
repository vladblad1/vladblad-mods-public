#!/usr/bin/env python3
"""Какой проект у сессии и что о нём знает git: корень, общий ключ рабочих копий, `.git/info/exclude`."""
from dataclasses import dataclass
from pathlib import Path
import subprocess

from codex_mirror import platform

GIT_TIMEOUT = 5  # секунд на один вызов git


@dataclass
class Project:
    root: Path         # папка, где лежат файлы проекта (рабочая копия или основная папка)
    key: str           # основная папка (общий git) — одна на основную папку и все её рабочие копии
    in_git: bool = False


def _git(root: Path, *args: str) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=GIT_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None  # git нет или завис — папка считается обычной


def _git_out(root: Path, *args: str) -> str | None:
    result = _git(root, *args)
    if result is None or result.returncode != 0 or not result.stdout.strip():
        return None
    return result.stdout.strip()


def _resolved(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path


def _no_project(path: Path) -> bool:
    """Домашняя папка и корень диска — не проекты: их `.claude` — это общий слой."""
    return path == _resolved(platform.home()) or path == Path(path.anchor)


def resolve(cwd: Path) -> Project | None:
    """Проект папки сессии. None — домашняя папка, корень диска или папки нет."""
    cwd = _resolved(Path(cwd))
    if not cwd.is_dir() or _no_project(cwd):
        return None
    top = _git_out(cwd, "rev-parse", "--show-toplevel")
    if top is None:
        return Project(cwd, str(cwd))
    root = _resolved(Path(top))
    if _no_project(root):
        return None
    key = root
    common = _git_out(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common is not None and Path(common).name == ".git":
        key = _resolved(Path(common).parent)
    return Project(root, str(key), in_git=True)


def is_tracked(project: Project, rel: Path) -> bool:
    if not project.in_git:
        return False
    result = _git(project.root, "ls-files", "--error-unmatch", "--", Path(rel).as_posix())
    return result is not None and result.returncode == 0


def _ignored(project: Project, rel: Path) -> bool:
    result = _git(project.root, "check-ignore", "-q", "--", Path(rel).as_posix())
    return result is not None and result.returncode == 0


def exclude(project: Project, rels: list[Path]) -> None:
    """Дописать `/rel` в `info/exclude` git для неотслеживаемых и неигнорируемых путей; повторно не дописывать."""
    if not project.in_git or not rels:
        return
    found = _git_out(project.root, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude")
    if found is None:
        return
    path = Path(found)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    except (OSError, UnicodeDecodeError) as error:
        platform.log(f"не читается {path}: {error} — созданные файлы не вписаны")
        return
    have = {line.strip() for line in text.splitlines()}
    new = []
    for rel in rels:
        line = "/" + Path(rel).as_posix()
        if line in have or line in new or is_tracked(project, rel) or _ignored(project, rel):
            continue
        new.append(line)
    if not new:
        return
    if text and not text.endswith("\n"):
        text += "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    error = platform.write_atomic(path, (text + "".join(f"{line}\n" for line in new)).encode("utf-8"))
    if error:
        platform.log(error)
