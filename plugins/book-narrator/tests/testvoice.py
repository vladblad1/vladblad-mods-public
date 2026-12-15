"""Offline tests with a disposable profile. No audio engine, downloads or devices."""
from contextlib import closing
import hashlib
import importlib.util
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch


def load(suffix):
    path = Path(__file__).resolve().parents[1] / "scripts" / f"spoken-book-{suffix}.py"
    spec = importlib.util.spec_from_file_location(suffix, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(os.name == "posix", "The renderer uses POSIX file locks")
class SavedVoice(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.voice = load("voice")
        self.voice.SUPPORT = self.home / "Library/Application Support"
        self.app = self.voice.SUPPORT / "OmniVoice"
        self.ref = self.app / "voices/test-id.wav"
        self.ref.parent.mkdir(parents=True)
        self.ref.write_bytes(b"fixture")
        self.pin = hashlib.sha256(b"fixture").hexdigest()
        with closing(sqlite3.connect(self.app / "omnivoice.db")) as db:
            db.execute("CREATE TABLE voice_profiles(id TEXT PRIMARY KEY, ref_text TEXT)")
            db.executemany("INSERT INTO voice_profiles VALUES (?, ?)",
                           [("other", "different"), ("test-id", "selected")])
            db.commit()

    def test_profile_is_explicit_and_pinned(self):
        self.assertEqual(self.voice._profile(self.ref, self.pin), (b"fixture", "selected"))
        self.ref.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.voice._profile(self.ref, self.pin)

    def test_invalid_profile_names_and_links(self):
        for name in ("a'b.wav", "test-id.mp3", ".wav"):
            target = self.ref.with_name(name)
            target.write_bytes(b"fixture")
            with self.assertRaises(ValueError):
                self.voice._profile(target, self.pin)
        alias = self.ref.with_name("alias.wav")
        alias.symlink_to(self.ref)
        with self.assertRaises(ValueError):
            self.voice._profile(alias, self.pin)

    def test_no_fallback_to_another_profile(self):
        self.ref = self.ref.rename(self.ref.with_name("unknown.wav"))
        with self.assertRaisesRegex(ValueError, "Missing"):
            self.voice._profile(self.ref, self.pin)

    def test_reference_and_prompt_align_at_opposite_ends(self):
        def pad(data, sizes):
            return [0] * sizes[0] + data + [0] * sizes[1]
        pair = self.voice._pair([1, 2, 3], 4, tuple, pad)
        self.assertEqual(pair, ((1, 2, 3, 0), (0, 1, 2, 3)))
        encode = Mock(return_value="features")
        self.assertEqual(self.voice._pair([1, 2, 3, 4], 4, encode, pad),
                         ("features", "features"))
        encode.assert_called_once()

    def test_worker_rejects_unrecognized_voice_before_loading_engine(self):
        with self.assertRaises(ValueError):
            load("worker").prepare({"voice": "other"})

    def test_controller_checks_the_same_profile(self):
        with patch.object(Path, "home", return_value=self.home):
            for profile in ("", "../x", "bad/name", "x.wav", "test-id"):
                with patch.dict(os.environ, BOOK_NARRATOR_VOICE_ID=profile):
                    samples = load("samples")
                    if profile == "test-id":
                        self.assertEqual(samples.REFERENCE, self.ref)
                        samples.validate_reference(self.pin)
                        with self.assertRaises(ValueError):
                            samples.validate_reference("wrong")
                    else:
                        with self.assertRaisesRegex(ValueError, "BOOK_NARRATOR_VOICE_ID"):
                            samples.validate_reference(self.pin)


if __name__ == "__main__":
    unittest.main()
