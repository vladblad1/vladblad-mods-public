#!/usr/bin/env python3
"""Assemble local FLAC portions into a chaptered M4B without playback."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import time


def assemble(args):
    """Mux approved FLACs once, without letting the encoder write anywhere else."""
    disk = runpy.run_path(str(Path(__file__).with_name('spoken-book-budget.py')))
    cache = Path.home().resolve()/'Library/Caches/book-narrator'
    root = disk['project_root'](args.out.parent, cache)
    prod = root/'production'
    if (args.out.absolute() != prod or prod.is_symlink() or not prod.is_dir()
            or args.plan.is_symlink() or args.plan.absolute() != root/'render-plan.json'):
        raise ValueError('Expected production and render-plan.json inside the book cache')
    models = args.models.resolve(strict=True)
    extra = [] if models.is_relative_to(cache.resolve()) else [models]
    prefix = getattr(args, 'prefix', None)
    target = prod/('first-chapters.m4b' if prefix is not None else 'book.m4b')
    def label(text):
        text = ' '.join(str(text).split())
        return ''.join(('\\' if c in '\\=;#' else '')+c for c in text)

    with disk['Budget'](cache, *extra, *getattr(args, 'count', ())) as budget:
        if target.exists():
            raise FileExistsError(target)
        plan = json.loads(args.plan.read_bytes())
        chapters = plan['chapters']
        if prefix is not None:
            if not 0 < prefix < len(chapters) or chapters[prefix].get('continuation'):
                raise ValueError('Preview must end at a completed chapter')
            chapters = chapters[:prefix]
            plan['title'] += ' · Начало книги'
        if not chapters:
            raise ValueError('Empty plan')
        files = []
        groups = []
        frames = 0
        for i, ch in enumerate(chapters, 1):
            path = prod/f'clip-{i:02d}.flac'
            meta = json.loads(path.with_suffix('.json').read_bytes())
            key = hashlib.sha256(json.dumps(ch, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            n = meta['offsets'][-1]
            if (meta['key'] != key or type(n) is not int or not 0 < n <= 600*24000
                    or path.stat().st_size > 32*1024**2
                    or hashlib.sha256(path.read_bytes()).hexdigest() != meta['sha256']):
                raise ValueError(f'Invalid receipt for portion {i}')
            files.append("file '"+path.name+"'\n")
            if not ch.get('continuation'):
                groups.append((frames, label(ch.get('title') or f'№ {i}')))
            elif i == 1:
                raise ValueError('Missing first chapter')
            frames += n
        tags = [';FFMETADATA1\n', 'title='+label(plan['title'])+'\n']
        for j, (start, title) in enumerate(groups):
            end = groups[j+1][0] if j+1 < len(groups) else frames
            tags.append(f'[CHAPTER]\nTIMEBASE=1/24000\nSTART={start}\nEND={end}\ntitle={title}\n')
        # AAC at 96 kbit/s. Reserve 128 Kibit/s plus container overhead.
        cap = 1024**2 + math.ceil(frames/24000*16384)
        listing = ''.join(files).encode()
        budget.check(cap+len(listing), text=len(listing))
        env = {k: v for k, v in os.environ.items() if k != 'FFREPORT'}
        with tempfile.TemporaryDirectory(dir=prod, prefix='.mux-') as tmp:
            output = Path(tmp)/target.name
            output.touch(mode=0o600)
            manifest = prod/(Path(tmp).name+'.txt')
            budget.write(manifest, listing)
            try:
                budget.check(cap)
                profile = ('(version 1)(allow default)(deny network*)(deny file-write*)'
                           '(allow file-write* (literal '+json.dumps(str(output), ensure_ascii=False)+'))')
                # RLIMIT_FSIZE applies before the first byte, even on encoder failure.
                runner = ('import os,resource,sys; n=int(sys.argv[1]); '
                          'resource.setrlimit(resource.RLIMIT_FSIZE,(n,n)); os.execv(sys.argv[2],sys.argv[2:])')
                cmd = ['/usr/bin/sandbox-exec','-p',profile,sys.executable,'-I','-B','-c',runner,
                       str(cap),shutil.which('ffmpeg'),'-v','error','-xerror','-y','-nostdin',
                       '-f','concat','-safe','1','-protocol_whitelist','file','-i',str(manifest),
                       '-f','ffmetadata','-i','pipe:0','-map','0:a:0','-map_metadata','1',
                       '-map_chapters','1','-c:a','aac','-threads','1','-b:a','96k','-f','ipod',str(output)]
                timeout = max(90, 60+frames/24000/4)
                deadline = time.monotonic()+timeout
                with subprocess.Popen(cmd, stdin=subprocess.PIPE, env=env,
                                      stderr=subprocess.DEVNULL,stdout=subprocess.DEVNULL) as encoder:
                    try:
                        body = ''.join(tags).encode()
                        while True:
                            try:
                                encoder.communicate(input=body, timeout=2)
                                break
                            except subprocess.TimeoutExpired:
                                if time.monotonic() > deadline:
                                    raise TimeoutError('Encoding timed out')
                                body = None
                                budget.check(max(0,cap-output.stat().st_size), finishing=True)
                        if encoder.returncode:
                            raise RuntimeError('Encoding failed or reserved size exceeded')
                    finally:
                        if encoder.poll() is None:
                            encoder.kill()
                budget.check(0, finishing=True)
                probe = json.loads(subprocess.check_output(['ffprobe','-v','error','-show_format',
                        '-show_chapters','-of','json',str(output)],env=env,
                        stderr=subprocess.DEVNULL,timeout=30))
                if (abs(float(probe['format']['duration'])-frames/24000) > .15
                        or len(probe['chapters']) != len(groups)
                        or any(abs(float(c['start_time'])-g[0]/24000) > .1
                               for c,g in zip(probe['chapters'], groups))):
                    raise ValueError('Duration or chapter boundaries differ from source')
                subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-i',str(output),
                                '-map','0:a:0','-f','null','-'],check=True,env=env,
                               stderr=subprocess.DEVNULL,stdout=subprocess.DEVNULL,timeout=timeout)
                if target.exists():
                    raise FileExistsError(target)
                os.rename(output, target)
            finally:
                manifest.unlink(missing_ok=True)
        print(json.dumps(dict(chapters=len(groups), frames=frames, bytes=target.stat().st_size,
                              peak=budget.peak, path=str(target))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--plan', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--assemble', action='store_true', required=True)
    ap.add_argument('--prefix', type=int, help='Preview the first N portions ending at a chapter boundary')
    ap.add_argument('--count', type=Path, action='append', default=[], help='Additional directory to count')
    ap.add_argument('--models', type=Path, required=True)
    assemble(ap.parse_args())


if __name__ == '__main__':
    def stop(_signum, _frame):
        raise SystemExit(143)

    signal.signal(signal.SIGTERM, stop)
    main()
