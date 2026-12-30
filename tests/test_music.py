import unittest
from unittest.mock import MagicMock, patch

import bot


class StreamResolutionTests(unittest.TestCase):
    @patch("bot.yt_dlp.YoutubeDL")
    def test_resolve_stream_url_returns_extractor_headers(self, youtube_dl_class):
        youtube_dl = MagicMock()
        youtube_dl.__enter__ = MagicMock(return_value=youtube_dl)
        youtube_dl.__exit__ = MagicMock(return_value=False)
        youtube_dl.extract_info.return_value = {
            "url": "https://media.example/audio",
            "http_headers": {
                "User-Agent": "TestAgent/1.0",
                "Referer": "https://www.youtube.com/",
            },
            "formats": [],
        }
        youtube_dl_class.return_value = youtube_dl

        url, headers = bot.resolve_stream_url("https://www.youtube.com/watch?v=test")

        self.assertEqual(url, "https://media.example/audio")
        self.assertEqual(headers["User-Agent"], "TestAgent/1.0")
        self.assertEqual(headers["Referer"], "https://www.youtube.com/")

    @patch("bot.yt_dlp.YoutubeDL")
    def test_format_headers_override_general_headers(self, youtube_dl_class):
        youtube_dl = MagicMock()
        youtube_dl.__enter__ = MagicMock(return_value=youtube_dl)
        youtube_dl.__exit__ = MagicMock(return_value=False)
        youtube_dl.extract_info.return_value = {
            "url": "https://media.example/audio",
            "http_headers": {"User-Agent": "GeneralAgent"},
            "formats": [
                {
                    "url": "https://media.example/audio",
                    "http_headers": {"User-Agent": "FormatAgent"},
                }
            ],
        }
        youtube_dl_class.return_value = youtube_dl

        _, headers = bot.resolve_stream_url("https://www.youtube.com/watch?v=test")

        self.assertEqual(headers["User-Agent"], "FormatAgent")

    @patch("bot.yt_dlp.YoutubeDL")
    def test_header_newlines_are_rejected(self, youtube_dl_class):
        youtube_dl = MagicMock()
        youtube_dl.__enter__ = MagicMock(return_value=youtube_dl)
        youtube_dl.__exit__ = MagicMock(return_value=False)
        youtube_dl.extract_info.return_value = {
            "url": "https://media.example/audio",
            "http_headers": {
                "User-Agent": "SafeAgent",
                "Bad\nHeader": "value",
                "Another": "value\r\nInjected: yes",
            },
            "formats": [],
        }
        youtube_dl_class.return_value = youtube_dl

        _, headers = bot.resolve_stream_url("https://www.youtube.com/watch?v=test")

        self.assertEqual(headers, {"User-Agent": "SafeAgent"})

    @patch("bot.yt_dlp.YoutubeDL")
    def test_missing_playable_url_raises(self, youtube_dl_class):
        youtube_dl = MagicMock()
        youtube_dl.__enter__ = MagicMock(return_value=youtube_dl)
        youtube_dl.__exit__ = MagicMock(return_value=False)
        youtube_dl.extract_info.return_value = {"formats": []}
        youtube_dl_class.return_value = youtube_dl

        with self.assertRaises(RuntimeError):
            bot.resolve_stream_url("https://www.youtube.com/watch?v=test")


if __name__ == "__main__":
    unittest.main()
