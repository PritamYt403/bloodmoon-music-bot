import hashlib
import sqlite3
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
            self.assertEqual(store.activate("BM-TEST-KEY-ONE", 123, 999), "activated")
            self.assertTrue(store.is_licensed(123))
            self.assertEqual(store.activate("BM-TEST-KEY-ONE", 123, 999), "already_active")
            with self.assertRaises(LicenseError):
                store.activate("BM-TEST-KEY-ONE", 456, 999)
            with self.assertRaises(LicenseError):
                store.activate("BM-TEST-KEY-TWO", 123, 999)
            self.assertFalse(store.is_licensed(456))

    def test_admin_activated_license_enables_shared_member_access(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = LicenseStore(
                str(Path(temp_dir) / "licenses.sqlite3"),
                ["BM-SERVER-KEY"],
            )
            self.assertFalse(store.has_active_license(456))
            store.activate("BM-SERVER-KEY", 123, 456)
            self.assertTrue(store.has_active_license(456))
            self.assertFalse(store.has_active_license(789))
            self.assertTrue(store.is_licensed(123))
            self.assertFalse(store.is_licensed(456))
            with self.assertRaises(LicenseError):
                store.activate("BM-SERVER-KEY", 999, 789)

    def test_legacy_license_database_migrates_and_can_be_bound_to_server(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "licenses.sqlite3"
            with sqlite3.connect(database_path) as connection:
                connection.execute(
                    """
                    CREATE TABLE activated_licenses (
                        key_hash TEXT PRIMARY KEY,
                        discord_user_id TEXT NOT NULL UNIQUE,
                        activated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                connection.execute(
                    "INSERT INTO activated_licenses (key_hash, discord_user_id) VALUES (?, ?)",
                    (
                        hashlib.sha256(b"BM-OLD-KEY").hexdigest(),
                        "123",
                    ),
                )

            store = LicenseStore(str(database_path), ["BM-OLD-KEY"])
            self.assertFalse(store.has_active_license(456))
            self.assertEqual(store.activate("BM-OLD-KEY", 123, 456), "activated")
            self.assertTrue(store.has_active_license(456))

    def test_failed_license_attempts_lock_for_one_hour(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = LicenseStore(
                str(Path(temp_dir) / "licenses.sqlite3"),
                ["BM-REAL-KEY"],
            )
            for _ in range(store.MAX_FAILED_ATTEMPTS):
                with self.assertRaises(LicenseError):
                    store.activate("BM-WRONG-KEY", 123, 456)
            with self.assertRaisesRegex(LicenseError, "locked for one hour|Try again"):
                store.activate("BM-REAL-KEY", 123, 456)

    def test_many_admin_accounts_cannot_bypass_server_lockout(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = LicenseStore(
                str(Path(temp_dir) / "licenses.sqlite3"),
                ["BM-SERVER-KEY"],
            )
            for user_id in range(100, 105):
                for _ in range(4):
                    with self.assertRaises(LicenseError):
                        store.activate("BM-WRONG-KEY", user_id, 777)
            with self.assertRaisesRegex(LicenseError, "Try again"):
                store.activate("BM-SERVER-KEY", 999, 777)

    def test_unknown_license_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            store = LicenseStore(
                str(Path(temp_dir) / "licenses.sqlite3"),
                ["BM-REAL-KEY"],
            )
            with self.assertRaises(LicenseError):
                store.activate("BM-WRONG-KEY", 123, 456)


if __name__ == "__main__":
    unittest.main()
