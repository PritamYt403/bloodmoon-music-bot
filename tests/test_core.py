import tempfile
import unittest
from pathlib import Path

from core import LicenseError, LicenseStore, format_duration, validate_media_url


class CoreTests(unittest.TestCase):
    def test_duration_formatting(self):
        self.assertEqual(format_duration(0), "0:00")
        self.assertEqual(format_duration(65), "1:05")
        self.assertEqual(format_duration(3661), "1:01:01")
        self.assertEqual(format_duration(None), "Live / unknown")

    def test_allowed_music_links(self):
        self.assertEqual(
            validate_media_url("https://youtu.be/example"),
            "https://youtu.be/example",
        )
        self.assertEqual(
            validate_media_url("https://music.youtube.com/watch?v=example"),
            "https://music.youtube.com/watch?v=example",
        )
        with self.assertRaises(ValueError):
            validate_media_url("https://soundcloud.com/artist/track")

    def test_rejects_unsupported_or_unsafe_links(self):
        bad_urls = [
            "http://youtube.com/watch?v=abc",
            "https://example.com/song",
            "https://user:pass@youtube.com/watch?v=abc",
            "https://youtube.com.evil.test/watch?v=abc",
        ]
        for url in bad_urls:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    validate_media_url(url)

    def test_license_activation_and_ownership(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = LicenseStore(
                str(Path(temp_dir) / "licenses.sqlite3"),
                ["BM-TEST-KEY-ONE", "BM-TEST-KEY-TWO"],
            )
            self.assertEqual(store.activate("BM-TEST-KEY-ONE", 123), "activated")
            self.assertTrue(store.is_licensed(123))
            self.assertEqual(store.activate("BM-TEST-KEY-ONE", 123), "already_active")
            with self.assertRaises(LicenseError):
                store.activate("BM-TEST-KEY-ONE", 456)
            with self.assertRaises(LicenseError):
                store.activate("BM-TEST-KEY-TWO", 123)
            self.assertFalse(store.is_licensed(456))

    def test_admin_activated_license_enables_shared_member_access(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = LicenseStore(
                str(Path(temp_dir) / "licenses.sqlite3"),
                ["BM-SERVER-KEY"],
            )
            self.assertFalse(store.has_any_active_license())
            store.activate("BM-SERVER-KEY", 123)
            self.assertTrue(store.has_any_active_license())
            self.assertTrue(store.is_licensed(123))
            self.assertFalse(store.is_licensed(456))

    def test_unknown_license_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = LicenseStore(
                str(Path(temp_dir) / "licenses.sqlite3"),
                ["BM-REAL-KEY"],
            )
            with self.assertRaises(LicenseError):
                store.activate("BM-WRONG-KEY", 123)


if __name__ == "__main__":
    unittest.main()
