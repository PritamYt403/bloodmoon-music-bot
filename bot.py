from __future__ import annotations

import asyncio
import logging
import os
import shlex
import shutil
from collections import deque
from dataclasses import dataclass

import discord
import yt_dlp
from discord import app_commands

from core import LicenseError, LicenseStore, format_duration, validate_media_url


BOT_NAME = "BloodMoon Music VIP Bot"
FOOTER = "Made by PritamGaming"
DATABASE_PATH = os.getenv("DATABASE_PATH", "data/licenses.sqlite3")
FFMPEG_PATH = os.getenv("FFMPEG_PATH", "ffmpeg")
DISCORD_GUILD_ID = os.getenv("DISCORD_GUILD_ID", "").strip()
DISCORD_VOICE_CHANNEL_ID = os.getenv("DISCORD_VOICE_CHANNEL_ID", "").strip()
MAX_QUEUE_SIZE = 50
MAX_TRACKS_PER_MEMBER = 5

YTDL_OPTIONS = {
    # Prefer an HLS audio stream where YouTube provides one. This avoids
    # many short-lived GVS URLs that can require a per-video PO Token.
    "format": "bestaudio[protocol^=m3u8]/bestaudio/best",
    "noplaylist": True,
    "quiet": True,
    "no_warnings": True,
    "ignoreerrors": False,
    "socket_timeout": 15,
    "retries": 1,
    "fragment_retries": 2,
    "extractor_retries": 1,
    "extractor_args": {
        "youtube": {
            "player_client": ["web_safari"],
        },
    },
}

# Flat search avoids resolving media URLs for all five search results.
# The selected track is extracted again with full playback options.
SEARCH_OPTIONS = {
    **YTDL_OPTIONS,
    "extract_flat": "in_playlist",
    "playlistend": 5,
    "socket_timeout": 8,
}


@dataclass(frozen=True)
class Track:
    title: str
    webpage_url: str
    duration: int | None
    requester_id: int
    requester_name: str


def _normalise_track(entry: dict, requester_id: int, requester_name: str) -> Track | None:
    if not entry:
        return None
    webpage_url = entry.get("webpage_url") or entry.get("original_url")
    if not webpage_url:
        # Flat YouTube search entries can expose only the video ID.
        video_id = str(entry.get("id") or "").strip()
        raw_url = str(entry.get("url") or "").strip()
        if raw_url.startswith(("https://", "http://")):
            webpage_url = raw_url
        elif video_id:
            webpage_url = f"https://www.youtube.com/watch?v={video_id}"
    if not webpage_url:
        return None
    title = str(entry.get("title") or "Unknown track").strip()[:180]
    raw_duration = entry.get("duration")
    try:
        duration = int(raw_duration) if raw_duration is not None else None
    except (TypeError, ValueError, OverflowError):
        duration = None
    return Track(
        title=title or "Unknown track",
        webpage_url=str(webpage_url),
        duration=duration,
        requester_id=requester_id,
        requester_name=requester_name[:80],
    )


def _tracks_from_search_info(
    info: dict | None, requester_id: int, requester_name: str
) -> list[Track]:
    if not info:
        return []
    entries = info.get("entries")
    if entries is None:
        entries = [info]

    tracks: list[Track] = []
    for entry in entries:
        track = _normalise_track(entry, requester_id, requester_name)
        if track:
            tracks.append(track)
        if len(tracks) >= 5:
            break
    return tracks


def search_tracks(
    query: str, requester_id: int, requester_name: str
) -> list[Track]:
    query = query.strip()
    if not query or len(query) > 200:
        raise ValueError("Enter a song name or a shorter link.")

    if query.lower().startswith(("http://", "https://")):
        with yt_dlp.YoutubeDL(YTDL_OPTIONS) as ydl:
            info = ydl.extract_info(validate_media_url(query), download=False)
        return _tracks_from_search_info(info, requester_id, requester_name)

    # Search YouTube only. Flat extraction returns titles/URLs quickly;
    # full media extraction happens only after the member selects a result.
    with yt_dlp.YoutubeDL(SEARCH_OPTIONS) as ydl:
        info = ydl.extract_info(f"ytsearch5:{query}", download=False)
    return _tracks_from_search_info(info, requester_id, requester_name)


def resolve_stream_url(webpage_url: str) -> tuple[str, dict[str, str]]:
    with yt_dlp.YoutubeDL(YTDL_OPTIONS) as ydl:
        info = ydl.extract_info(webpage_url, download=False)

    if not info:
        raise RuntimeError("The audio source returned no information.")
    if info.get("entries"):
        info = next((item for item in info["entries"] if item), None)
    if not info:
        raise RuntimeError("No playable audio stream was found.")

    stream_url = info.get("url")
    if not stream_url:
        audio_formats = [
            item
            for item in info.get("formats", [])
            if item.get("url") and item.get("acodec") not in (None, "none")
        ]
        if audio_formats:
            audio_formats.sort(
                key=lambda item: (
                    item.get("abr") or item.get("tbr") or 0,
                    item.get("filesize") or 0,
                ),
                reverse=True,
            )
            stream_url = audio_formats[0]["url"]

    if not stream_url:
        raise RuntimeError("No playable audio stream was found.")

    selected_format = next(
        (
            item
            for item in info.get("formats", [])
            if item.get("url") == stream_url
        ),
        None,
    )
    http_headers = dict(info.get("http_headers") or {})
    if selected_format:
        http_headers.update(selected_format.get("http_headers") or {})

    safe_headers: dict[str, str] = {}
    for name, value in http_headers.items():
        header_name = str(name)
        header_value = str(value)
        if (
            header_name
            and value is not None
            and not any(char in header_name for char in "\r\n")
            and not any(char in header_value for char in "\r\n")
        ):
            safe_headers[header_name] = header_value

    return str(stream_url), safe_headers


def build_ffmpeg_before_options(http_headers: dict[str, str]) -> str:
    header_block = "".join(
        f"{name}: {value}\r\n"
        for name, value in http_headers.items()
    )
    options = (
        "-nostdin -reconnect 1 -reconnect_streamed 1 "
        "-reconnect_delay_max 5"
    )
    if header_block:
        options += f" -headers {shlex.quote(header_block)}"
    return options


class MusicPlayer:
    def __init__(self, bot: "BloodMoonBot", guild_id: int):
        self.bot = bot
        self.guild_id = guild_id
        self.queue: deque[Track] = deque()
        self.history: deque[Track] = deque(maxlen=50)
        self.current: Track | None = None
        self._lock = asyncio.Lock()
        self._pending_action: str | None = None
        self._pending_previous: Track | None = None
        self._end_pending = False
        self.last_error: str | None = None

    @property
    def guild(self) -> discord.Guild | None:
        return self.bot.get_guild(self.guild_id)

    @property
    def voice_client(self) -> discord.VoiceClient | None:
        guild = self.guild
        return guild.voice_client if guild else None

    async def enqueue(self, track: Track) -> int:
        # All member requests in a guild share this player and queue.
        async with self._lock:
            if len(self.queue) >= MAX_QUEUE_SIZE:
                raise ValueError(f"The queue is full (maximum {MAX_QUEUE_SIZE} tracks).")
            member_pending = sum(
                queued.requester_id == track.requester_id for queued in self.queue
            )
            if self.current and self.current.requester_id == track.requester_id:
                member_pending += 1
            if member_pending >= MAX_TRACKS_PER_MEMBER:
                raise ValueError(
                    f"You can have at most {MAX_TRACKS_PER_MEMBER} of your songs "
                    "playing or waiting in this server's queue."
                )
            self.queue.append(track)
            self.last_error = None
            await self._start_next_locked()
            return len(self.queue)

    async def start_next(self) -> bool:
        async with self._lock:
            return await self._start_next_locked()

    async def _start_next_locked(self) -> bool:
        """Start the next playable queue entry while the player lock is held."""
        if self._end_pending:
            return False

        voice = self.voice_client
        if voice is None or not voice.is_connected():
            return False
        if voice.is_playing() or voice.is_paused():
            return False

        while self.queue:
            track = self.queue.popleft()
            try:
                # Resolve a fresh YouTube media URL only when this track is up.
                stream_url, http_headers = await asyncio.to_thread(
                    resolve_stream_url, track.webpage_url
                )
                source = discord.FFmpegOpusAudio(
                    stream_url,
                    executable=FFMPEG_PATH,
                    bitrate=128,
                    before_options=build_ffmpeg_before_options(http_headers),
                    options="-vn -sn -dn",
                )
                self.current = track
                self.last_error = None
                voice.play(source, after=self._after_callback)
                logging.info(
                    "Started playback in guild %s: %s",
                    self.guild_id,
                    track.title,
                )
                return True
            except Exception as exc:
                self.last_error = (
                    f"Audio could not start ({type(exc).__name__}). "
                    "Try another YouTube search result or public YouTube link."
                )
                logging.exception("Could not start track: %s", track.title)
                self.current = None

        return False

    def _after_callback(self, error: Exception | None) -> None:
        # discord.py calls this on its audio thread. Mark the handoff before
        # scheduling so a simultaneous /play request cannot race queue cleanup.
        self._end_pending = True
        try:
            asyncio.run_coroutine_threadsafe(
                self._on_track_end(error), self.bot.loop
            )
        except RuntimeError:
            logging.debug("Playback callback arrived while the bot was shutting down.")

    async def _wait_for_voice_idle(self, voice: discord.VoiceClient) -> None:
        """Give discord.py's audio thread time to finish its callback handoff."""
        for _ in range(40):
            if not voice.is_playing() and not voice.is_paused():
                return
            await asyncio.sleep(0.05)
        logging.warning(
            "Voice player did not become idle within 2 seconds after track completion."
        )

    async def _on_track_end(self, error: Exception | None) -> None:
        # Completion, queue mutation and next-track startup are serialized with
        # incoming member requests and playback controls.
        async with self._lock:
            voice = self.voice_client
            if voice and voice.is_connected():
                await self._wait_for_voice_idle(voice)

            if error:
                logging.error("Audio playback ended with an error: %s", error)

            action = self._pending_action
            self._pending_action = None
            finished = self.current

            if action == "stop":
                self.queue.clear()
                self.history.clear()
            elif action == "previous":
                if finished:
                    self.queue.appendleft(finished)
                if self._pending_previous:
                    self.queue.appendleft(self._pending_previous)
            elif finished:
                self.history.append(finished)

            self._pending_previous = None
            self.current = None
            self._end_pending = False

            if action != "stop":
                await self._start_next_locked()

    async def skip(self) -> None:
        async with self._lock:
            voice = self.voice_client
            if voice and voice.is_connected() and (
                voice.is_playing() or voice.is_paused()
            ):
                self._pending_action = "skip"
                voice.stop()
                return
            await self._start_next_locked()

    async def previous(self) -> None:
        async with self._lock:
            if not self.history:
                raise ValueError("There is no previous track in the listening history.")

            previous_track = self.history.pop()
            voice = self.voice_client
            if voice and voice.is_connected() and (
                voice.is_playing() or voice.is_paused()
            ):
                self._pending_previous = previous_track
                self._pending_action = "previous"
                voice.stop()
                return

            self.queue.appendleft(previous_track)
            await self._start_next_locked()

    async def stop(self) -> None:
        async with self._lock:
            self.queue.clear()
            voice = self.voice_client
            if voice and voice.is_connected() and (
                voice.is_playing() or voice.is_paused()
            ):
                self._pending_action = "stop"
                voice.stop()
                return

            self.current = None
            self.history.clear()
            self._pending_action = None
            self._pending_previous = None
            self._end_pending = False

    async def resume(self) -> str:
        async with self._lock:
            voice = self.voice_client
            if voice and voice.is_connected() and voice.is_paused():
                voice.resume()
                return "Playback resumed."
            if voice and voice.is_connected() and not voice.is_playing():
                started = await self._start_next_locked()
                if started:
                    return "Started the next queued track."
        return "Nothing is paused and there are no queued tracks."


class BloodMoonBot(discord.Client):
    def __init__(self, license_keys: list[str]):
        intents = discord.Intents.default()
        intents.guilds = True
        intents.voice_states = True
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        self.licenses = LicenseStore(DATABASE_PATH, license_keys)
        self.players: dict[int, MusicPlayer] = {}
        self._auto_connect_lock = asyncio.Lock()
        self._closing = False

    def player_for(self, guild_id: int) -> MusicPlayer:
        if guild_id not in self.players:
            self.players[guild_id] = MusicPlayer(self, guild_id)
        return self.players[guild_id]

    def has_active_license(self, guild_id: int | str) -> bool:
        """A license unlocks only the Discord server that activated it."""
        return self.licenses.has_active_license(guild_id)

    async def auto_connect_configured_channel(
        self, expected_guild_id: int | None = None
    ) -> bool:
        """Connect to the configured voice channel after login/license activation."""
        if self._closing:
            return False
        if not DISCORD_GUILD_ID and not DISCORD_VOICE_CHANNEL_ID:
            logging.info(
                "Auto-connect disabled. Set DISCORD_GUILD_ID and "
                "DISCORD_VOICE_CHANNEL_ID in /etc/bloodmoon-music/bot.env."
            )
            return False
        if not DISCORD_GUILD_ID or not DISCORD_VOICE_CHANNEL_ID:
            logging.error(
                "Auto-connect requires both DISCORD_GUILD_ID and "
                "DISCORD_VOICE_CHANNEL_ID."
            )
            return False
        if not DISCORD_GUILD_ID.isdigit() or not DISCORD_VOICE_CHANNEL_ID.isdigit():
            logging.error("Auto-connect IDs must contain digits only.")
            return False

        guild_id = int(DISCORD_GUILD_ID)
        channel_id = int(DISCORD_VOICE_CHANNEL_ID)
        if expected_guild_id is not None and guild_id != expected_guild_id:
            return False
        if not self.has_active_license(guild_id):
            logging.warning(
                "Auto-connect skipped: this Discord server has not activated its license."
            )
            return False

        async with self._auto_connect_lock:
            if self._closing:
                return False
            guild = self.get_guild(guild_id)
            if guild is None:
                logging.error(
                    "Auto-connect failed: bot is not in configured server %s.",
                    guild_id,
                )
                return False
            try:
                channel = self.get_channel(channel_id)
                if channel is None:
                    channel = await self.fetch_channel(channel_id)
                if not isinstance(channel, discord.VoiceChannel):
                    logging.error(
                        "Auto-connect failed: channel %s is not a standard voice channel.",
                        channel_id,
                    )
                    return False
                if channel.guild.id != guild_id:
                    logging.error(
                        "Auto-connect failed: channel %s belongs to another server.",
                        channel_id,
                    )
                    return False

                bot_member = guild.me
                if bot_member is None and self.user is not None:
                    bot_member = await guild.fetch_member(self.user.id)
                permissions = (
                    channel.permissions_for(bot_member) if bot_member else None
                )
                if not permissions or not permissions.connect or not permissions.speak:
                    logging.error(
                        "Auto-connect requires Connect and Speak permissions "
                        "in voice channel %s.",
                        channel_id,
                    )
                    return False

                voice = guild.voice_client
                already_connected = bool(
                    voice
                    and voice.is_connected()
                    and voice.channel
                    and voice.channel.id == channel_id
                )
                if voice and voice.is_connected():
                    if not already_connected:
                        await voice.move_to(channel)
                    await guild.change_voice_state(
                        channel=channel, self_mute=False, self_deaf=True
                    )
                else:
                    await channel.connect(self_deaf=True, self_mute=False)

                logging.info(
                    "Auto-connected to voice channel '%s' in server '%s'.",
                    channel.name,
                    guild.name,
                )
                return True
            except (
                discord.Forbidden,
                discord.NotFound,
                discord.HTTPException,
                discord.ClientException,
                asyncio.TimeoutError,
                OSError,
            ):
                logging.exception("Could not auto-connect to configured voice channel.")
                return False

    async def setup_hook(self) -> None:
        synced = await self.tree.sync()
        self.add_view(MusicControls(self))
        logging.info(
            "Synced %s global commands and registered persistent music controls.",
            len(synced),
        )

    async def on_ready(self) -> None:
        logging.info("%s online as %s", BOT_NAME, self.user)
        if not shutil.which(FFMPEG_PATH):
            logging.error("FFmpeg was not found. Install FFmpeg before playing audio.")

        # A gateway reconnect leaves queues cleared by on_disconnect. Reset the
        # old audio-thread handoff flags so future /play requests can start.
        for player in self.players.values():
            player._pending_action = None
            player._pending_previous = None
            player._end_pending = False

        await self.auto_connect_configured_channel()

    async def on_disconnect(self) -> None:
        # On a Discord gateway disconnect, stop stale playback and leave voice.
        # on_ready will attempt the configured auto-connect after reconnection.
        if self.voice_clients:
            logging.warning("Discord gateway disconnected; leaving voice channels.")
        for player in self.players.values():
            player.queue.clear()
            player.history.clear()
            player.current = None
            player._pending_action = "stop"
            player._pending_previous = None
            player._end_pending = True
        for voice in list(self.voice_clients):
            try:
                voice.stop()
                await voice.disconnect(force=True)
            except Exception:
                logging.exception("Could not leave voice after gateway disconnect.")

    async def close(self) -> None:
        # systemd sends SIGINT on normal stop/reboot; leave Discord voice cleanly.
        self._closing = True
        for player in self.players.values():
            player.queue.clear()
            player.history.clear()
            player._pending_action = "stop"
            player._pending_previous = None
            player._end_pending = True
        for voice in list(self.voice_clients):
            try:
                voice.stop()
                await voice.disconnect(force=True)
            except Exception:
                logging.exception("Could not disconnect a voice client during shutdown.")
        await super().close()
        logging.info("BloodMoon Music stopped; voice connections were closed.")


def make_track_embed(track: Track, playing: bool) -> discord.Embed:
    heading = "Now Playing" if playing else "Added to Queue"
    embed = discord.Embed(
        title=f"{BOT_NAME} • {heading}",
        description=f"**[{discord.utils.escape_markdown(track.title)}]({track.webpage_url})**",
        color=discord.Color.from_rgb(132, 83, 255),
    )
    embed.add_field(name="Duration", value=format_duration(track.duration), inline=True)
    embed.add_field(name="Requested by", value=discord.utils.escape_markdown(track.requester_name), inline=True)
    embed.set_footer(text=FOOTER)
    return embed


class MusicControls(discord.ui.View):
    def __init__(self, bot: BloodMoonBot):
        super().__init__(timeout=None)
        self.bot = bot

    async def _authorised(self, interaction: discord.Interaction) -> bool:
        if interaction.guild_id is None:
            await interaction.response.send_message(
                "Use these controls inside the server where playback was started.",
                ephemeral=True,
            )
            return False
        if not self.bot.has_active_license(interaction.guild_id):
            await interaction.response.send_message(
                "Ask a server administrator to activate the music bot license first.",
                ephemeral=True,
            )
            return False
        # Playback controls are shared by all members after the bot license
        # has been activated by a server administrator.
        return True

    async def on_error(
        self,
        interaction: discord.Interaction,
        error: Exception,
        item: discord.ui.Item,
    ) -> None:
        logging.exception("Music control failed.", exc_info=error)
        message = "That control could not be completed. Check the bot connection and try again."
        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            logging.exception("Could not report music-control failure.")

    @discord.ui.button(label="Stop", style=discord.ButtonStyle.danger, emoji="⏹️", custom_id="bloodmoon_music:stop")
    async def stop_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await self._authorised(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        player = self.bot.player_for(interaction.guild_id)
        await player.stop()
        await interaction.followup.send(
            "Playback stopped and queue cleared.", ephemeral=True
        )

    @discord.ui.button(label="Next", style=discord.ButtonStyle.primary, emoji="⏭️", custom_id="bloodmoon_music:next")
    async def next_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await self._authorised(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        player = self.bot.player_for(interaction.guild_id)
        await player.skip()
        await interaction.followup.send(
            "Skipped to the next track.", ephemeral=True
        )

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary, emoji="⏮️", custom_id="bloodmoon_music:previous")
    async def previous_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await self._authorised(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            player = self.bot.player_for(interaction.guild_id)
            await player.previous()
        except ValueError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        await interaction.followup.send(
            "Playing the previous track.", ephemeral=True
        )

    @discord.ui.button(label="Pause / Resume", style=discord.ButtonStyle.success, emoji="⏯️", custom_id="bloodmoon_music:pause_resume")
    async def pause_resume_button(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await self._authorised(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        player = self.bot.player_for(interaction.guild_id)
        voice = player.voice_client
        if voice is None or not voice.is_connected():
            message = "The bot is not connected. Run /connect first."
        elif voice.is_paused():
            voice.resume()
            message = "Playback resumed."
        elif voice.is_playing():
            voice.pause()
            message = "Playback paused."
        else:
            message = await player.resume()
        await interaction.followup.send(message, ephemeral=True)


class VoiceChannelSelect(discord.ui.Select):
    def __init__(self, parent: "VoiceChannelPicker", channels: list[discord.VoiceChannel]):
        self.picker = parent
        options = [
            discord.SelectOption(
                label=channel.name[:100],
                value=str(channel.id),
                description=f"{len(channel.members)} member(s)",
            )
            for channel in channels[:25]
        ]
        super().__init__(
            placeholder="Choose a voice channel",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.picker.connect_selected(interaction, self.values[0])


class VoiceChannelPicker(discord.ui.View):
    def __init__(
        self,
        bot: BloodMoonBot,
        requester_id: int,
        channels: list[discord.VoiceChannel],
    ):
        super().__init__(timeout=120)
        self.bot = bot
        self.requester_id = requester_id
        self.add_item(VoiceChannelSelect(self, channels))

    async def connect_selected(
        self, interaction: discord.Interaction, channel_id: str
    ) -> None:
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message(
                "Only the administrator who opened this selector can use it.",
                ephemeral=True,
            )
            return
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message(
                "Only server administrators can connect the music bot.",
                ephemeral=True,
            )
            return
        if not self.bot.has_active_license(interaction.guild_id):
            await interaction.response.send_message(
                "A server administrator must activate the bot license first.",
                ephemeral=True,
            )
            return

        guild = interaction.guild
        channel = guild.get_channel(int(channel_id)) if guild else None
        if not isinstance(channel, discord.VoiceChannel):
            await interaction.response.send_message(
                "That voice channel is no longer available.",
                ephemeral=True,
            )
            return

        member = guild.me
        permissions = channel.permissions_for(member) if member else None
        if not permissions or not permissions.connect or not permissions.speak:
            await interaction.response.send_message(
                "The bot needs Connect and Speak permissions in that channel.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            voice = guild.voice_client
            already_connected = bool(
                voice
                and voice.is_connected()
                and voice.channel
                and voice.channel.id == channel.id
            )
            if voice and voice.is_connected():
                if not already_connected:
                    await voice.move_to(channel)
                # Explicitly clear self-mute on every connect/move attempt.
                # Self-deaf only stops incoming audio; music output still works.
                await guild.change_voice_state(
                    channel=channel, self_mute=False, self_deaf=True
                )
            else:
                await channel.connect(self_deaf=True, self_mute=False)

            message = (
                f"Already connected to **{channel.name}**."
                if already_connected
                else f"Connected to **{channel.name}**."
            )
            await interaction.followup.send(message, ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send(
                "Discord denied the voice connection. Check Connect and Speak permissions.",
                ephemeral=True,
            )
        except (discord.ClientException, asyncio.TimeoutError, OSError):
            logging.exception("Voice connection failed.")
            await interaction.followup.send(
                "Could not connect to that channel. Check the bot permissions and try again.",
                ephemeral=True,
            )


class TrackSelect(discord.ui.Select):
    def __init__(
        self,
        parent: "TrackSearchView",
        tracks: list[Track],
    ):
        self.picker = parent
        options = [
            discord.SelectOption(
                label=track.title[:100] or "Unknown track",
                value=str(index),
                description=f"Duration: {format_duration(track.duration)}"[:100],
            )
            for index, track in enumerate(tracks[:5])
        ]
        super().__init__(
            placeholder="Select the correct song",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.picker.add_selected(interaction, int(self.values[0]))


class TrackSearchView(discord.ui.View):
    def __init__(
        self,
        bot: BloodMoonBot,
        player: MusicPlayer,
        requester_id: int,
        tracks: list[Track],
    ):
        super().__init__(timeout=90)
        self.bot = bot
        self.player = player
        self.requester_id = requester_id
        self.tracks = tracks
        self.add_item(TrackSelect(self, tracks))

    async def add_selected(
        self, interaction: discord.Interaction, selected_index: int
    ) -> None:
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message(
                "Only the person who searched can choose a result.", ephemeral=True
            )
            return
        if not self.bot.has_active_license(interaction.guild_id):
            await interaction.response.send_message(
                "Ask a server administrator to activate the music bot license first.",
                ephemeral=True,
            )
            return
        if not self.player.voice_client or not self.player.voice_client.is_connected():
            await interaction.response.send_message(
                "The bot is not connected. Ask an administrator to run /connect first.",
                ephemeral=True,
            )
            return

        track = self.tracks[selected_index]
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await self.player.enqueue(track)
        except ValueError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return

        is_playing = self.player.current is track
        queued_tracks = list(self.player.queue)
        position = next(
            (index for index, queued in enumerate(queued_tracks, start=1) if queued is track),
            None,
        )
        if not is_playing and position is None:
            await interaction.followup.send(
                self.player.last_error
                or "YouTube could not start that video. Try another search result.",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            embed=make_track_embed(track, is_playing),
            view=MusicControls(self.bot),
            ephemeral=False,
        )
        if not is_playing:
            await interaction.followup.send(
                f"Added to this server's shared queue at position {position}.",
                ephemeral=True,
            )



class LicenseActivationModal(discord.ui.Modal, title="BloodMoon License Activation"):
    license_key = discord.ui.TextInput(
        label="Private license key",
        placeholder="Enter your BloodMoon license key",
        required=True,
        min_length=1,
        max_length=128,
        style=discord.TextStyle.short,
    )

    def __init__(
        self,
        client: BloodMoonBot,
        guild_id: int,
        admin_id: int,
    ):
        super().__init__(timeout=180)
        self.client = client
        self.guild_id = guild_id
        self.admin_id = admin_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if (
            interaction.guild_id != self.guild_id
            or interaction.user.id != self.admin_id
            or not interaction.user.guild_permissions.administrator
        ):
            await interaction.response.send_message(
                "Only the administrator who opened this form can activate this server's license.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            result = self.client.licenses.activate(
                str(self.license_key.value),
                interaction.user.id,
                interaction.guild_id,
            )
        except LicenseError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return

        connected = await self.client.auto_connect_configured_channel(
            interaction.guild_id
        )
        if result == "already_active":
            message = "This Discord server's license is already active."
        else:
            message = "License activated successfully for this Discord server."
        if connected:
            message += " The bot has joined your configured voice channel."
        else:
            message += (
                " Set DISCORD_GUILD_ID and DISCORD_VOICE_CHANNEL_ID in "
                "/etc/bloodmoon-music/bot.env, then restart the service for auto-connect."
            )
        await interaction.followup.send(message, ephemeral=True)

    async def on_error(
        self, interaction: discord.Interaction, error: Exception
    ) -> None:
        logging.exception(
            "License activation modal failed.",
            exc_info=(type(error), error, error.__traceback__),
        )
        message = "License activation failed unexpectedly. Please try again."
        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            logging.exception("Could not report license activation failure.")


def create_bot(license_keys: list[str]) -> BloodMoonBot:
    client = BloodMoonBot(license_keys)

    # Commands remain visible; authorization is enforced server-side.
    def require_server_license(interaction: discord.Interaction) -> bool:
        if (
            interaction.guild_id is None
            or not client.has_active_license(interaction.guild_id)
        ):
            raise app_commands.CheckFailure(
                "This Discord server does not have an active BloodMoon Music license."
            )
        return True

    @client.tree.command(
        name="connect",
        description="Administrator: connect the music bot to a voice channel.",
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(administrator=True)
    async def connect(interaction: discord.Interaction) -> None:
        if not client.has_active_license(interaction.guild_id):
            await interaction.response.send_message(
                "Activate the bot license with /license activate first.",
                ephemeral=True,
            )
            return

        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "Use this command inside a server.", ephemeral=True
            )
            return
        member = guild.me
        channels = [
            channel
            for channel in guild.voice_channels
            if member
            and channel.permissions_for(member).connect
            and channel.permissions_for(member).speak
        ]
        if not channels:
            await interaction.response.send_message(
                "No voice channels are available with Connect and Speak permissions.",
                ephemeral=True,
            )
            return

        view = VoiceChannelPicker(client, interaction.user.id, channels)
        await interaction.response.send_message(
            "Select the voice channel for BloodMoon Music:\n\n**Made by PritamGaming**",
            view=view,
            ephemeral=True,
        )

    @client.tree.command(
        name="play",
        description="Search YouTube for a song or add a YouTube link to the shared queue.",
    )
    @app_commands.describe(
        song_or_url="Song name to search on YouTube, or a public YouTube link"
    )
    @app_commands.guild_only()
    @app_commands.check(require_server_license)
    @app_commands.checks.cooldown(
        3,
        10.0,
        key=lambda interaction: (interaction.guild_id, interaction.user.id),
    )
    async def play(interaction: discord.Interaction, song_or_url: str) -> None:
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "Use this command inside a server.", ephemeral=True
            )
            return
        if not client.has_active_license(interaction.guild_id):
            await interaction.response.send_message(
                "Ask a server administrator to run /license activate first.",
                ephemeral=True,
            )
            return
        if guild.voice_client is None or not guild.voice_client.is_connected():
            await interaction.response.send_message(
                "The bot is not connected. Ask an administrator to run /connect first.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            tracks = await asyncio.to_thread(
                search_tracks,
                song_or_url,
                interaction.user.id,
                interaction.user.display_name,
            )
        except (ValueError, yt_dlp.utils.DownloadError) as exc:
            await interaction.followup.send(
                f"Search failed: {str(exc)[:250]}", ephemeral=True
            )
            return
        except Exception:
            logging.exception("Unexpected YouTube search error.")
            await interaction.followup.send(
                "YouTube search failed unexpectedly. Please try again.",
                ephemeral=True,
            )
            return

        if not tracks:
            await interaction.followup.send(
                "No YouTube results found. Try another song name or public link.",
                ephemeral=True,
            )
            return

        player = client.player_for(guild.id)
        if song_or_url.strip().lower().startswith(("http://", "https://")):
            track = tracks[0]
            try:
                await player.enqueue(track)
            except ValueError as exc:
                await interaction.followup.send(str(exc), ephemeral=True)
                return
            is_playing = player.current is track
            queued_tracks = list(player.queue)
            position = next(
                (index for index, queued in enumerate(queued_tracks, start=1) if queued is track),
                None,
            )
            if not is_playing and position is None:
                await interaction.followup.send(
                    player.last_error
                    or "YouTube could not start that video. Try another public YouTube link.",
                    ephemeral=True,
                )
                return

            await interaction.followup.send(
                embed=make_track_embed(track, is_playing),
                view=MusicControls(client),
                ephemeral=False,
            )
            if not is_playing:
                await interaction.followup.send(
                    f"Added to this server's shared queue at position {position}.",
                    ephemeral=True,
                )
            return

        view = TrackSearchView(client, player, interaction.user.id, tracks)
        await interaction.followup.send(
            "Choose the exact YouTube result you want to hear:",
            view=view,
            ephemeral=True,
        )

    @client.tree.command(
        name="help",
        description="Show all BloodMoon Music commands and who can use them.",
    )
    @app_commands.guild_only()
    async def help_command(interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="BloodMoon Music VIP • Commands",
            description="All commands are visible to server members.",
            color=discord.Color.from_rgb(132, 83, 255),
        )
        embed.add_field(
            name="Member commands",
            value=(
                "/play song_or_url — search YouTube or add a YouTube link.\n"
                "/queue — view the shared server queue.\n"
                "/nowplaying — show the current song.\n"
                "/pause and /resume — control playback.\n"
                "/skip and /previous — change the current song.\n"
                "/stop — stop music and clear the queue."
            ),
            inline=False,
        )
        embed.add_field(
            name="Administrator commands",
            value=(
                "/license activate — activate the bot license once.\n"
                "/connect — choose the voice channel."
            ),
            inline=False,
        )
        embed.set_footer(text=FOOTER)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @client.tree.command(
        name="queue",
        description="Show this server's shared music queue.",
    )
    @app_commands.guild_only()
    @app_commands.check(require_server_license)
    async def queue_command(interaction: discord.Interaction) -> None:
        player = client.player_for(interaction.guild_id)
        lines = []
        if player.current:
            lines.append(
                f"Now playing: [{discord.utils.escape_markdown(player.current.title)}]"
                f"({player.current.webpage_url})"
            )
        else:
            lines.append("Now playing: Nothing")
        queued = list(player.queue)
        if queued:
            lines.append("")
            lines.append("Up next:")
            for index, track in enumerate(queued[:10], start=1):
                lines.append(
                    f"{index}. [{discord.utils.escape_markdown(track.title)}]"
                    f"({track.webpage_url}) — {format_duration(track.duration)}"
                )
            if len(queued) > 10:
                lines.append(f"...and {len(queued) - 10} more track(s).")
        else:
            lines.append("\nThe queue is empty.")
        embed = discord.Embed(
            title="BloodMoon Music • Shared Queue",
            description="\n".join(lines),
            color=discord.Color.from_rgb(132, 83, 255),
        )
        embed.set_footer(text=f"{len(queued)} track(s) waiting • {FOOTER}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @client.tree.command(
        name="nowplaying",
        description="Show the song currently playing in this server.",
    )
    @app_commands.guild_only()
    @app_commands.check(require_server_license)
    async def nowplaying(interaction: discord.Interaction) -> None:
        player = client.player_for(interaction.guild_id)
        if not player.current:
            await interaction.response.send_message(
                "Nothing is playing right now.", ephemeral=True
            )
            return
        await interaction.response.send_message(
            embed=make_track_embed(player.current, True), ephemeral=True
        )

    @client.tree.command(
        name="pause",
        description="Pause the music currently playing in this server.",
    )
    @app_commands.guild_only()
    @app_commands.check(require_server_license)
    async def pause_command(interaction: discord.Interaction) -> None:
        player = client.player_for(interaction.guild_id)
        voice = player.voice_client
        if voice and voice.is_connected() and voice.is_playing():
            voice.pause()
            message = "Playback paused."
        else:
            message = "There is no song playing to pause."
        await interaction.response.send_message(message, ephemeral=True)

    @client.tree.command(
        name="resume",
        description="Resume playback or start the next queued song.",
    )
    @app_commands.guild_only()
    @app_commands.check(require_server_license)
    async def resume_command(interaction: discord.Interaction) -> None:
        player = client.player_for(interaction.guild_id)
        message = await player.resume()
        await interaction.response.send_message(message, ephemeral=True)

    @client.tree.command(
        name="skip",
        description="Skip the current song and play the next queued song.",
    )
    @app_commands.guild_only()
    @app_commands.check(require_server_license)
    async def skip_command(interaction: discord.Interaction) -> None:
        player = client.player_for(interaction.guild_id)
        await player.skip()
        await interaction.response.send_message(
            "Skipped. The next queued song will start automatically.",
            ephemeral=True,
        )

    @client.tree.command(
        name="previous",
        description="Play the previous song from this server's history.",
    )
    @app_commands.guild_only()
    @app_commands.check(require_server_license)
    async def previous_command(interaction: discord.Interaction) -> None:
        player = client.player_for(interaction.guild_id)
        try:
            await player.previous()
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message(
            "Playing the previous song.", ephemeral=True
        )

    @client.tree.command(
        name="stop",
        description="Stop playback and clear this server's shared queue.",
    )
    @app_commands.guild_only()
    @app_commands.check(require_server_license)
    async def stop_command(interaction: discord.Interaction) -> None:
        player = client.player_for(interaction.guild_id)
        await player.stop()
        await interaction.response.send_message(
            "Playback stopped and the shared queue was cleared.",
            ephemeral=True,
        )

    license_group = app_commands.Group(
        name="license",
        description="Administrator license setup.",
    )

    @license_group.command(
        name="activate",
        description="Administrator: activate the private BloodMoon bot key.",
    )
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(administrator=True)
    async def activate(interaction: discord.Interaction) -> None:
        if client.has_active_license(interaction.guild_id):
            await interaction.response.send_message(
                "This Discord server already has an active BloodMoon Music license.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            LicenseActivationModal(client, interaction.guild_id, interaction.user.id)
        )

    client.tree.add_command(license_group)

    @client.tree.error
    async def on_app_command_error(
        interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        original = getattr(error, "original", error)
        logging.error(
            "Application command error: %s",
            original,
            exc_info=(type(original), original, original.__traceback__),
        )
        if isinstance(original, app_commands.MissingPermissions):
            message = "Only server administrators can use this command."
        elif isinstance(original, app_commands.NoPrivateMessage):
            message = "Use this command inside a server."
        elif isinstance(original, app_commands.CommandOnCooldown):
            message = (
                f"You're using /play too quickly. Try again in "
                f"{original.retry_after:.1f} seconds."
            )
        elif isinstance(original, app_commands.CheckFailure):
            message = str(original) or "This server is not authorized to use this command."
        else:
            message = "The command failed unexpectedly. Please try again."
        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            logging.exception("Could not send command error response.")

    return client


if __name__ == "__main__":
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    discord_token = os.getenv("DISCORD_TOKEN", "").strip()
    license_keys = [
        item.strip()
        for item in os.getenv("LICENSE_KEYS", "").split(",")
        if item.strip()
    ]
    if not discord_token:
        raise SystemExit("Missing DISCORD_TOKEN environment variable.")
    if not license_keys:
        raise SystemExit("Missing LICENSE_KEYS environment variable.")
    if not shutil.which(FFMPEG_PATH):
        logging.warning("FFmpeg was not found. Install it before using music playback.")
    create_bot(license_keys).run(discord_token)
