"""Shared logical-byte limit. Only the controller writes files, via bounded atomic writes."""
import fcntl
import os
import re
import stat
import tempfile
import threading
from pathlib import Path

MIB = 1024**2
STOP = 1536*MIB
LIMIT = 2048*MIB
RAW_LIMIT = 256*MIB
TEXT_LIMIT = 10*MIB


def project_root(path, cache):
    """Only resume a direct child created by the planner. Never follow redirects."""
    root = Path(path).absolute()
    if (root.parent != cache or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', root.name)
            or root.resolve(strict=True) != root or not root.is_dir()):
        raise ValueError('Expected a project inside the original book cache without symlinks')
    return root


def inventory(*roots):
    """Count each pathname, including hard links, clones, partials and hidden files."""
    total = raw = text = 0
    pending = list(roots)
    while pending:
        p = pending.pop()
        st = p.lstat()
        if stat.S_ISDIR(st.st_mode):
            pending.extend(p.iterdir())
        elif stat.S_ISREG(st.st_mode):
            total += st.st_size
            if p.suffix.lower() in ('.wav', '.pcm', '.aif', '.aiff', '.raw'):
                raw += st.st_size
            if p.suffix.lower() in ('.log', '.json', '.jsonl', '.md', '.txt', '.yaml'):
                text += st.st_size
        else:
            raise ValueError('Unsafe path: ' + str(p))
    return total, raw, text


class Budget:
    """An exclusive, crash-released lease for all books under a common cache.
    External model directories must be read-only throughout the lease.
    """
    def __init__(self, cache, *extra, finishing=False):
        self.cache = Path(cache)
        self.finishing = finishing
        self.roots = (self.cache, *map(Path, extra))
        self.peak = 0
        self._fd = None
        self._mutex = threading.RLock()

    def __enter__(self):
        if self._fd is not None:
            raise RuntimeError('Already locked')
        if self.cache.resolve(strict=True) != self.cache.absolute():
            raise ValueError('Redirected cache')
        fd = os.open(self.cache, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._fd = fd
            self.check(0, finishing=self.finishing)
        except BaseException:
            os.close(fd)
            self._fd = None
            raise
        return self

    def __exit__(self, *_):
        os.close(self._fd)
        self._fd = None

    def check(self, maximum, *, raw=0, text=0, finishing=False):
        if self._fd is None:
            raise RuntimeError('No lease')
        if (self.cache.resolve(strict=True) != self.cache.absolute()
                or not os.path.samestat(os.fstat(self._fd), self.cache.stat())):
            raise ValueError('Book cache changed while locked')
        if any(type(n) is not int or n < 0 for n in (maximum, raw, text)):
            raise ValueError('Missing bound')
        size, pcm, logs = inventory(*self.roots)
        self.peak = max(size, self.peak)
        if size + maximum > LIMIT or (size >= STOP and not finishing):
            raise OSError('Пауза озвучки. Не хватает места в пределах 2 ГиБ.')
        if pcm + raw > RAW_LIMIT or logs + text > TEXT_LIMIT:
            raise OSError('Пауза озвучки. Достигнут предел звука или журналов.')
        return size

    def write(self, dest, data, *, replace=False, finishing=False):
        """Charge both versions at once. Never unlink a previously accepted file."""
        dest = Path(dest)
        if not dest.parent.resolve(strict=True).is_relative_to(self.cache.resolve(strict=True)):
            raise ValueError('Outside book cache')
        if dest.is_symlink() or not isinstance(data, bytes):
            raise ValueError('Unsafe target or unbounded output')
        with self._mutex:
            n = len(data)
            suffix = dest.suffix.lower()
            if suffix not in {'.json', '.flac', '.mp3', '.m4b', '.wav', '.yaml', '.txt'}:
                raise ValueError('Unknown output type')
            if self.finishing and (suffix != '.json' or n > 65536 or not finishing):
                raise ValueError('Only small completion receipts are allowed')
            if not replace and dest.exists():
                raise FileExistsError(dest)
            size = self.check(n, raw=n if suffix == '.wav' else 0,
                              text=n if suffix in ('.json', '.yaml', '.txt') else 0,
                              finishing=finishing)
            fd, name = tempfile.mkstemp(dir=dest.parent, prefix='.part-', suffix=suffix)
            try:
                with os.fdopen(fd, 'wb') as f:
                    if f.write(data) != n:
                        raise OSError('Short write')
                    f.flush()
                    os.fsync(f.fileno())
                self.peak = max(self.peak, size+n)
                if not replace and dest.exists():
                    raise FileExistsError(dest)
                os.replace(name, dest)
            finally:
                Path(name).unlink(missing_ok=True)
