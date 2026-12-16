import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

spec = importlib.util.spec_from_file_location('budget', Path(__file__).resolve().parents[1]/'scripts/spoken-book-budget.py')
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)


class BudgetTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name).resolve()
        self.other = self.p/'models'
        self.other.mkdir()
        self.root = self.p/'book'
        self.root.mkdir()

    def test_hidden_links_and_shared_models(self):
        (self.root/'.part').write_bytes(b'x'*30)
        os.link(self.root/'.part', self.root/'copy')
        (self.other/'model').write_bytes(b'x'*30)
        with mock.patch.object(b, 'LIMIT', 100), b.Budget(self.root, self.other) as budget:
            self.assertEqual(budget.check(10), 90)
            with self.assertRaises(OSError):
                budget.write(self.root/'a.mp3', b'x'*11)
            self.assertFalse((self.root/'a.mp3').exists())

    def test_early_stop_and_restart(self):
        with mock.patch.object(b, 'STOP', 10):
            with b.Budget(self.root) as budget:
                budget.write(self.root/'a.flac', b'0123456789')
                self.assertEqual(budget.peak, 10)
                with self.assertRaises(OSError):
                    budget.check(1)
            with self.assertRaises(OSError), b.Budget(self.root):
                self.fail()

    def test_concurrent_and_unlocked(self):
        with b.Budget(self.root) as a:
            with self.assertRaises(BlockingIOError), b.Budget(self.root):
                self.fail()
        with self.assertRaises(RuntimeError):
            a.write(self.root/'a.mp3',b'x')

    def test_finish_receipt_never_authorizes_more_audio(self):
        (self.root/'book.m4b').write_bytes(b'1234')
        with mock.patch.object(b, 'STOP', 4), mock.patch.object(b, 'LIMIT', 9), \
                b.Budget(self.root, finishing=True) as budget:
            budget.write(self.root/'done.json', b'{}', finishing=True)
            with self.assertRaises(ValueError):
                budget.write(self.root/'more.flac', b'1', finishing=True)
            with self.assertRaises(OSError):
                budget.write(self.root/'extra.json', b'1234', finishing=True)
            with self.assertRaises(OSError):
                budget.check(0)

    def test_overwrite_includes_previous_file(self):
        path = self.root/'x.json'
        path.write_bytes(b'old')
        with mock.patch.object(b, 'LIMIT', 5), b.Budget(self.root) as budget:
            with self.assertRaises(OSError):
                budget.write(path, b'new', replace=True)
            self.assertEqual(path.read_bytes(), b'old')

    def test_partial_write_cleanup(self):
        with b.Budget(self.root) as budget, mock.patch.object(os, 'replace', side_effect=OSError):
            with self.assertRaises(OSError):
                budget.write(self.root/'a.mp3',b'123')
        self.assertFalse(list(self.root.iterdir()))

    def test_no_link_escape(self):
        (self.root/'link').symlink_to(self.other)
        with self.assertRaises(ValueError), b.Budget(self.root):
            self.fail()

    def test_redirected_parent_cannot_write_to_downloads(self):
        downloads = self.p/'Downloads'
        (downloads/'job').mkdir(parents=True)
        (self.p/'cache').symlink_to(downloads, target_is_directory=True)
        redirected = self.p/'cache/job'
        with self.assertRaises(ValueError), b.Budget(redirected) as budget:
            budget.write(redirected/'clip.flac', b'test')
        self.assertEqual(list((downloads/'job').iterdir()), [])

    def test_raw_and_logs(self):
        with mock.patch.object(b, 'RAW_LIMIT', 4), mock.patch.object(b, 'TEXT_LIMIT', 4), b.Budget(self.root) as budget:
            for name in ['a.wav', 'a.json']:
                with self.assertRaises(OSError):
                    budget.write(self.root/name, b'12345')
            with self.assertRaises(ValueError):
                budget.check(-1)
            with self.assertRaises(ValueError):
                budget.write(self.other/'a.mp3', b'x')


if __name__ == '__main__':
    unittest.main()
