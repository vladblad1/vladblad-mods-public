"""Isolated handoff with fictional receipts. No real voice, cloud client or playback."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1]/'scripts/spoken-book-finish.py'


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Handoff(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.cache = self.home/'Library/Caches/book-narrator'
        self.root = self.cache/'sample'
        self.prod = self.root/'production'
        self.prod.mkdir(parents=True)
        self.plan = self.root/'render-plan.json'
        self.plan.write_text('{"samples":false,"chapters":[{"title":"One","continuation":false}]}')
        plan_hash = digest(self.plan.read_bytes())
        (self.root/'inputs.json').write_text(json.dumps(dict(plan_hash=plan_hash, voice_hash='saved')))
        chapter = json.loads(self.plan.read_bytes())['chapters'][0]
        key = digest(json.dumps(chapter, ensure_ascii=False, sort_keys=True).encode())
        self.clip = self.prod/'clip-01.flac'
        self.clip.write_bytes(b'clip')
        meta = dict(sha256=digest(b'clip'), key=key, voice_hash='saved')
        self.clip.with_suffix('.json').write_text(json.dumps(meta))
        self.audit = self.prod/'audit-01.json'
        self.audit.write_text(json.dumps(dict(meta, status='ok')))
        (self.root/'service-state.json').write_text('{"status":"awaiting-agent-review"}')
        self.book = self.prod/'book.m4b'
        self.book.write_bytes(b'finished book')
        self.receipt = self.prod/'book.json'
        self.receipt.write_text(json.dumps(dict(path=str(self.book), chapters=1, parts=1, frames=48000,
            bytes=13, sha256=digest(self.book.read_bytes()), plan_hash=plan_hash)))
        self.delivered = self.home/'Library/CloudStorage/Books/One/One.m4b'
        self.delivered.parent.mkdir(parents=True)
        self.delivered.write_bytes(self.book.read_bytes())

    def run_check(self, *, target=None, remove=False, ok=True, root=None, reviewed=0):
        cmd = [sys.executable, '-I', '-B', str(SCRIPT), '--root', str(root or self.root),
               '--delivered', str(target or self.delivered)]
        if remove:
            cmd.append('--remove-work')
        if reviewed:
            cmd.extend(['--reviewed', str(reviewed)])
        result = subprocess.run(cmd, env=dict(os.environ, HOME=str(self.home)),
                                capture_output=True, text=True, timeout=10)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('Traceback', result.stderr)
        self.assertTrue(self.book.exists())
        self.assertTrue(self.plan.exists())

    def test_read_only_confirmation_and_wrong_copy(self):
        self.delivered.write_bytes(b'different one')
        self.run_check(ok=False)
        self.delivered.write_bytes(self.book.read_bytes())
        result = self.run_check()
        self.assertEqual(result['sha256'], digest(b'finished book'))
        self.assertFalse(result['removed'])
        self.assertTrue(self.book.is_file())

    def test_destination_is_checked_before_any_copy(self):
        self.delivered.unlink()
        music = self.home/'Music/Audiobooks'
        music.mkdir(parents=True)
        (self.home/'alias').symlink_to(music, target_is_directory=True)
        for path, ok in ((music/'one.m4b', False), (self.home/'alias/one.m4b', False),
                         (self.delivered, True), (self.book, False)):
            with self.subTest(path=path):
                proc = subprocess.run([sys.executable, '-I', '-B', str(SCRIPT), '--root',
                    str(self.root), '--check-destination', str(path)],
                    capture_output=True, env=dict(os.environ, HOME=str(self.home)), timeout=10)
                self.assertEqual(proc.returncode == 0, ok, proc.stderr)
        self.assertFalse(self.delivered.exists())
        self.assertFalse(list(music.iterdir()))
        self.assertTrue(self.book.exists())

    def test_only_confirmed_project_removed(self):
        other = self.cache/'other'
        other.mkdir()
        voice = self.home/'Library/Application Support/OmniVoice/voices/example.wav'
        voice.parent.mkdir(parents=True)
        source = self.home/'Downloads/source.epub'
        source.parent.mkdir()
        for file in (voice, source, other/'book.m4b'):
            file.write_bytes(b'unrelated')
        result = self.run_check(remove=True)
        self.assertTrue(result['removed'])
        self.assertFalse(self.root.exists())
        self.assertEqual(self.delivered.read_bytes(), b'finished book')
        for file in (voice, source, other/'book.m4b'):
            self.assertEqual(file.read_bytes(), b'unrelated')

    def test_refuse_unverified_or_temporary_destinations(self):
        self.run_check(remove=True, ok=False, target=self.book)
        self.delivered.write_bytes(b'different one')
        self.run_check(remove=True, ok=False)
        for folder in ('Music/Audiobooks', 'Downloads', 'Desktop', 'Library/Caches/other',
                       'Library/Mobile Documents/com~apple~CloudDocs/Downloads'):
            path = self.home/folder/'copy.m4b'
            path.parent.mkdir(parents=True)
            path.write_bytes(b'finished book')
            with self.subTest(folder=folder):
                self.run_check(remove=True, target=path, ok=False)
                self.assertEqual(path.read_bytes(), b'finished book')

    def test_busy_job_and_changed_plan_preserved(self):
        fd = os.open(self.root, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.run_check(remove=True, ok=False)
        finally:
            os.close(fd)
        self.plan.write_bytes(self.plan.read_bytes()+b' ')
        self.run_check(remove=True, ok=False)

    def test_missing_or_wrong_audit_preserves_all_parts(self):
        valid = json.loads(self.audit.read_bytes())
        self.audit.unlink()
        self.run_check(remove=True, ok=False)
        for record in ({}, dict(valid, status='failed'), dict(valid, key='changed'),
                       dict(valid, sha256='changed')):
            self.audit.write_text(json.dumps(record))
            self.run_check(remove=True, ok=False)
            self.assertEqual(self.clip.read_bytes(), b'clip')

    def test_neighbor_over_quota_does_not_block_reclaiming_space(self):
        neighbor = self.cache/'other'
        neighbor.mkdir()
        with (neighbor/'log.txt').open('wb') as stream:
            stream.truncate(10*1024**2+1)
        self.assertTrue(self.run_check(remove=True)['removed'])
        self.assertTrue((neighbor/'log.txt').is_file())

    def test_flags_need_explicit_review_before_cleanup(self):
        self.audit.write_text(json.dumps(dict(json.loads(self.audit.read_bytes()), status='review')))
        self.assertEqual(self.run_check()['reviews'], 1)
        self.run_check(remove=True, ok=False)
        self.run_check(remove=True, reviewed=2, ok=False)
        self.assertTrue(self.run_check(remove=True, reviewed=1)['removed'])

    def test_no_repository_or_system_temp_as_durable_storage(self):
        repo = self.home/'repo'
        (repo/'.git').mkdir(parents=True)
        paths = [repo/'saved.m4b', self.home.parent/(self.home.name+'-temporary.m4b')]
        for path in paths:
            with self.subTest(path=path):
                with path.open('xb') as f:
                    f.write(self.book.read_bytes())
                try:
                    self.run_check(target=path, remove=True, ok=False)
                finally:
                    path.unlink()

    def test_unknown_linked_or_unverified_files_stop_before_deletion(self):
        for extra in (self.prod/'reference.wav', self.root/'notes.txt',
                      self.prod/'clip-02.flac', self.prod/'first-chapters.m4b'):
            extra.write_bytes(b'unrelated')
            self.run_check(remove=True, ok=False)
            self.assertEqual(extra.read_bytes(), b'unrelated')
            extra.unlink()
        (self.prod/'render-state.json').symlink_to(self.delivered)
        self.run_check(remove=True, ok=False)
        self.assertEqual(self.delivered.read_bytes(), b'finished book')

    def test_no_redirected_project_or_destination(self):
        fake = self.cache/'fake'
        fake.symlink_to(self.root)
        self.run_check(remove=True, root=fake, ok=False)
        fake.unlink()
        pointer = self.home/'external.m4b'
        pointer.symlink_to(self.book)
        self.run_check(target=pointer, remove=True, ok=False)
        pointer.unlink()
        os.link(self.book, pointer)
        self.run_check(target=pointer, remove=True, ok=False)
