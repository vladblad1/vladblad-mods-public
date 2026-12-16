"""Text comparison and verified local handoff of an approved audiobook."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import stat


def words(text):
    return re.findall(r'[а-яa-z0-9]+', text.lower().replace('ё', 'е'))


def file_hash(path):
    digest = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def destination(path, *, new):
    """Apply the same policy before copying and before retiring a project."""
    home = Path.home().resolve()
    if (not path.is_absolute() or path.suffix.lower() != '.m4b'
            or path.parent.resolve(strict=True) != path.parent or not path.parent.is_dir()
            or path.is_symlink() or (path.exists() if new else not path.is_file())):
        raise ValueError('Expected an unused M4B path' if new else 'Expected a regular M4B file')
    if any(p.name.casefold() == '.git' or (p/'.git').exists() for p in path.parents):
        raise ValueError('Keep books out of repositories')
    temp = [Path('/tmp'), Path('/var/tmp')]
    temp.extend(Path(os.environ[k]) for k in ('TMPDIR', 'TEMP', 'TMP') if os.environ.get(k))
    for base in temp:
        if base.exists() and path.is_relative_to(base.resolve()):
            # A disposable test home can itself live inside the system temp directory.
            if not (path.is_relative_to(home) and base.resolve() in home.parents):
                raise ValueError('Temporary storage cannot confirm delivery')
    # samefile also catches case variants on case-insensitive macOS volumes.
    for directory in ('Music', 'Downloads', 'Desktop', 'Library/Caches', '.Trash',
                      'Library/Mobile Documents/com~apple~CloudDocs/Downloads'):
        folder = home/directory
        if folder.exists() and any(parent.samefile(folder) for parent in path.parents):
            raise ValueError('Temporary folders and Music cannot confirm permanent delivery')


def check_copy(path, info):
    before = path.lstat()
    if (not stat.S_ISREG(before.st_mode) or before.st_size != info['bytes']
            or file_hash(path) != info['sha256']):
        raise ValueError('File differs from the final M4B receipt')
    after = path.lstat()
    if (not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns
            or before.st_size != after.st_size):
        raise ValueError('File changed during verification')


def verify_parts(production, portions, voice_hash):
    """Match every check to the approved plan and recording as the controller does."""
    reviews = 0
    for i, part in enumerate(portions, 1):
        clip = production/f'clip-{i:02d}.flac'
        receipt = clip.with_suffix('.json')
        audit = production/f'audit-{i:02d}.json'
        if any(p.is_symlink() or not p.is_file() for p in (clip, receipt, audit)):
            raise ValueError(f'Missing or linked portion {i}')
        key = hashlib.sha256(json.dumps(part, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        meta = json.loads(receipt.read_bytes())
        report = json.loads(audit.read_bytes())
        if (meta['key'] != key or meta['voice_hash'] != voice_hash
                or report['status'] not in ('ok', 'review') or report['key'] != key
                or report['sha256'] != meta['sha256'] or file_hash(clip) != meta['sha256']):
            raise ValueError(f'Unverified portion {i}')
        reviews += report['status'] == 'review'
    return reviews


def confirm(root, delivered):
    """Verify a complete export, including its connection to this project."""
    production = root/'production'
    book = production/'book.m4b'
    plan = root/'render-plan.json'
    receipt = production/'book.json'
    inputs = root/'inputs.json'
    state = root/'service-state.json'
    if production.is_symlink() or any(p.is_symlink() or not p.is_file()
                                      for p in (book, plan, receipt, inputs, state)):
        raise ValueError('Missing or redirected production files')
    destination(delivered, new=False)
    if delivered.samefile(book):
        raise ValueError('Delivery must be independent of the project')
    info = json.loads(receipt.read_bytes())
    data = json.loads(plan.read_bytes())
    portions = data['chapters']
    if (not portions or data.get('samples') is not False
            or json.loads(state.read_bytes())['status'] != 'awaiting-agent-review'
            or info['path'] != str(book) or info['parts'] != len(portions)
            or info['chapters'] != sum(not c.get('continuation') for c in portions)
            or info['frames'] <= 0 or info['bytes'] <= 0
            or info['plan_hash'] != file_hash(plan)
            or info['plan_hash'] != json.loads(inputs.read_bytes())['plan_hash']):
        raise ValueError('Project is incomplete or the final receipt differs from the plan')
    check_copy(book, info)
    check_copy(delivered, info)
    info['reviews'] = verify_parts(production, portions, json.loads(inputs.read_bytes())['voice_hash'])
    return info


def remove_work(root, root_fd, delivered, info):
    """Validate the entire inventory before touching it. Never walk or remove a tree."""
    prod = root/'production'
    root_names = {'inputs.json', 'render-plan.json', 'service-state.json'}
    names = {'book.m4b', 'book.json', 'render-state.json', 'verification-state.json',
             'first-chapters.m4b', 'first-chapters.json', 'first-chapters-error.json'}
    for i in range(1, info['parts'] + 1):
        names.update((f'clip-{i:02d}.flac', f'clip-{i:02d}.json', f'audit-{i:02d}.json'))

    def inventory(fd, allowed):
        files = {}
        for name in os.listdir(fd):
            if fd == root_fd and name == 'production':
                continue
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if name not in allowed or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise ValueError(f'Unexpected or linked project item: {name}')
            files[name] = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)
        return files

    def pinned(path, fd):
        if not os.path.samestat(os.fstat(fd), path.lstat()):
            raise ValueError('Project directory changed')

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    prod_fd = os.open('production', flags, dir_fd=root_fd)
    try:
        pinned(prod, prod_fd)
        top = inventory(root_fd, root_names)
        files = inventory(prod_fd, names)
        preview = prod/'first-chapters.m4b'
        if preview.name in files:
            check_copy(preview, json.loads(preview.with_suffix('.json').read_bytes()))
        # Recheck after reading the potentially large clips. Never remove new files.
        check_copy(delivered, info)
        pinned(root, root_fd)
        pinned(prod, prod_fd)
        destination(delivered, new=False)
        if (top != inventory(root_fd, root_names) or files != inventory(prod_fd, names)
                or delivered.samefile(prod/'book.m4b')):
            raise ValueError('Project or delivery changed')
        for name in sorted(files, key=lambda name: name == 'book.m4b'):
            os.unlink(name, dir_fd=prod_fd)
        os.rmdir('production', dir_fd=root_fd)
        for name in top:
            os.unlink(name, dir_fd=root_fd)
        pinned(root, root_fd)
        root.rmdir()
    finally:
        os.close(prod_fd)


@contextmanager
def locked_directory(path):
    """Take the controller's advisory lock without reserving space for new work."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not os.path.samestat(os.fstat(fd), path.lstat()):
            raise ValueError('Directory changed')
        yield fd
    finally:
        os.close(fd)


def main():
    parser = argparse.ArgumentParser(description='Verify a reviewed audiobook at its final location')
    parser.add_argument('--root', required=True, type=Path)
    targets = parser.add_mutually_exclusive_group(required=True)
    targets.add_argument('--check-destination', type=Path, help='Check a prospective filename without writing it')
    targets.add_argument('--delivered', type=Path)
    parser.add_argument('--remove-work', action='store_true',
                        help='Only after approval and confirmed sync, remove this project’s verified work files')
    parser.add_argument('--reviewed', type=int, default=0,
                        help='Number of flagged portions reviewed and accepted before cleanup')
    args = parser.parse_args()
    disk = runpy.run_path(str(Path(__file__).with_name('spoken-book-budget.py')))
    cache = Path.home().resolve()/'Library/Caches/book-narrator'
    try:
        root = disk['project_root'](args.root, cache)
        if args.check_destination is not None:
            if args.remove_work:
                parser.error('--remove-work requires --delivered')
            destination(args.check_destination, new=True)
            print(json.dumps(dict(available=True, removed=False)))
            return
        with locked_directory(root) as fd, locked_directory(cache):
            disk['project_root'](root, cache)
            info = confirm(root, args.delivered)
            if args.remove_work:
                if args.reviewed != info['reviews']:
                    raise ValueError('Review the flagged portions first, then supply --reviewed COUNT')
                remove_work(root, fd, args.delivered, info)
        print(json.dumps(dict(sha256=info['sha256'], bytes=info['bytes'],
                              reviews=info['reviews'], removed=args.remove_work)))
    except (ValueError, TypeError, OSError, RuntimeError, KeyError, AttributeError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
