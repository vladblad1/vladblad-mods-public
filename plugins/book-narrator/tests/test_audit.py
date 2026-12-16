"""Signal and transcript audit tests. Never run a recognition model."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location('audit', Path(__file__).resolve().parents[1] / 'scripts' / 'spoken-book-audit.py')
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class AuditTest(unittest.TestCase):
    def test_no_external_scratch_directory(self):
        desktop = Path.home()/'Desktop'
        self.root.rename(desktop)
        with patch.object(audit, '_inspect') as inspect:
            self.assertEqual(audit.audit(desktop, 1)['status'], 'failed')
            inspect.assert_not_called()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        self.root = home/'Library/Caches/book-narrator/sample'
        self.prod = self.root / 'production'
        self.prod.mkdir(parents=True)
        self.audio = self.prod / 'clip-02.flac'
        self.receipt = self.audio.with_suffix('.json')
        self.plan = self.root / 'render-plan.json'
        self.cli = self.root / 'transcribe.py'
        self.cli.touch()
        settings = patch.dict(os.environ, {'HOME': str(home), 'BOOK_NARRATOR_TRANSCRIBER': str(self.cli)})
        settings.start()
        self.addCleanup(settings.stop)
        self.parts = ['Ти́хо шёл первый снег.', 'Во дворе играли дети.']
        self.words = 'Тихо шел первый снег. Во дворе играли дети.'
        self.save()
        self.signal = dict(decode_complete=True, sample_rate=24000, channels=1, duration_s=1.0,
                           samples_at_or_above_0_999=0, suspect_windows=0, first_suspect_locations=[],
                           quiet_intervals_at_least_8s=[], rms_dbfs=-20)

    def save(self, sound=b'fLaC-mock'):
        chapter = dict(voice='voxcpm2:saved', spans=[dict(text=x) for x in self.parts])
        self.plan.write_text(json.dumps(dict(chapters=[{}, chapter])))
        self.audio.write_bytes(sound)
        self.info = dict(voice=chapter['voice'], offsets=[12000, 24000], duration=1,
                         key=hashlib.sha256(json.dumps(chapter, ensure_ascii=False,
                                                       sort_keys=True).encode()).hexdigest(),
                         sha256=hashlib.sha256(sound).hexdigest())
        self.receipt.write_text(json.dumps(self.info))

    def run_mock(self, spoken=None):
        result = subprocess.CompletedProcess([], 0, (self.words if spoken is None else spoken).encode())
        with patch.object(audit, '_inspect', return_value=self.signal), \
                patch.object(subprocess, 'run', return_value=result) as runner:
            report = audit.audit(self.root, 1)
        return report, runner

    def test_voice_and_nonfirst_clip_with_recognizer_flags_and_no_write(self):
        before = {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        with patch.dict(os.environ, {'FFREPORT': 'file=unwanted.log'}):
            report, runner = self.run_mock()
        runner.assert_called_once()
        args = runner.call_args.args[0]
        self.assertEqual(args, ['python3', '-B', str(self.cli),
                                str(self.audio), '--text', '--no-speakers', '--priority', 'p3',
                                '--source', 'spoken-book'])
        env = runner.call_args.kwargs['env']
        self.assertEqual(env['TMPDIR'], str(self.root))
        self.assertNotIn('FFREPORT', env)
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(report['similarity'], 1.0)
        self.assertEqual(report['sha256'], self.info['sha256'])
        self.assertEqual(report['key'], self.info['key'])
        self.assertFalse(report['issues'])
        self.assertFalse(report['minor'])
        self.assertNotIn(self.words, json.dumps(report, ensure_ascii=False))
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob('*') if p.is_file()})

    def test_stalled_transcriber_fails_closed(self):
        with patch.object(audit, '_inspect', return_value=self.signal), patch.object(
                subprocess, 'run', side_effect=subprocess.TimeoutExpired('transcribe', 14400)) as runner:
            report = audit.audit(self.root, 1)
        self.assertEqual(runner.call_args.kwargs['timeout'], 14400)
        self.assertEqual(report['status'], 'failed')
        self.assertIn('TimeoutExpired', report['error'])

    def test_unconfigured_transcriber_fails_without_fallback(self):
        for path in ('', 'transcribe.py', str(self.root), str(self.root / 'missing.py')):
            with self.subTest(path=path), patch.dict(os.environ, {'BOOK_NARRATOR_TRANSCRIBER': path}):
                report, runner = self.run_mock()
                self.assertEqual(report['status'], 'failed')
                self.assertIn('BOOK_NARRATOR_TRANSCRIBER', report['error'])
                runner.assert_not_called()

    def test_mixed_language_is_included_in_comparison(self):
        self.parts = ['Начало.', 'First steps.']
        self.save()
        report, _ = self.run_mock('Начало.')
        self.assertEqual(report['status'], 'review')
        self.assertEqual(report['issues'][0]['expected'], 'first steps')

    def test_unsafe_or_stale_recording_is_not_passed_to_asr(self):
        for fault in ('missing', 'link', 'audio', 'plan', 'voice', 'duration', 'offsets', 'header'):
            with self.subTest(fault=fault):
                self.audio.unlink(missing_ok=True)
                self.save()
                if fault == 'missing':
                    self.audio.unlink()
                elif fault == 'link':
                    bak = self.root / 'bak'
                    self.audio.rename(bak)
                    self.audio.symlink_to(bak)
                elif fault == 'audio':
                    self.audio.write_bytes(b'fLaCchanged')
                elif fault == 'header':
                    self.save(b'not flac')
                elif fault == 'plan':
                    self.plan.write_text(self.plan.read_text().replace('voxcpm2:saved', 'other:unknown'))
                else:
                    self.info[fault] = dict(voice='wrong', duration=1.1, offsets=[24000, 24000])[fault]
                    self.receipt.write_text(json.dumps(self.info))
                report, runner = self.run_mock()
                self.assertEqual(report['status'], 'failed')
                runner.assert_not_called()
        with patch.object(audit, '_transcribe') as transcribe:
            for index in (-1, True, 43):
                self.assertEqual(audit.audit(self.root, index)['status'], 'failed')
            transcribe.assert_not_called()

    def test_rechecks_audio_after_transcription(self):
        def swap(*_):
            self.audio.write_bytes(b'fLaCswapped')
            return self.words
        with patch.object(audit, '_inspect', return_value=self.signal), \
                patch.object(audit, '_transcribe', side_effect=swap):
            result = audit.audit(self.root, 1)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('recheck', result['error'])

    def test_minor_differences_are_not_reported_as_long_omissions(self):
        report, _ = self.run_mock(self.words.replace('снег', 'дождь'))
        self.assertEqual(report['small_differences'], 1)
        self.assertEqual(report['minor'][0][:3], [3, 1, 1])
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(report['large_differences'], 0)

    def test_omission_and_substitution_are_located_by_span(self):
        self.parts = ['До этого.', 'Один два три четыре пять шесть семь восемь. Конец.']
        self.save()
        for heard, kind in (('до этого конец', 'delete'), ('до этого чужой текст конец', 'replace')):
            with self.subTest(kind=kind):
                report, _ = self.run_mock(heard)
                self.assertEqual(report['status'], 'review')
                self.assertEqual(report['large_differences'], 1)
                problem, = report['issues']
                self.assertEqual(problem['kind'], kind)
                self.assertEqual(problem['source_count'], 8)
                self.assertEqual(problem['spans'], [1, 1])
                self.assertEqual(problem['start_s'], .5)
                self.assertEqual(problem['end_s'], 1)

    def test_repeats_at_start_and_end(self):
        for prefix, suffix in [('Тихо шел первый снег ', ''), ('', ' дворе играли дети')]:
            report, _ = self.run_mock(prefix+self.words+suffix)
            self.assertEqual(report['status'], 'review')
            self.assertEqual(report['issues'][0]['kind'], 'repeat')

    def test_short_missing_heading_is_flagged_despite_good_overall_match(self):
        self.parts = ['Введение.', 'Он спросил меня, что я об этом думаю и почему.']
        self.save()
        report, _ = self.run_mock(self.parts[1])
        self.assertGreater(report['similarity'], .9)
        self.assertEqual(report['status'], 'review')
        self.assertTrue(report['issues'][0]['lost_span'])
        self.assertEqual(report['issues'][0]['spans'], [0, 0])

    def test_no_words_or_failed_transcriber(self):
        report, _ = self.run_mock(' ... ')
        self.assertEqual(report['status'], 'failed')
        with patch.object(audit, '_inspect', return_value=self.signal), \
                patch.object(audit, '_transcribe', side_effect=subprocess.CalledProcessError(1, ['cli'])):
            result = audit.audit(self.root, 1)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('transcription', result['error'])

    def test_invalid_signal_and_warning(self):
        self.signal['duration_s'] = .7
        report, runner = self.run_mock()
        self.assertEqual(report['status'], 'failed')
        runner.assert_not_called()
        self.signal.update(duration_s=1, suspect_windows=1, first_suspect_locations=[{'time_s': .6}])
        report, _ = self.run_mock()
        self.assertEqual(report['status'], 'review')
        self.assertEqual(report['signal']['times'], [.6])

    @unittest.skipUnless(os.environ.get('BOOK_NARRATOR_TEST_SIGNAL') == '1' and
                         shutil.which('ffmpeg') and shutil.which('ffprobe') and
                         audit.AUDIO_PYTHON.is_file(), 'Optional signal test needs local audio tools')
    def test_real_signal_with_mock_transcriber(self):
        data = subprocess.check_output(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi',
                                        '-i', 'sine=frequency=220:duration=1:sample_rate=24000',
                                        '-f', 'flac', 'pipe:1'], env=audit._env(self.root))
        self.save(data)
        with patch.object(audit, '_transcribe', return_value=self.words):
            result = audit.audit(self.root, 1)
        self.assertEqual(result['status'], 'ok', result)


if __name__ == '__main__':
    unittest.main()
