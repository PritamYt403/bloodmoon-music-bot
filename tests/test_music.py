import shlex
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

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


    def test_ffmpeg_options_include_quoted_http_headers(self):
        options = bot.build_ffmpeg_before_options(
            {
                "User-Agent": "Test Agent/1.0",
                "Referer": "https://www.youtube.com/",
            }
        )
        arguments = shlex.split(options)

        self.assertIn("-headers", arguments)
        header_argument = arguments[arguments.index("-headers") + 1]
        self.assertEqual(
            header_argument,
            "User-Agent: Test Agent/1.0\r\n"
            "Referer: https://www.youtube.com/\r\n",
        )

    def test_ffmpeg_options_work_without_headers(self):
        options = bot.build_ffmpeg_before_options({})
        self.assertNotIn("-headers", shlex.split(options))

    @patch("bot.yt_dlp.YoutubeDL")
    def test_missing_playable_url_raises(self, youtube_dl_class):
        youtube_dl = MagicMock()
        youtube_dl.__enter__ = MagicMock(return_value=youtube_dl)
        youtube_dl.__exit__ = MagicMock(return_value=False)
        youtube_dl.extract_info.return_value = {"formats": []}
        youtube_dl_class.return_value = youtube_dl

        with self.assertRaises(RuntimeError):
            bot.resolve_stream_url("https://www.youtube.com/watch?v=test")


class SearchTests(unittest.TestCase):
    def test_flat_search_result_without_webpage_url_uses_video_id(self):
        tracks = bot._tracks_from_search_info(
            {"entries": [{"id": "abcdefghijk", "title": "Flat result"}]},
            123,
            "Tester",
        )
        self.assertEqual(len(tracks), 1)
        self.assertEqual(
            tracks[0].webpage_url,
            "https://www.youtube.com/watch?v=abcdefghijk",
        )

    @patch("bot.yt_dlp.YoutubeDL")
    def test_song_search_uses_youtube_only(self, youtube_dl_class):
        youtube_dl = MagicMock()
        youtube_dl.__enter__ = MagicMock(return_value=youtube_dl)
        youtube_dl.__exit__ = MagicMock(return_value=False)
        youtube_dl.extract_info.return_value = {
            "entries": [
                {"title": "YouTube Song", "webpage_url": "https://www.youtube.com/watch?v=one", "duration": 180},
            ]
        }
        youtube_dl_class.return_value = youtube_dl

        tracks = bot.search_tracks("test song", 123, "Tester")

        self.assertEqual([track.title for track in tracks], ["YouTube Song"])
        youtube_dl.extract_info.assert_called_once_with("ytsearch5:test song", download=False)



class MusicPlayerQueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_track_end_waits_for_audio_thread_then_starts_next_track(self):
        class FakeVoice:
            def __init__(self):
                self._playing_checks = iter([True, False, False])
                self.played = []

            def is_connected(self):
                return True

            def is_playing(self):
                try:
                    return next(self._playing_checks)
                except StopIteration:
                    return False

            def is_paused(self):
                return False

            def play(self, source, after=None):
                self.played.append((source, after))

        voice = FakeVoice()
        guild = MagicMock()
        guild.voice_client = voice
        fake_bot = MagicMock()
        fake_bot.get_guild.return_value = guild
        player = bot.MusicPlayer(fake_bot, 123)

        finished = bot.Track(
            "Finished song", "https://www.youtube.com/watch?v=finished", 180, 1, "Tester"
        )
        next_track = bot.Track(
            "Next song", "https://www.youtube.com/watch?v=next", 200, 1, "Tester"
        )
        player.current = finished
        player.queue.append(next_track)

        with patch(
            "bot.resolve_stream_url",
            return_value=("https://media.example/next", {}),
        ), patch("bot.discord.FFmpegOpusAudio", return_value=MagicMock()):
            await player._on_track_end(None)

        self.assertEqual(player.current, next_track)
        self.assertEqual(list(player.history), [finished])
        self.assertEqual(len(voice.played), 1)

    async def test_member_requests_join_one_shared_guild_queue_in_order(self):
        class FakeVoice:
            def is_connected(self):
                return True

            def is_playing(self):
                return True

            def is_paused(self):
                return False

        voice = FakeVoice()
        guild = MagicMock()
        guild.voice_client = voice
        fake_bot = MagicMock()
        fake_bot.get_guild.return_value = guild
        player = bot.MusicPlayer(fake_bot, 789)

        first = bot.Track(
            "First member request", "https://www.youtube.com/watch?v=first", 100, 11, "Member A"
        )
        second = bot.Track(
            "Second member request", "https://www.youtube.com/watch?v=second", 110, 22, "Member B"
        )

        await __import__("asyncio").gather(
            player.enqueue(first),
            player.enqueue(second),
        )

        self.assertEqual(list(player.queue), [first, second])
        self.assertIsNone(player.current)

    async def test_per_member_queue_limit_does_not_block_other_members(self):
        class FakeVoice:
            def is_connected(self):
                return True

            def is_playing(self):
                return True

            def is_paused(self):
                return False

        guild = MagicMock()
        guild.voice_client = FakeVoice()
        fake_bot = MagicMock()
        fake_bot.get_guild.return_value = guild
        player = bot.MusicPlayer(fake_bot, 654)

        player.current = bot.Track(
            "Current", "https://www.youtube.com/watch?v=current", 120, 77, "Member"
        )
        for index in range(4):
            player.queue.append(
                bot.Track(
                    f"Queued {index}",
                    f"https://www.youtube.com/watch?v=queued{index}",
                    120,
                    77,
                    "Member",
                )
            )

        extra_from_same_member = bot.Track(
            "Too many", "https://www.youtube.com/watch?v=extra", 120, 77, "Member"
        )
        with self.assertRaisesRegex(ValueError, "at most 5"):
            await player.enqueue(extra_from_same_member)

        another_member = bot.Track(
            "Another member", "https://www.youtube.com/watch?v=other", 120, 88, "Other"
        )
        await player.enqueue(another_member)
        self.assertEqual(list(player.queue)[-1], another_member)

    async def test_gateway_reconnect_resets_player_handoff_state(self):
        client = bot.create_bot(["BM-TEST-KEY"])
        player = client.player_for(123)
        player._end_pending = True
        player._pending_action = "stop"
        player._pending_previous = bot.Track(
            "Previous", "https://www.youtube.com/watch?v=previous", 120, 1, "Tester"
        )
        client.auto_connect_configured_channel = AsyncMock(return_value=False)

        await client.on_ready()

        self.assertFalse(player._end_pending)
        self.assertIsNone(player._pending_action)
        self.assertIsNone(player._pending_previous)
        client.auto_connect_configured_channel.assert_awaited_once_with()

    async def test_auto_connect_uses_configured_channel_and_keeps_self_mute_off(self):
        guild = MagicMock()
        guild.id = 123456
        guild.name = "BloodMoon"
        guild.me = MagicMock()
        guild.voice_client = None

        channel = MagicMock(spec=bot.discord.VoiceChannel)
        channel.id = 987654
        channel.name = "Music"
        channel.guild = guild
        channel.permissions_for.return_value.connect = True
        channel.permissions_for.return_value.speak = True
        channel.connect = AsyncMock()

        with (
            patch("bot.DISCORD_GUILD_ID", "123456"),
            patch("bot.DISCORD_VOICE_CHANNEL_ID", "987654"),
            patch.object(bot.BloodMoonBot, "has_active_license", return_value=True),
        ):
            client = bot.create_bot(["BM-TEST-KEY"])
            client.get_guild = MagicMock(return_value=guild)
            client.get_channel = MagicMock(return_value=channel)

            connected = await client.auto_connect_configured_channel()

        self.assertTrue(connected)
        channel.connect.assert_awaited_once_with(
            self_deaf=True,
            self_mute=False,
        )

    async def test_unplayable_queue_item_does_not_block_later_tracks(self):
        class FakeVoice:
            def __init__(self):
                self.played = []

            def is_connected(self):
                return True

            def is_playing(self):
                return False

            def is_paused(self):
                return False

            def play(self, source, after=None):
                self.played.append((source, after))

        voice = FakeVoice()
        guild = MagicMock()
        guild.voice_client = voice
        fake_bot = MagicMock()
        fake_bot.get_guild.return_value = guild
        player = bot.MusicPlayer(fake_bot, 456)

        bad_track = bot.Track(
            "Unavailable", "https://www.youtube.com/watch?v=bad", 120, 1, "Tester"
        )
        good_track = bot.Track(
            "Available", "https://www.youtube.com/watch?v=good", 150, 1, "Tester"
        )
        player.queue.extend([bad_track, good_track])

        with patch(
            "bot.resolve_stream_url",
            side_effect=[RuntimeError("source unavailable"), ("https://media.example/good", {})],
        ), patch("bot.discord.FFmpegOpusAudio", return_value=MagicMock()):
            started = await player.start_next()

        self.assertTrue(started)
        self.assertEqual(player.current, good_track)
        self.assertEqual(len(voice.played), 1)
        self.assertEqual(len(player.queue), 0)


class CommandRegistrationTests(unittest.TestCase):
    def test_member_commands_are_global_and_not_admin_restricted(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "licenses.sqlite3"
            with patch("bot.DATABASE_PATH", str(database_path)):
                client = bot.create_bot(["BM-TEST-KEY"])
                for name in ("help", "play", "queue", "nowplaying", "pause", "resume", "skip", "previous", "stop"):
                    command = client.tree.get_command(name)
                    self.assertIsNotNone(command, f"Missing /{name}")
                    self.assertIsNone(
                        command.default_permissions,
                        f"/{name} should remain visible to all members.",
                    )

    def test_setup_commands_are_visible_but_runtime_admin_checked(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "licenses.sqlite3"
            with patch("bot.DATABASE_PATH", str(database_path)):
                client = bot.create_bot(["BM-TEST-KEY"])
                connect = client.tree.get_command("connect")
                license_group = client.tree.get_command("license")
                activate = license_group.get_command("activate")
                self.assertIsNone(connect.default_permissions)
                self.assertIsNone(activate.default_permissions)
                self.assertTrue(connect.checks)
                self.assertTrue(activate.checks)

    def test_license_key_is_not_a_slash_command_argument(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "licenses.sqlite3"
            with patch("bot.DATABASE_PATH", str(database_path)):
                client = bot.create_bot(["BM-TEST-KEY"])
                license_group = client.tree.get_command("license")

                self.assertIsNotNone(license_group)
                activate_command = license_group.get_command("activate")
                self.assertIsNotNone(activate_command)
                self.assertEqual(
                    activate_command.parameters,
                    [],
                    "License keys must be entered through the private modal, not command options.",
                )


if __name__ == "__main__":
    unittest.main()
