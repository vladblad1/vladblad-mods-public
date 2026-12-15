"""Render one saved VoxCPM2 portion from the bounded book controller.

The worker can only return audio over a pipe. The parent owns disk writes.
"""
from contextlib import suppress
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import time

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('budget', HERE/'spoken-book-budget.py')
disk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(disk)
CACHE = Path.home()/'Library/Caches/book-narrator'
PROFILE = '(version 1)(allow default)(deny network*)(deny file-write*)(allow file-write* (literal "/dev/null"))'
MAX_OUTPUT = 32*disk.MIB
MAX_JOB = 64*1024
MAX_HEADER = 1024
WORKER_TIMEOUT = 600
SAMPLE_RATE = 24000
MAX_FRAMES = 600*SAMPLE_RATE
VOICE_ID = os.environ.get('BOOK_NARRATOR_VOICE_ID', '')
VOICES = Path.home()/'Library/Application Support/OmniVoice/voices'
REFERENCE = (VOICES/(VOICE_ID + '.wav') if re.fullmatch(r'[A-Za-z0-9_-]{1,128}', VOICE_ID)
             else VOICES/'<set BOOK_NARRATOR_VOICE_ID>.wav')
VOX_PYTHON = Path.home()/'Library/Application Support/OmniVoice/engines/voxcpm2/voxcpm2/.venv/bin/python'


def validate_reference(voice_hash):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', VOICE_ID):
        raise ValueError('Set BOOK_NARRATOR_VOICE_ID to a saved profile ID')
    if (REFERENCE.is_symlink() or not REFERENCE.is_file()
            or not 0 < REFERENCE.stat().st_size <= 2**20):
        raise ValueError('Expected a saved WAV profile of up to 1 MiB')
    if hashlib.sha256(REFERENCE.read_bytes()).hexdigest() != voice_hash:
        raise ValueError('The saved voice has changed')


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()


def capture(job, budget, *, lease=None, guard=None, timeout=None):
    """Bound the input, output and elapsed time without writing child logs."""
    env = dict(HOME=str(Path.home()), PATH=os.defpath,
               LANG='en_US.UTF-8', HF_HUB_OFFLINE='1', OMP_NUM_THREADS='1',
               VECLIB_MAXIMUM_THREADS='1', OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1',
               TOKENIZERS_PARALLELISM='false', HF_HUB_DISABLE_TELEMETRY='1',
               TRANSFORMERS_OFFLINE='1', PYTHONDONTWRITEBYTECODE='1',
               SPOKEN_BOOK_WORKER='readonly')
    if job['voice'] != 'voxcpm2:saved':
        raise ValueError('Expected a saved VoxCPM2 voice')
    env['VOXCPM_MPS_DTYPE'] = 'float32'
    env['OS_ACTIVITY_MODE'] = 'disable'
    cmd = ['/usr/bin/sandbox-exec', '-p', PROFILE, str(VOX_PYTHON),
           '-B', '-I', str(HERE/'spoken-book-worker.py')]
    request = memoryview(encode(job))
    if len(request) > MAX_JOB:
        raise ValueError('Voice request too large')
    data = bytearray()
    start = time.monotonic()
    budget.check(MAX_OUTPUT)
    if guard:
        guard()
    options = {'pass_fds':lease.fds()} if lease else {}
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env=env, cwd=job['models'],
                          **options,
                          start_new_session=True) as proc, selectors.DefaultSelector() as pipe:
        try:
            os.set_blocking(proc.stdin.fileno(), False)
            os.set_blocking(proc.stdout.fileno(), False)
            pipe.register(proc.stdin, selectors.EVENT_WRITE)
            pipe.register(proc.stdout, selectors.EVENT_READ)
            last = start
            while pipe.get_map():
                now = time.monotonic()
                remaining = (WORKER_TIMEOUT if timeout is None else timeout) - (now - start)
                if remaining <= 0:
                    raise TimeoutError('Voice timeout')
                if now - last >= 2:
                    budget.check(MAX_OUTPUT)
                    if guard:
                        guard()
                    last = now
                for key, event in pipe.select(min(1, remaining)):
                    stream = key.fileobj
                    try:
                        if event == selectors.EVENT_WRITE:
                            request = request[os.write(key.fd, request):]
                            if not request:
                                pipe.unregister(stream)
                                stream.close()
                            continue
                        block = os.read(key.fd, 65536)
                    except BlockingIOError:
                        continue
                    if not block:
                        pipe.unregister(stream)
                    elif len(block) + len(data) > MAX_OUTPUT:
                        raise ValueError('Voice output too large')
                    else:
                        data.extend(block)
            code = proc.wait(timeout=max(0, min(10, (WORKER_TIMEOUT if timeout is None else timeout) - (time.monotonic() - start))))
            if code:
                raise RuntimeError(f'Voice failed: {job["voice"]} (exit {code})')
        finally:
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
    newline = data.find(b'\n', 0, MAX_HEADER)
    if newline < 0:
        raise ValueError('Incomplete portion')
    offsets = json.loads(data[:newline])
    payload = bytes(memoryview(data)[newline+1:])
    if (not isinstance(offsets, list) or len(offsets) != len(job['spans'])
            or not offsets or any(type(offset) is not int for offset in offsets)
            or offsets[-1] > MAX_FRAMES
            or any(a >= b for a, b in zip([0]+offsets, offsets))
            or not payload.startswith(b'fLaC')):
        raise ValueError('Invalid portion framing')
    return payload, offsets


def read_portion(payload, frames):
    import soundfile as sf

    with sf.SoundFile(io.BytesIO(payload)) as stream:
        if (not 0 < frames <= MAX_FRAMES or stream.frames != frames
                or stream.samplerate != SAMPLE_RATE or stream.channels != 1
                or stream.format != 'FLAC'):
            raise ValueError('Invalid audio format or length')
        audio = stream.read(frames=frames, dtype='float32')
    if len(audio) != frames:
        raise ValueError('Incomplete audio')
    return audio


def run(root, models, only, *, voice_hash, guard, lease, timeout=None, progress=None, count=()):
    validate_reference(voice_hash)
    root = root.resolve(strict=True)
    models = models.resolve(strict=True)
    if not root.is_relative_to(CACHE.resolve()) or root == CACHE.resolve():
        raise ValueError('Use a dedicated subdirectory inside the book cache')
    extra = [] if models.is_relative_to(CACHE.resolve()) else [models]
    with disk.Budget(CACHE,*extra,*count) as budget:
        prod = root/'production'
        prod.mkdir(exist_ok=True)
        if prod.is_symlink():
            raise ValueError('Unsafe output')
        plan = json.loads((root/'render-plan.json').read_bytes())
        chapters = plan['chapters']
        if plan.get('samples') is not False or len(only) != 1:
            raise ValueError('One book portion per run')
        if not set(only).issubset(range(len(chapters))):
            raise ValueError('Bad index')
        started = time.monotonic()
        done = []
        queued = []
        def state(status, *, finishing=False):
            if progress is not None:
                progress(budget, sorted(done), status)
                return
            budget.write(prod/'render-state.json', encode(dict(chapter_indices=sorted(done))),
                         replace=True, finishing=finishing)
            budget.write(root/'service-state.json',encode(dict(status=status,
                         active_elapsed_s=time.monotonic()-started)),replace=True, finishing=finishing)
        for i,ch in enumerate(chapters):
            stem = prod/f'clip-{i+1:02d}'
            result = stem.with_suffix('.flac')
            receipt = stem.with_suffix('.json')
            key = hashlib.sha256(encode(ch)).hexdigest()
            if result.exists():
                if not receipt.is_file():
                    raise ValueError('Recording without receipt. Preserve for review.')
                info = json.loads(receipt.read_bytes())
                if (info['key'] != key or info.get('voice_hash') != voice_hash
                        or result.stat().st_size > MAX_OUTPUT or
                        hashlib.sha256(result.read_bytes()).hexdigest()!=info['sha256']):
                    raise ValueError('Mismatched recording. Preserve for review.')
                done.append(i)
                continue
            if i not in only:
                continue
            pending = receipt.exists()
            if pending and json.loads(receipt.read_bytes()).get('key') != key:
                raise ValueError('Pending receipt differs from plan. Preserve for review.')
            voice = ch['voice']
            if voice != 'voxcpm2:saved':
                raise ValueError('Expected a saved VoxCPM2 voice')
            if not 0<len(ch['spans'])<=40 or not all(0<len(s['text'])<=220 for s in ch['spans']):
                raise ValueError('Empty or oversize portion')
            queued.append((i, ch, voice, result, receipt, key, pending))
        for i, ch, voice, result, receipt, key, pending in queued:
            job = dict(voice=voice, spans=[{'text': s['text']} for s in ch['spans']],
                       models=str(models), reference=str(REFERENCE), voice_hash=voice_hash)
            t = time.monotonic()
            try:
                state('running')
                payload, offsets = capture(job,budget,guard=guard,lease=lease,timeout=timeout)
                audio = read_portion(payload, offsets[-1])
                info = dict(sha256=hashlib.sha256(payload).hexdigest(),key=key,offsets=offsets,
                            duration=round(len(audio)/SAMPLE_RATE,3),seconds=round(time.monotonic()-t,3),
                            peak=float(abs(audio).max()),voice=voice,voice_hash=voice_hash)
                meta = encode(info)
                budget.check(len(payload)+len(meta)+8192, text=len(meta)+8192)
                budget.write(receipt, meta, replace=pending)
                budget.write(result, payload, finishing=True)
                done.append(i)
                print(i+1,voice,info['duration'],info['seconds'],budget.peak,flush=True)
            except BaseException:
                with suppress(OSError, ValueError):
                    state('failed', finishing=True)
                raise
        state('rendered' if len(done)==len(chapters) else 'paused', finishing=True)
        print('Peak bytes',budget.peak,flush=True)
