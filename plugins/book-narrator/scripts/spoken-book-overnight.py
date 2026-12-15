"""Run a finite, resumable sequence of isolated Vox portions. Never opens an audio device."""
import argparse
from concurrent.futures import ThreadPoolExecutor, wait
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import signal
import sqlite3
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
CACHE = Path.home()/'Library/Caches/book-narrator'
SAM = runpy.run_path(str(HERE/'spoken-book-samples.py'))
CHECK = runpy.run_path(str(HERE/'spoken-book-audit.py'))
Budget = SAM['disk'].Budget
VOICE = CHECK['AUDIO_PYTHON']
ADMISSION = Path(os.environ.get('BOOK_NARRATOR_ADMISSION', '')).expanduser()


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def write(budget, destination, /, **data):
    """The renderer's 'path' belongs to the JSON, never to the writer's arguments."""
    budget.write(destination, SAM['encode'](data), replace=True, finishing=True)


def blocked(active=False):
    if b'AC Power' not in subprocess.check_output(['/usr/bin/pmset', '-g', 'batt']):
        return 'Жду подключения к питанию.'
    pressure = int(subprocess.check_output(['/usr/sbin/sysctl', '-n', 'kern.memorystatus_vm_pressure_level']))
    if pressure >= (4 if active else 2):
        return 'Жду освобождения памяти.'
    return ''


def preview_end(chapters, done):
    # Never truncate a chapter or export the front matter alone.
    boundaries = [i for i, c in enumerate(chapters) if not c.get('continuation')]
    complete = [j for i, j in zip(boundaries, boundaries[1:]) if j <= done
                and re.match(r'^Глава\s+\d', chapters[i]['title'])]
    return max(complete[:3], default=0)


class Pause(Exception):
    pass


class Book:
    def __init__(self, args):
        self.args = args
        self.root = args.root.resolve(strict=True)
        self.prod = self.root/'production'
        self.plan = self.root/'render-plan.json'
        self.state = self.root/'service-state.json'
        if (not self.root.is_relative_to(CACHE.resolve()) or self.root == CACHE.resolve()
                or self.prod.is_symlink() or not self.prod.is_dir() or self.plan.is_symlink()):
            raise ValueError('Unsafe book folder')
        self.count = [p for p in args.count if p.exists()]
        self.chapters = read(self.plan)['chapters']
        self.total = len(self.chapters)

    def validate(self):
        if digest(self.plan) != self.args.plan_hash or digest(SAM['REFERENCE']) != self.args.voice_hash:
            raise ValueError('Изменился план или образец голоса')
        if (not self.chapters or read(self.plan).get('samples') is not False
                or self.chapters[0].get('continuation')
                or any(c.get('voice') != 'voxcpm2:saved' or not 0 < len(c['spans']) <= 40
                       or any(not 0 < len(s['text']) <= 220 or s['text'].lstrip().startswith('(')
                              for s in c['spans']) for c in self.chapters)):
            raise ValueError('Недопустимый план книги')

    def bind(self, *, readonly=False):
        """Pin both inputs across process restarts, including a manual resume."""
        path = self.root/'inputs.json'
        wanted = dict(plan_hash=self.args.plan_hash, voice_hash=self.args.voice_hash,
                      profile=hashlib.sha256(SAM['VOICE_ID'].encode()).hexdigest())
        with self.budget() as budget:
            if path.exists():
                if path.is_symlink() or read(path) != wanted:
                    raise ValueError('Use a new project for a new voice or plan')
            elif any(self.prod.glob('clip-*')):
                raise ValueError('Cannot verify the original voice for existing clips')
            elif not readonly:
                budget.write(path, SAM['encode'](wanted))

    def budget(self, *, finishing=False):
        return Budget(CACHE, *self.count, finishing=finishing)

    def state_in(self, b, status, **fields):
        rendered = read(self.prod/'render-state.json')['chapter_indices']
        seconds = sum(read(self.prod/f'clip-{i+1:02d}.json')['seconds'] for i in rendered)
        old = read(self.state) if self.state.exists() else {}
        write(b, self.state, status=status, active_elapsed_s=round(seconds, 3),
              peak_bytes=max(old.get('peak_bytes', 0), b.peak, fields.pop('peak', 0)),
              peak_gib=max(old.get('peak_gib', 0), fields.pop('ram', 0)), **fields)

    def status(self, status, **fields):
        with self.budget(finishing=True) as b:
            self.state_in(b, status, **fields)

    def deadline(self):
        if time.time() >= self.args.until:
            raise TimeoutError('Истёк срок ночного задания. Готовые части сохранены.')

    def take(self, i):
        # Only the audio child inherits the exclusive admission descriptor.
        lease = runpy.run_path(str(ADMISSION))['TTSLease']()
        def guard():
            self.deadline()
            reason = blocked(active=True)
            if reason or lease.should_yield():
                raise Pause(reason or 'Уступаю место расшифровке.')
        def progress(b, done, status):
            write(b, self.prod/'render-state.json', chapter_indices=done)
            if status == 'running':
                self.state_in(b, 'running', running_since=time.time())
            elif status != 'failed':
                self.state_in(b, 'auditing')
        try:
            reason = blocked()
            if reason or not lease.acquire():
                raise Pause(reason or 'Сейчас идёт расшифровка.')
            SAM['run'](self.root, self.root, [i], lease=lease, guard=guard,
                       timeout=1200, progress=progress, count=self.count, voice_hash=self.args.voice_hash)
        except Pause as exc:
            self.status('waiting', note=str(exc))
            print('BOOK_YIELD', flush=True)
        finally:
            lease.close()

    def render(self, i):
        cmd = [sys.executable, '-B', '-I', str(HERE/'memory-soak.py'),
               '--minutes', '22', '--limit-gb', '20', '--max-heavy', '1', '--',
               str(VOICE), '-B', '-I', str(Path(__file__).resolve()), *sys.argv[1:], '--take', str(i)]
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        log = p.stdout.decode(errors='replace')
        if p.returncode and (self.prod/f'clip-{i+1:02d}.flac').exists():
            raise ValueError(f'Часть {i+1}. Сбой проверки памяти после записи. Проверьте её перед продолжением.')
        if 'BOOK_YIELD' in log.splitlines():
            raise Pause(read(self.state).get('note', 'Жду освобождения памяти.'))
        if p.returncode or not all((self.prod/f'clip-{i+1:02d}.{s}').is_file() for s in ('flac','json')):
            raise RuntimeError(f'Часть {i+1}. Запись не подтверждена. '+log[-350:])
        ram = re.search(r'пик ([0-9.]+) ГБ', log)
        self.status('auditing', ram=float(ram[1]) if ram else 0)

    def audit(self, i):
        path = self.prod/f'audit-{i+1:02d}.json'
        with self.budget() as b:
            _, _, meta = CHECK['_receipt'](self.root, i)
            if meta.get('voice_hash') != self.args.voice_hash:
                raise ValueError('Recording is from a different voice')
            if path.exists():
                report = read(path)
                if (report.get('status') in ('review','ok')
                        and all(report[k] == meta[k] for k in ('sha256','key'))):
                    return
            self.state_in(b, 'auditing')
            # The transcriber can keep the original and two sets of repair windows.
            b.check(144*1024**2, raw=128*1024**2)
            with ThreadPoolExecutor(max_workers=1) as pool:
                check = pool.submit(CHECK['audit'], self.root, i)
                while not wait([check], timeout=2).done:
                    try:
                        b.check(0, finishing=True)
                    except FileNotFoundError:
                        # An ASR scratch file was removed during the walk.
                        continue
                report = check.result()
            write(b, path, **report)
            if report['status'] not in ('review','ok'):
                raise RuntimeError(f'Часть {i+1}. '+report.get('error','Ошибка проверки'))
            write(b, self.prod/'verification-state.json', chapters_total=self.total, chapters_transcribed=i+1)
            self.state_in(b, 'auditing')

    def assemble(self, prefix=None):
        target = self.prod/('first-chapters.m4b' if prefix else 'book.m4b')
        receipt = target.with_suffix('.json')
        if target.exists():
            info = read(receipt)
            if (target.is_symlink() or receipt.is_symlink() or info.get('path') != str(target)
                    or info.get('parts') != (prefix or self.total) or info.get('plan_hash') != self.args.plan_hash
                    or info.get('bytes') != target.stat().st_size or info.get('sha256') != digest(target)):
                raise ValueError('Изменился собранный файл или план')
            return
        self.status('assembling' if not prefix else 'waiting', note='Собираю первые главы.' if prefix else '')
        cmd = [sys.executable, '-I', '-B', str(HERE/'spoken-book-render.py'), '--assemble',
               '--plan', str(self.plan), '--out', str(self.prod), '--models', str(self.root)]
        for path in self.count:
            cmd.extend(['--count', str(path)])
        if prefix:
            cmd.extend(['--prefix', str(prefix)])
        out = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if out.returncode:
            raise RuntimeError('Ошибка сборки. '+out.stderr.decode(errors='replace')[-350:])
        info = json.loads(out.stdout)
        if (target.is_symlink() or info.get('path') != str(target) or not target.is_file()
                or info.get('bytes') != target.stat().st_size or info['bytes'] <= 0
                or digest(self.plan) != self.args.plan_hash):
            raise ValueError('Результат сборки не совпадает с файлом или планом')
        info.update(sha256=digest(target), parts=prefix or self.total, plan_hash=self.args.plan_hash)
        with self.budget(finishing=True) as b:
            write(b, receipt, **info)
            self.state_in(b, 'auditing' if prefix else 'awaiting-agent-review', peak=info['peak'])

    def run(self):
        self.validate()
        preview = self.prod/'first-chapters.m4b'
        third = preview_end(self.chapters, self.total)
        def offer_preview(done):
            if not done or done >= self.total or preview.exists():
                return
            end = preview_end(self.chapters, done)
            if not end or (end < third and time.time() < self.args.preview_at):
                return
            failure = self.prod/'first-chapters-error.json'
            attempts = read(failure).get('attempts', 0) if failure.exists() else 0
            if attempts >= 3:
                return
            try:
                self.assemble(end)
            except (RuntimeError, OSError, TypeError, ValueError, KeyError, subprocess.SubprocessError) as exc:
                # Only the optional preview is isolated. Never replace a valid
                # receipt with an error or suppress a failed final assembly.
                with self.budget(finishing=True) as b:
                    write(b, failure, error=str(exc)[:400], attempts=attempts+1, parts=end,
                          audio_exists=preview.is_file())
        for i in range(self.total):
            failures = 0
            while True:
                self.deadline()
                try:
                    reason = blocked()
                    if reason:
                        raise Pause(reason)
                    if not (self.prod/f'clip-{i+1:02d}.flac').exists():
                        self.render(i)
                    self.audit(i)
                    break
                except Pause as exc:
                    if not blocked():
                        offer_preview(i)
                    self.status('waiting', note=str(exc))
                except (RuntimeError, BlockingIOError) as exc:
                    failures += 1
                    if failures >= 3:
                        raise
                    self.status('waiting', note='Повторю через минуту. '+str(exc)[:250])
                time.sleep(60)
            offer_preview(i+1)
        self.validate()
        self.assemble()
        self.status('awaiting-agent-review')


def prerequisites():
    """Check file locations only. Do not execute external tools or load models."""
    missing = []
    try:
        CHECK['transcriber_path']()
    except ValueError:
        missing.append('BOOK_NARRATOR_TRANSCRIBER')
    if not ADMISSION.is_absolute() or not ADMISSION.is_file():
        missing.append('BOOK_NARRATOR_ADMISSION')
    voice = runpy.run_path(str(HERE/'spoken-book-voice.py'))
    for label, path in [('VoiceStudio Python', VOICE), ('OmniVoice Python', SAM['VOX_PYTHON']),
                        ('VoiceStudio engine', voice['ENGINE']), ('VoiceStudio lock', voice['LOCK']),
                        ('OmniVoice profiles', voice['SUPPORT']/'OmniVoice/omnivoice.db'),
                        ('macOS sandbox', Path('/usr/bin/sandbox-exec'))]:
        if not path.is_file():
            missing.append(label)
    for name in ('config.json', 'tokenizer.json', 'tokenizer_config.json',
                 'special_tokens_map.json', 'model.safetensors', 'audiovae.pth'):
        if not (voice['SNAPSHOT']/name).is_file():
            missing.append('VoxCPM2/' + name)
    for command in ('ffmpeg', 'ffprobe', 'python3'):
        if not shutil.which(command):
            missing.append(command)
    ref = SAM['REFERENCE']
    if not SAM['VOICE_ID'] or ref.is_symlink() or not ref.is_file() or not 0 < ref.stat().st_size <= 2**20:
        missing.append('BOOK_NARRATOR_VOICE_ID (saved WAV)')
    return missing


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--check', action='store_true', help='Read-only file and input checks')
    parser.add_argument('--plan-hash')
    parser.add_argument('--voice-hash')
    parser.add_argument('--until', type=int, help='Stop starting new work at this Unix time')
    parser.add_argument('--preview-at', type=int, help='Allow an early preview at this Unix time')
    parser.add_argument('--take', type=int, help=argparse.SUPPRESS)
    parser.add_argument('--count', type=Path, action='append', default=[])
    args = parser.parse_args()
    os.umask(0o077)
    def stop(*_):
        raise SystemExit(143)
    signal.signal(signal.SIGTERM, stop)
    book = Book(args)
    missing = prerequisites()
    if missing:
        parser.error('Missing prerequisites: ' + ', '.join(missing))
    if args.check:
        args.plan_hash, args.voice_hash = digest(book.plan), digest(SAM['REFERENCE'])
        SAM['validate_reference'](args.voice_hash)
        try:
            runpy.run_path(str(HERE/'spoken-book-voice.py'))['_profile'](SAM['REFERENCE'], args.voice_hash)
        except (OSError, ValueError, sqlite3.Error) as exc:
            parser.error(f'Cannot use the selected voice profile: {exc}')
        book.validate()
        book.bind(readonly=True)
        print(json.dumps(dict(plan_hash=args.plan_hash, voice_hash=args.voice_hash,
                              portions=book.total)))
        return
    if not args.plan_hash or not args.voice_hash or not args.until:
        parser.error('Provide --plan-hash, --voice-hash and --until after --check')
    if args.preview_at is None:
        args.preview_at = args.until
    SAM['validate_reference'](args.voice_hash)
    book.validate()
    if args.take is not None:
        if not (book.root/'inputs.json').is_file() or not 0 <= args.take < book.total:
            parser.error('Start the controller for this project')
        book.bind(readonly=True)
        book.take(args.take)
        return
    fd = os.open(book.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        book.bind()
        try:
            book.run()
        except Exception as exc:
            book.status('needs-attention', error=str(exc)[:500])
            raise
    finally:
        os.close(fd)


if __name__ == '__main__':
    main()
