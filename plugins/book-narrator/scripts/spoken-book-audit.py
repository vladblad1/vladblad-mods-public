"""Audit one saved narration portion. The caller holds the book budget, not TTS.

No output files. The transcript stays in memory. Differences are ASR review
candidates, not confirmed errors or permission to overwrite a recording.
"""
from difflib import SequenceMatcher
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys


HERE = Path(__file__).resolve().parent
FINISH = runpy.run_path(str(HERE / 'spoken-book-finish.py'))
project_root = runpy.run_path(str(HERE / 'spoken-book-budget.py'))['project_root']
AUDIO_PYTHON = Path.home() / 'Library/Application Support/VoiceStudio/runtime/project/.venv/bin/python'
RATE = 24000
LARGE = 8


def _env(root):
    env = dict(os.environ, TMPDIR=str(root), PYTHONDONTWRITEBYTECODE='1')
    env.pop('FFREPORT', None)
    return env


def _inspect(root, audio):
    # Use the existing streaming signal check, also when the scheduler's
    # Python lacks NumPy. The checker CLI would need a second report on disk.
    code = ("import json,runpy,sys; from pathlib import Path; "
            "inspect=runpy.run_path(sys.argv[1])['inspect_audio']; "
            "print(json.dumps(inspect(Path(sys.argv[2])),allow_nan=False))")
    python = str(AUDIO_PYTHON) if AUDIO_PYTHON.is_file() else sys.executable
    result = subprocess.run(
        [python, '-I', '-B', '-c', code, str(HERE / 'spoken-book-check.py'), str(audio)],
        env=_env(root), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL, check=True, timeout=120)
    return json.loads(result.stdout)


def transcriber_path():
    path = Path(os.environ.get('BOOK_NARRATOR_TRANSCRIBER', '')).expanduser()
    if not path.is_absolute() or not path.is_file():
        raise ValueError('Set BOOK_NARRATOR_TRANSCRIBER to the absolute path of your trusted transcribe.py')
    return path


def _transcribe(root, audio):
    result = subprocess.run(
        ['python3', '-B', str(transcriber_path()), str(audio), '--text', '--no-speakers',
         '--priority', 'p3', '--source', 'spoken-book'],
        env=_env(root), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, check=True, timeout=4*3600)
    return result.stdout.decode('utf-8')


def _words(text):
    text = re.sub(r'(?<=\w)\u0301', '', text.lower())
    return FINISH['words'](text.replace('%', ' процентов '))


def _compare(spans, offsets, transcript):
    expected = []
    positions = []
    for n, span in enumerate(spans):
        tokens = _words(span['text'])
        expected.extend(tokens)
        positions.extend([n] * len(tokens))
    heard = _words(transcript)
    if not expected or not heard:
        raise ValueError('No text to compare')
    if len(heard) > 6000:
        raise ValueError('Transcript exceeds ten-minute bounds')
    match = SequenceMatcher(None, expected, heard, autojunk=False)
    issues, minor = [], []
    large = small = 0
    for kind, i, j, k, l in match.get_opcodes():
        if kind == 'equal':
            continue
        # A repeated phrase can align with either its first or second copy.
        size = l - k
        repeat = (kind == 'insert' and size >= 3 and
                  ((k >= size and heard[k-size:k] == heard[k:l]) or
                   heard[l:l+size] == heard[k:l]))
        # Even a short chapter heading or dialogue line matters if it
        # disappears completely. An ordinary single-word mismatch is minor.
        lost_span = (kind == 'delete' and
                     any((n == 0 or positions[n-1] != positions[n]) and
                         (j == len(positions) or positions[j] != positions[n])
                         for n in range(i, j)))
        if not repeat and not lost_span and max(j-i, size) < LARGE:
            small += 1
            if len(minor) < 24:
                minor.append([i, j-i, size, ' '.join(heard[k:l])[:32]])
            continue
        large += 1
        if len(issues) == 12:
            continue
        # Include both adjacent spans for an insertion at a span boundary.
        left = positions[max(0, i-1) if i == j else i]
        right = positions[min(i, len(positions)-1) if i == j else j-1]
        issues.append(dict(kind='repeat' if repeat else kind, lost_span=lost_span, source_word_offset=i,
                           source_count=j-i, heard_count=size, spans=[left, right],
                           start_s=round((offsets[left-1] if left else 0)/RATE, 3),
                           end_s=round(offsets[right]/RATE, 3),
                           expected=' '.join(expected[i:j])[:64],
                           heard=' '.join(heard[k:l])[:64]))
    return dict(source_words=len(expected), asr_words=len(heard),
                similarity=round(match.ratio(), 5), large_differences=large,
                small_differences=small, issues=issues, minor=minor)


def _receipt(root, index):
    plan = root / 'render-plan.json'
    prod = root / 'production'
    receipt = prod / f'clip-{index+1:02d}.json'
    audio = receipt.with_suffix('.flac')
    if (prod.is_symlink() or any(p.is_symlink() or not p.is_file()
                                 for p in (plan, receipt, audio))
            or receipt.stat().st_size > 65536 or audio.stat().st_size > 32*1024**2):
        raise ValueError('Missing, oversized or unsafe file')
    chapter = json.loads(plan.read_bytes())['chapters'][index]
    info = json.loads(receipt.read_bytes())
    key = hashlib.sha256(json.dumps(chapter, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    spans, offsets = chapter['spans'], info['offsets']
    if (info['key'] != key or info['voice'] != chapter['voice']
            or not isinstance(spans, list) or not 0 < len(spans) <= 40
            or not all(isinstance(s['text'], str) and 0 < len(s['text']) <= 220 for s in spans)
            or not isinstance(offsets, list) or len(offsets) != len(spans)
            or any(type(n) is not int for n in offsets)
            or any(a >= b for a, b in zip([0]+offsets, offsets))
            or offsets[-1] > 600*RATE or type(info['duration']) not in (int, float)
            or info['duration'] != round(offsets[-1]/RATE, 3)):
        raise ValueError('Invalid clip receipt or changed plan')
    with audio.open('rb') as f:
        if f.read(4) != b'fLaC' or FINISH['file_hash'](audio) != info['sha256']:
            raise ValueError('Invalid FLAC or SHA256')
    return audio, spans, info


def audit(root: Path, index: int) -> dict:
    """One zero-based portion. Issue spans are zero-based, inclusive.

    Minor rows: source word offset, expected count, heard count, ASR excerpt.
    Counts cover all differences, even if their examples were capped.
    """
    report = dict(status='failed', sha256=None, key=None, similarity=0.0)
    stage = 'receipt'
    try:
        if type(index) is not int or index < 0:
            raise ValueError('Expected a nonnegative clip index')
        root = project_root(root, Path.home().resolve()/'Library/Caches/book-narrator')
        audio, spans, info = _receipt(root, index)
        report.update(sha256=info['sha256'], key=info['key'])
        stage = 'signal'
        s = _inspect(root, audio)
        if (not s['decode_complete'] or s['sample_rate'] != RATE or s['channels'] != 1
                or s['duration_s'] != info['offsets'][-1]/RATE):
            raise ValueError('Decoded audio differs from receipt')
        warning = (s['samples_at_or_above_0_999'] > 0 or s['suspect_windows'] > 0
                   or bool(s['quiet_intervals_at_least_8s']) or s['rms_dbfs'] < -90)
        report['signal'] = dict(warning=warning, clipped=s['samples_at_or_above_0_999'],
                                jumps=s['suspect_windows'],
                                times=[a['time_s'] for a in s['first_suspect_locations'][:6]],
                                pauses=s['quiet_intervals_at_least_8s'][:6])
        stage = 'transcription'
        transcript = _transcribe(root, audio)
        stage = 'comparison'
        report.update(_compare(spans, info['offsets'], transcript))
        stage = 'recheck'
        if _receipt(root, index) != (audio, spans, info):
            raise ValueError('Recording changed during verification')
        review = warning or report['large_differences'] or report['similarity'] < 0.8
        report['status'] = 'review' if review else 'ok'
    except (ValueError, TypeError, KeyError, IndexError, OSError, subprocess.SubprocessError) as err:
        report['error'] = f'{stage}: {type(err).__name__}: {str(err)[:180]}'
    return report
