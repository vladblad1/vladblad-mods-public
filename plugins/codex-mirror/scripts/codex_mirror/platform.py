#!/usr/bin/env python3
"""Всё, что зависит от системы: пути, замок, атомарная запись, резервные копии, ссылки и связки папок."""
from contextlib import contextmanager
from datetime import datetime, timedelta
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time

WINDOWS = os.name == "nt"
if WINDOWS:
    import msvcrt
else:
    import fcntl

COPY_MARK = ".codex-mirror-copy"
LOG_NAME = "mirror.log"
LOG_LIMIT = 512 * 1024
REPLACE_RETRIES = 5
REPLACE_PAUSE = 0.2
SAFE_LIMIT = 120
STAMP = "%Y%m%d-%H%M%S-%f"
PRIVATE_MODE = 0o600  # новые файлы зеркала: в config.toml бывают ключи MCP, в state.json и журнале — пути
_REPARSE_POINT = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT: так Windows помечает связку папок


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    return Path(value) if value else None


def home() -> Path:
    return Path(os.path.expanduser("~"))


def claude_home() -> Path:
    return _env_path("CLAUDE_CONFIG_DIR") or home() / ".claude"


def claude_json() -> Path:
    custom = _env_path("CLAUDE_CONFIG_DIR")
    return custom / ".claude.json" if custom else home() / ".claude.json"


def codex_home() -> Path:
    return _env_path("CODEX_HOME") or home() / ".codex"


def agents_home() -> Path:
    return home() / ".agents"


def state_dir() -> Path:
    custom = _env_path("CODEX_MIRROR_STATE")
    if custom:
        return custom
    if WINDOWS:
        return (_env_path("LOCALAPPDATA") or home() / "AppData/Local") / "codex-mirror"
    return home() / ".local/state/codex-mirror"


def config_dir() -> Path:
    custom = _env_path("CODEX_MIRROR_CONFIG")
    if custom:
        return custom
    if WINDOWS:
        return (_env_path("APPDATA") or home() / "AppData/Roaming") / "codex-mirror"
    return home() / ".config/codex-mirror"


def log(message: str) -> None:
    """Одна строка в журнал папки состояния; журнал не растёт бесконечно, сбой записи не роняет прогон."""
    path = state_dir() / LOG_NAME
    line = f"{datetime.now().isoformat(timespec='seconds')} {message}\n"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags, PRIVATE_MODE), "ab") as stream:  # новый журнал — только владельцу
            stream.write(line.encode("utf-8"))
        if path.stat().st_size > LOG_LIMIT:
            tail = path.read_bytes()[-LOG_LIMIT // 2:]
            write_atomic(path, tail[tail.find(b"\n") + 1:])
    except OSError:
        pass


def _try_lock(stream) -> bool:
    try:
        if WINDOWS:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(stream) -> None:
    try:
        if WINDOWS:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


@contextmanager
def lock(path: Path, wait: float = 10.0):
    """Замок между прогонами. Даёт True, если взят; False — не дождался за `wait` секунд (строка в журнал)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        deadline = time.monotonic() + wait
        taken = _try_lock(stream)
        while not taken and time.monotonic() < deadline:
            time.sleep(0.1)
            taken = _try_lock(stream)
        if not taken:
            log(f"замок {path} занят другим прогоном дольше {wait:g} с — выхожу, ничего не меняю")
        try:
            yield taken
        finally:
            if taken:
                _unlock(stream)


def _keep_mode(path: Path, tmp: Path, mode: int | None) -> None:
    """Права файла: заданные `mode`, иначе как у прежнего файла (0755 остаётся 0755), иначе 0600.
    umask не трогается: временный файл создан с 0600. На Windows прав в этом смысле нет."""
    if WINDOWS:
        return
    if mode is None:
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
        except FileNotFoundError:
            mode = PRIVATE_MODE
    os.chmod(tmp, mode)


def write_atomic(path: Path, data: bytes, mode: int | None = None) -> str | None:
    """Запись через временный файл и os.replace с повтором. None — записано, строка — почему не записано.
    Права — `mode`; без него как у прежнего файла, новый файл — 0600 (только владельцу)."""
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        tmp = Path(name)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        _keep_mode(path, tmp, mode)
        for attempt in range(REPLACE_RETRIES + 1):
            try:
                os.replace(tmp, path)
                return None
            except PermissionError:
                if attempt == REPLACE_RETRIES:
                    raise
                time.sleep(REPLACE_PAUSE)
    except OSError as error:
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass
        return f"не смог записать файл {path}: {error.strerror or error}"
    return None


def safe_name(path: Path) -> str:
    """Имя резервной копии без «:», «\\» и «/»; длинное имя укорачивается с хвостом-отпечатком."""
    name = re.sub(r"[^A-Za-z0-9._-]", "_", str(path))
    if len(name) > SAFE_LIMIT:
        digest = hashlib.sha1(str(path).encode("utf-8")).hexdigest()[:10]
        name = name[-(SAFE_LIMIT - 11):] + "-" + digest
    return name


def _copies(backups: Path, mine: re.Pattern) -> list[Path]:
    """Копии одного файла от старой к новой: метка в имени сортируется как время."""
    if not backups.is_dir():
        return []
    return sorted(p for p in backups.iterdir() if mine.match(p.name))


def backup(path: Path, backups: Path, keep: int = 10) -> Path | None:
    """Копия файла с его правами в папку резервных копий; для каждого файла хранится не больше `keep` копий."""
    if not path.is_file():
        return None
    base = safe_name(path)
    mine = re.compile(re.escape(base) + r"\.(\d{8}-\d{6}-\d{6})$")
    moment = datetime.now()
    newest = _copies(backups, mine)[-1:]
    if newest:  # часы Windows грубые: метка не должна совпасть с прежней или оказаться раньше неё
        last = datetime.strptime(mine.match(newest[0].name).group(1), STAMP)
        moment = max(moment, last + timedelta(microseconds=1))
    target = backups / f"{base}.{moment.strftime(STAMP)}"
    mode = stat.S_IMODE(path.stat().st_mode)
    if write_atomic(target, path.read_bytes(), mode) is not None:  # копия с правами оригинала: 0600 остаётся 0600
        return None
    copies = _copies(backups, mine)
    for old in copies[:-keep] if keep > 0 else copies:
        try:
            old.unlink()
        except OSError:
            pass
    return target


def rel_or_abs(link: Path, target: Path) -> Path:
    """Путь от ссылки к цели: относительный, а для разных дисков Windows — абсолютный."""
    try:
        return Path(os.path.relpath(target, link.parent))
    except ValueError:
        return target


def _junction(link: Path, target: Path) -> bool:
    result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target.absolute())],
                            capture_output=True)
    return result.returncode == 0 and is_link(link)


def _copy(link: Path, target: Path) -> None:
    shutil.copytree(target, link, symlinks=False)
    error = write_atomic(link / COPY_MARK, f"копия {target}\n".encode("utf-8"))
    if error:
        raise OSError(error)


def link_dir(link: Path, target: Path) -> str:
    """Папка `link` смотрит на `target`: "symlink" на Маке и Linux, "junction" на Windows, иначе "copy"."""
    if os.path.lexists(link):
        raise FileExistsError(f"уже есть {link}")
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.environ.get("CODEX_MIRROR_FORCE_COPY") == "1":
        _copy(link, target)
        return "copy"
    if WINDOWS:
        try:
            if _junction(link, target):
                return "junction"
        except OSError:
            pass
    else:
        try:
            os.symlink(rel_or_abs(link, target), link, target_is_directory=True)
            return "symlink"
        except OSError:
            pass
    _copy(link, target)
    return "copy"


def _is_junction(path: Path) -> bool:
    try:
        attributes = getattr(os.lstat(path), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attributes & _REPARSE_POINT) and not path.is_symlink()


def is_link(path: Path) -> bool:
    """Символьная ссылка или связка папок Windows (на Python 3.11 нет Path.is_junction)."""
    return path.is_symlink() or (WINDOWS and _is_junction(path))


def link_points_to(path: Path) -> Path | None:
    """Куда ведёт ссылка или связка; None — это не ссылка."""
    if not is_link(path):
        return None
    try:
        raw = os.readlink(path)
    except OSError:
        return None
    if raw.startswith("\\\\?\\"):
        raw = raw[4:]
    return Path(os.path.normpath(path.parent / raw))


def remove_link(path: Path) -> None:
    """Убрать ссылку или связку, не трогая содержимое цели. Настоящую папку не удаляет никогда."""
    if not is_link(path):
        raise ValueError(f"не ссылка, не удаляю: {path}")
    if _is_junction(path):
        os.rmdir(path)
        return
    try:
        path.unlink()
    except (IsADirectoryError, PermissionError):
        if not WINDOWS:
            raise
        os.rmdir(path)

