"""Check a local audio signal by decoding into a pipe. No playback or writes."""
import json
import math
import subprocess

import numpy as np


def inspect_audio(path):
    probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-protocol_whitelist', 'file',
                         '-show_streams',
                         '-show_format', '-show_chapters', '-of', 'json', str(path)]))
    stream = next(s for s in probe['streams'] if s['codec_type'] == 'audio')
    sr = int(stream['sample_rate'])
    proc = subprocess.Popen(['ffmpeg', '-nostdin', '-v', 'error', '-protocol_whitelist', 'file',
                             '-i', str(path), '-map', '0:a:0',
                             '-ac', '1', '-ar', str(sr), '-f', 'f32le', '-'], stdout=subprocess.PIPE)
    count = 0
    squares = 0.0
    peak = 0.0
    max_jump = 0.0
    clipped = 0
    nonfinite = 0
    previous = None
    suspects = []
    suspect_count = 0
    quiet_start = None
    long_quiet = []
    # Half-second windows bound memory, even for a ten-hour book.
    while True:
        raw = proc.stdout.read(sr // 2 * 4)
        if not raw:
            break
        if len(raw) % 4:
            raise RuntimeError('Truncated decoded float sample')
        a = np.frombuffer(raw, dtype='<f4')
        nonfinite += int(np.count_nonzero(~np.isfinite(a)))
        if nonfinite:
            proc.kill()
            raise RuntimeError('Nonfinite decoded audio')
        p = float(np.max(np.abs(a)))
        peak = max(peak, p)
        energy = float(np.sum(a.astype(np.float64) ** 2))
        squares += energy
        clipped += int(np.count_nonzero(np.abs(a) >= 0.999))
        d = np.diff(a, prepend=previous if previous is not None else a[0])
        jump = float(np.max(np.abs(d)))
        max_jump = max(max_jump, jump)
        # Strong isolated discontinuity only: ordinary consonants can still
        # trigger this, so it produces a review location, never an auto-repair.
        reference = max(float(np.quantile(np.abs(d), 0.99)), 0.001)
        indices = np.flatnonzero((np.abs(d) > 0.35) & (np.abs(d) > reference * 6))
        if len(indices):
            suspect_count += 1
            if len(suspects) < 50:
                suspects.append({'time_s': round((count + int(indices[0])) / sr, 3), 'max_jump': jump})
        rms = math.sqrt(energy / len(a))
        if rms < 0.00316227766:
            if quiet_start is None:
                quiet_start = count / sr
        elif quiet_start is not None:
            if count / sr - quiet_start >= 8:
                long_quiet.append({'start_s': quiet_start, 'duration_s': count / sr - quiet_start})
            quiet_start = None
        count += len(a)
        previous = float(a[-1])
    if proc.wait() != 0 or count == 0:
        raise RuntimeError('Decode failed or audio is empty')
    if quiet_start is not None and count / sr - quiet_start >= 8:
        long_quiet.append({'start_s': quiet_start, 'duration_s': count / sr - quiet_start})
    return {'path': str(path.resolve()), 'duration_s': count / sr, 'sample_rate': sr,
            'channels': stream.get('channels'), 'sample_peak_dbfs': 20 * math.log10(max(peak, 1e-12)),
            'rms_dbfs': 10 * math.log10(max(squares / count, 1e-24)),
            'samples_at_or_above_0_999': clipped, 'max_sample_jump': max_jump,
            'suspect_windows': suspect_count, 'first_suspect_locations': suspects,
            'quiet_intervals_at_least_8s': long_quiet, 'container_chapters': len(probe.get('chapters', [])),
            'decode_complete': True,
            'limitation': 'Not a listening verdict. Does not prove absence of squeaks, noises, repeated or missing words.'}
