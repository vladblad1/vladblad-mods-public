"""Read-only voice worker. Input is JSON via stdin, output one FLAC via stdout.
Launched by spoken-book-samples under the macOS write/network deny profile.
"""
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import sys
import tempfile


def prepare(job):
    if job['voice'] != 'voxcpm2:saved':
        raise ValueError('Expected a saved VoxCPM2 voice')
    import torch
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.manual_seed(42)
    spec = importlib.util.spec_from_file_location('voice', Path(__file__).with_name('spoken-book-voice.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.prepare(Path(job['reference']), job['voice_hash'])


def main():
    if os.environ.get('SPOKEN_BOOK_WORKER') != 'readonly' or not sys.stdout.buffer:
        raise SystemExit('Start the bounded controller, not the worker')
    import stat
    if not stat.S_ISFIFO(os.fstat(1).st_mode):
        raise SystemExit('Expected a pipe to the controller')
    out = os.fdopen(os.dup(1), 'wb')
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    job = json.load(sys.stdin)
    # Avoid tempfile's probe writes during torch import in the read-only child.
    tempfile.tempdir = job['models']
    import numpy as np
    import soundfile as sf
    from scipy.signal import resample_poly
    speak = prepare(job)
    rate = 24000
    parts, offsets = [], []
    count = 0
    for s in job['spans']:
        audio, sr = speak(s['text'])
        audio = np.asarray(audio, dtype=np.float32).reshape(-1)
        if not (sr//4 < len(audio) <= sr*55) or not np.isfinite(audio).all():
            raise ValueError('Invalid audio or duration')
        if sr != rate:
            d = math.gcd(sr, rate)
            audio = resample_poly(audio, rate//d, sr//d)
        # Remove leading/trailing digital silence only. Keep internal pauses intact.
        active = np.flatnonzero(abs(audio) > max(.0005, abs(audio).max()*.005))
        if len(active) < rate//20:
            raise ValueError('Silent audio')
        audio = audio[max(0,active[0]-rate//12):active[-1]+rate//8]
        n = min(180, len(audio)//2)
        fade = np.linspace(0, 1, n)
        audio[:n] *= fade
        audio[-n:] *= fade[::-1]
        pause = np.zeros(int(rate*.45), dtype='float32')
        parts.extend((audio, pause))
        count += len(audio) + len(pause)
        if count > 600*rate:
            raise ValueError('More than ten minutes')
        offsets.append(count)
    y = np.concatenate(parts)
    if np.mean(y*y) < 1e-8:
        raise ValueError('No voice')
    y *= min(.085 / np.sqrt(np.mean(y*y)), .85 / abs(y).max())
    stream = io.BytesIO()
    sf.write(stream, y, rate, format='FLAC', subtype='PCM_16')
    out.write((json.dumps(offsets)+'\n').encode())
    out.write(stream.getvalue())
    out.close()


if __name__ == '__main__':
    main()
