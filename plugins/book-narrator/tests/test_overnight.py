"""Exercise progress and admission without the speech engine, speakers or network."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


def load(script):
    spec = importlib.util.spec_from_file_location('book', Path(__file__).resolve().parents[1]/'scripts'/script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


night = load('spoken-book-overnight.py')
dashboard = load('spoken-book-dashboard.py')


class NightTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name).resolve()
        self.root = self.cache/'book'
        self.prod = self.root/'production'
        self.prod.mkdir(parents=True)
        patcher = patch.object(night, 'CACHE', self.cache)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.chapters = [dict(title=t, continuation=more, spans=[dict(text='Рассказываю.')],
                              voice='voxcpm2:saved') for t, more in (
            ('Предисловие', False), ('Глава 1. Начало', False),
            ('Глава 1. Начало', True), ('Глава 2. Дальше', False))]
        self.plan = self.root/'render-plan.json'
        self.plan.write_text(json.dumps(dict(title='Книга', samples=False, chapters=self.chapters)))
        (self.prod/'render-state.json').write_text('{"chapter_indices":[]}')
        self.reference = self.cache/'reference'
        self.reference.write_bytes(b'voice')
        patcher = patch.dict(night.SAM, REFERENCE=self.reference)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.book = night.Book(SimpleNamespace(root=self.root, count=[], until=10**11, preview_at=1,
                              plan_hash=night.digest(self.plan), voice_hash=night.digest(self.reference)))

    def test_progress_counts_titles_and_not_fragments(self):
        for count in range(4):
            (self.prod/'render-state.json').write_text(json.dumps(dict(chapter_indices=list(range(count)))))
            for i in range(count):
                (self.prod/f'clip-{i+1:02d}.json').write_text('{"seconds": 2.1}')
            self.book.status('running')
            snapshot = dashboard.status_snapshot(self.root)
            self.assertEqual((snapshot['main_chapters'], snapshot['other_sections']), (2, 1))
            self.assertEqual((snapshot['chapters_total'], snapshot['chapters_done']), (4, count))
            self.assertEqual(snapshot['current_title'], self.chapters[count]['title'])
            self.assertEqual(snapshot['eta_seconds'] is not None, count >= 3)

    def test_preview_excludes_incomplete_first_chapter(self):
        self.assertEqual([night.preview_end(self.chapters, i) for i in range(4)], [0,0,0,3])
        chapters = self.chapters + [dict(title=f'Глава {n}') for n in range(3, 11)]
        self.assertEqual(night.preview_end(chapters, len(chapters)), 5)

    def test_resume_cannot_redirect_work_into_music(self):
        home = self.cache/'home'
        library = home/'Library'
        library.mkdir(parents=True)
        (library/'Caches').symlink_to(home/'Music', target_is_directory=True)
        redirected = library/'Caches/book-narrator'
        (home/'Music/book-narrator').mkdir(parents=True)
        self.root.rename(redirected/'book')
        self.book.args.root = redirected/'book'
        with patch.object(night, 'CACHE', redirected), self.assertRaises(ValueError):
            night.Book(self.book.args).status('running')
        self.assertFalse((home/'Music/book-narrator/book/service-state.json').exists())

    def test_retry_failed_preview_while_keeping_narration(self):
        self.book.chapters += [dict(self.chapters[0], title='Источники')]
        self.book.total += 1
        with patch.object(night, 'blocked', return_value=''), patch.object(self.book, 'render'), \
                patch.object(self.book, 'audit'), patch.object(self.book, 'assemble') as assemble:
            assemble.side_effect = [RuntimeError('Busy'), None, None]
            self.book.run()
        self.assertEqual([c.args for c in assemble.call_args_list], [(3,), (4,), ()])

    def test_resume_refuses_a_new_voice_even_with_its_new_hash(self):
        self.book.bind(readonly=True)
        self.assertFalse((self.root/'inputs.json').exists())
        self.book.bind()
        self.reference.write_bytes(b'new voice')
        self.book.args.voice_hash = night.digest(self.reference)
        with self.assertRaises(ValueError):
            self.book.bind()

    def test_no_implicit_adoption_of_existing_clips(self):
        (self.prod/'clip-01.flac').touch()
        with self.assertRaises(ValueError):
            self.book.bind()

    def test_plan_and_voice_are_pinned(self):
        self.book.validate()
        self.reference.write_bytes(b'other')
        with self.assertRaises(ValueError):
            self.book.validate()
        self.reference.write_bytes(b'voice')
        self.plan.write_bytes(self.plan.read_bytes()+b' ')
        with self.assertRaises(ValueError):
            self.book.validate()

    def test_renderer_path_is_metadata_for_preview_and_complete_book(self):
        # Exercise the real controller and disk writer, not just the encoder.
        for prefix, stem, groups in ((3, 'first-chapters', 2), (None, 'book', 3)):
            target = self.prod/(stem+'.m4b')
            def encode(cmd, **kwargs):
                target.write_bytes(b'test container')
                result = dict(path=str(target), chapters=groups, frames=24000,
                              bytes=target.stat().st_size, peak=98765)
                return subprocess.CompletedProcess(cmd, 0, json.dumps(result).encode())
            with patch.object(night.subprocess, 'run', side_effect=encode) as renderer:
                self.book.assemble(prefix)
                receipt = night.read(target.with_suffix('.json'))
                self.assertEqual(receipt['path'], str(target))
                self.assertEqual(receipt['parts'], prefix or self.book.total)
                self.assertEqual(receipt['sha256'], night.digest(target))
                self.assertEqual(receipt['plan_hash'], self.book.args.plan_hash)
                self.book.assemble(prefix)
                renderer.assert_called_once()
                target.write_bytes(b'changed')
                with self.assertRaises(ValueError):
                    self.book.assemble(prefix)

    def test_preview_report_failure_does_not_stop_next_chapter(self):
        def publish(prefix=None):
            if prefix:
                (self.prod/'first-chapters.m4b').write_bytes(b'already exported')
                raise TypeError("write() got multiple values for argument 'path'")
        with patch.object(night, 'blocked', return_value=''), patch.object(self.book, 'render') as render, \
                patch.object(self.book, 'audit'), patch.object(self.book, 'assemble', side_effect=publish) as assemble:
            self.book.run()
        self.assertEqual([c.args[0] for c in render.call_args_list], [0, 1, 2, 3])
        self.assertEqual([c.args for c in assemble.call_args_list], [(3,), ()])
        self.assertEqual((self.prod/'first-chapters.m4b').read_bytes(), b'already exported')
        self.assertIn('path', night.read(self.prod/'first-chapters-error.json')['error'])

    def test_final_report_failure_is_not_success(self):
        with patch.object(night, 'blocked', return_value=''), patch.object(self.book, 'render'), \
                patch.object(self.book, 'audit'), patch.object(self.book, 'assemble', side_effect=[None, TypeError('final')]):
            with self.assertRaisesRegex(TypeError, 'final'):
                self.book.run()

    @unittest.skipUnless(os.environ.get('SPOKEN_BOOK_TEST_MUX') == '1',
                         'Run with VoiceStudio Python and SPOKEN_BOOK_TEST_MUX=1 on Mac')
    def test_both_exports_with_real_encoder_and_silent_clips(self):
        import soundfile
        import numpy as np
        with io.BytesIO() as stream:
            soundfile.write(stream, np.zeros(6000, dtype='int16'), 24000, format='FLAC')
            raw = stream.getvalue()
        # Synthetic multi-part fixture with a full introductory section.
        heads = [0, 2, 4, 6, 8, 10, 12, 14]
        clips = []
        for i in range(16):
            group = sum(n <= i for n in heads)
            clips.append(dict(self.chapters[0], title=f'Глава {group}' if group > 3 else f'Введение {group}',
                              continuation=i not in heads))
        self.plan.write_text(json.dumps(dict(title='Проверка', samples=False, chapters=clips)))
        self.book.args.plan_hash = night.digest(self.plan)
        self.book.bind()
        for i, clip in enumerate(clips, 1):
            path = self.prod/f'clip-{i:02d}.flac'
            path.write_bytes(raw)
            key = hashlib.sha256(night.SAM['encode'](clip)).hexdigest()
            path.with_suffix('.json').write_text(json.dumps(dict(
                sha256=night.digest(path), offsets=[6000], key=key, seconds=1,
                voice_hash=self.book.args.voice_hash)))
            (self.prod/f'audit-{i:02d}.json').write_text(json.dumps(dict(
                sha256=night.digest(path), key=key, status='ok')))
        # The renderer resolves its own cache relative to HOME in a separate process.
        fake_home = self.cache/'home'
        nested = fake_home/'Library/Caches/book-narrator'
        nested.mkdir(parents=True)
        self.root.rename(nested/'book')
        self.book.args.root = nested/'book'
        with patch.object(night, 'CACHE', nested):
            book = night.Book(self.book.args)
        self.assertEqual(night.preview_end(book.chapters, book.total), 12)
        with patch.dict(os.environ, HOME=str(fake_home)):
            for length, name, sections in ((12, 'first-chapters', 6), (None, 'book', 8)):
                book.assemble(length)
                receipt = night.read(book.prod/(name+'.json'))
                audio = book.prod/(name+'.m4b')
                self.assertEqual(receipt['sha256'], night.digest(audio))
                self.assertEqual(receipt['frames'], (length or 16)*6000)
                self.assertEqual(receipt['chapters'], sections)
                with patch.object(night.subprocess, 'run') as encoder:
                    book.assemble(length)
                    encoder.assert_not_called()
        self.assertEqual(night.read(book.state)['status'], 'awaiting-agent-review')
        # Hand off the actual encoder output. The preview, 16 FLACs and all
        # receipts must disappear together, while the external M4B survives.
        destination = fake_home/'Books'/'complete.m4b'
        destination.parent.mkdir()
        tool = [sys.executable, '-I', '-B', str(night.HERE/'spoken-book-finish.py'),
                '--root', str(book.root)]
        env = dict(os.environ, HOME=str(fake_home))
        subprocess.check_output(tool+['--check-destination', str(destination)], env=env)
        destination.write_bytes(audio.read_bytes())
        result = subprocess.check_output(tool+['--delivered', str(destination), '--remove-work'], env=env)
        self.assertTrue(json.loads(result)['removed'])
        self.assertFalse(book.root.exists())
        self.assertEqual(night.digest(destination), receipt['sha256'])

    def test_yield_to_transcription_is_not_a_failed_clip(self):
        lease = Mock()
        lease.acquire.return_value = False
        with patch.object(night, 'blocked', return_value=''), patch.object(night.runpy, 'run_path',
                return_value={'TTSLease':lambda:lease}), patch.dict(night.SAM, run=Mock()) as sam:
            self.book.take(1)
            sam['run'].assert_not_called()
            lease.close.assert_called_once()
        self.assertEqual(night.read(self.book.state)['status'], 'waiting')

    def test_memory_tracker_success_without_receipt_is_not_a_recording(self):
        result = subprocess.CompletedProcess([], 0, b'')
        with patch.object(night.subprocess, 'run', return_value=result):
            with self.assertRaises(RuntimeError):
                self.book.render(0)

    def test_failing_memory_check_after_save_stops_the_run(self):
        def failed_check(*args, **kwargs):
            (self.prod/'clip-01.flac').write_bytes(b'fixture')
            return subprocess.CompletedProcess([], 1, b'')
        with patch.object(night, 'blocked', return_value=''), patch.object(
                night.subprocess, 'run', side_effect=failed_check), patch.object(self.book, 'audit') as audit:
            with self.assertRaisesRegex(ValueError, 'памяти'):
                self.book.run()
            audit.assert_not_called()
        self.assertTrue((self.prod/'clip-01.flac').exists())

    def test_restart_audits_completed_parts_and_resumes_missing_only(self):
        (self.prod/'clip-01.flac').touch()
        with patch.object(night, 'blocked', return_value=''), patch.object(self.book, 'render') as render, \
                patch.object(self.book, 'audit') as audit, patch.object(self.book, 'assemble') as assemble, \
                patch.object(night.time, 'sleep'):
            render.side_effect = [night.Pause('ASR'), None, None, None]
            self.book.run()
        self.assertEqual([c.args[0] for c in render.call_args_list], [1,1,2,3])
        self.assertEqual([c.args[0] for c in audit.call_args_list], [0,1,2,3])
        self.assertEqual([c.args for c in assemble.call_args_list], [(3,),()])
        self.assertEqual(night.read(self.book.state)['status'], 'awaiting-agent-review')

    def test_expiration_before_any_work(self):
        self.book.args.until = 1
        with self.assertRaises(TimeoutError):
            self.book.run()

    def test_refuse_clip_from_a_different_voice(self):
        meta = dict(voice_hash='other')
        with patch.dict(night.CHECK, _receipt=Mock(return_value=(None, None, meta))):
            with self.assertRaisesRegex(ValueError, 'different voice'):
                self.book.audit(0)

    def test_cached_audit_only_for_matching_receipt(self):
        checked = self.prod/'audit-01.json'
        old = dict(status='ok', sha256='a', key='b', voice_hash=self.book.args.voice_hash)
        checked.write_text(json.dumps(old))
        new = dict(old, sha256='c', status='review')
        with patch.dict(night.CHECK, _receipt=Mock(side_effect=[(None,None,old),(None,None,new)]),
                        audit=Mock(return_value=new)) as mod:
            self.book.audit(0)
            mod['audit'].assert_not_called()
            self.book.audit(0)
            mod['audit'].assert_called_once_with(self.root, 0)
        self.assertEqual(night.read(checked), new)
        self.assertEqual(night.read(self.prod/'verification-state.json')['chapters_transcribed'], 1)


if __name__ == '__main__':
    unittest.main()
