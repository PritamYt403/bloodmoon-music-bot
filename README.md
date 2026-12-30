# 🌙 BloodMoon Music VIP Bot

A Discord music bot with YouTube search, member-selected results, one shared queue per server, automatic next-track playback, and secure server-bound license activation.

**Made by PritamGaming**

## Features

- `/play song_or_url` — any member can search YouTube by song name or submit a public YouTube link.
- Fast flat YouTube search returns up to five results; only the selected result is resolved for playback.
- All member requests join the same queue for that Discord server.
- When a song finishes, the next queued song starts automatically.
- If a selected video cannot play, it is reported and later queue items are not blocked.
- Queue capacity: 50 waiting tracks per server, with at most five tracks per member including the currently playing track.
- `/play` rate limit: three requests per member every ten seconds.
- Member commands: `/help`, `/play`, `/queue`, `/nowplaying`, `/pause`, `/resume`, `/skip`, `/previous`, and `/stop`.
- Administrator setup commands: `/license activate` and `/connect`. They remain visible in the slash-command picker but reject non-administrators when invoked.
- One license key is bound to one Discord server and one activating administrator.
- Failed license attempts are stored in SQLite; five incorrect attempts within ten minutes lock that administrator out for one hour, and twenty failed attempts across a server lock that server's activation for one hour.
- License keys are stored as SHA-256 hashes, not plaintext.
- Optional VPS auto-connect: the service joins a configured voice channel after startup and disconnects when the service shuts down normally.
- FFmpeg Opus playback, Deno JavaScript runtime support, private environment configuration, and a systemd service.

## Requirements

- Ubuntu 24.04+ or Debian 13+.
- Python 3.12+.
- FFmpeg with the `libopus` encoder.
- Deno for yt-dlp YouTube JavaScript challenge support.
- A Discord bot application and a private license key.

## Install on a fresh VPS

Run as root:

~~~bash
apt-get update
apt-get install -y git
git clone https://github.com/PritamYt403/bloodmoon-music-bot.git /opt/bloodmoon-music-bot
cd /opt/bloodmoon-music-bot
bash install.sh
~~~

The installer installs system dependencies, creates a restricted `bloodmoon` Linux service account, creates the Python virtual environment, asks privately for the Discord bot token and configured license key, stores the protected environment file at `/etc/bloodmoon-music/bot.env`, and creates `/var/lib/bloodmoon-music/licenses.sqlite3`.

Never paste the bot token or license key into GitHub, chat messages, or screenshots.

## Automatic voice-channel connection

This is the recommended VPS setup. The service automatically joins the configured voice channel after Discord login, and leaves the channel when the service is stopped cleanly or the VPS shuts down normally.

### 1. Copy the Discord IDs

In Discord, enable **User Settings → Advanced → Developer Mode**.

Copy:
- **Server ID** from the Discord server menu.
- **Voice Channel ID** from the music voice-channel menu.

The bot needs `View Channel`, `Connect`, and `Speak` permissions in that voice channel.

### 2. Edit the private VPS configuration

~~~bash
nano /etc/bloodmoon-music/bot.env
~~~

Set these two values to your numeric Discord IDs (do not add quotes):

~~~dotenv
DISCORD_GUILD_ID=YOUR_DISCORD_SERVER_ID
DISCORD_VOICE_CHANNEL_ID=YOUR_MUSIC_VOICE_CHANNEL_ID
~~~

Save in nano with **Ctrl+O**, Enter, then **Ctrl+X**.

The bot license must first be activated by a server Administrator using `/license activate` in that same Discord server. After activation, a service restart will auto-connect to the configured channel.

**Existing installation note:** the installer preserves the existing SQLite database. When upgrading from a version that stored license activation only by Discord user, the database is migrated automatically; the same Administrator who originally activated the configured key must run `/license activate` once after updating to bind that existing key to this server. No new key is required when the configured key and activating Administrator are unchanged.

### 3. Restart and verify

~~~bash
systemctl restart bloodmoon-music
systemctl status bloodmoon-music --no-pager
journalctl -u bloodmoon-music -n 60 --no-pager
~~~

Look for the log line `Auto-connected to voice channel`. If it fails, the log identifies whether the IDs are wrong, the channel is not a standard voice channel, the license is not active for that server, or the bot lacks Connect/Speak permissions.

`/connect` remains available as an Administrator-only manual fallback.

**Shutdown behavior:** `systemctl stop bloodmoon-music`, a normal VPS reboot, or a normal OS shutdown sends SIGINT to the service. The bot stops playback and disconnects its voice client before exiting. A provider-side hard power cut or forced suspension cannot guarantee a graceful Discord leave; Discord will eventually clear the dropped connection.

## Commands

| Command | Who can use it | Purpose |
| --- | --- | --- |
| `/help` | All members | Show the command list and permissions. |
| `/play song_or_url` | All members | Search YouTube or add a public YouTube link to the shared queue. |
| `/queue` | All members | Show the current song and upcoming queue. |
| `/nowplaying` | All members | Show the current song. |
| `/pause`, `/resume` | All members | Pause or resume playback. |
| `/skip`, `/previous` | All members | Skip or replay a previous track. |
| `/stop` | All members | Stop playback and clear the shared queue. |
| `/license activate` | Server Administrators | Activate the private license for this server. |
| `/connect` | Server Administrators | Manually choose a voice channel. |

All commands are globally synced and visible in the Discord slash-command picker. Authorization is checked again by the bot when a command is executed; command visibility is not used as a security boundary. Member music commands work after a server Administrator activates that server's license once.

## Update an existing VPS

The installer preserves `/etc/bloodmoon-music/bot.env` and the SQLite license database. To update the code:

~~~bash
cd /opt/bloodmoon-music-bot
git fetch origin
git stash push -u -m "pre-bloodmoon-update"
git pull --ff-only origin main
bash install.sh
~~~

Then configure the voice channel (one-time setup or when changing channels):

~~~bash
nano /etc/bloodmoon-music/bot.env
~~~

Set `DISCORD_GUILD_ID` and `DISCORD_VOICE_CHANNEL_ID`, save, and restart:

~~~bash
systemctl restart bloodmoon-music
systemctl status bloodmoon-music --no-pager
journalctl -u bloodmoon-music -n 60 --no-pager
~~~

The `git stash` step preserves local uncommitted files as a backup; it does not alter the private environment file under `/etc`.

## Service management

~~~bash
systemctl status bloodmoon-music
systemctl restart bloodmoon-music
systemctl stop bloodmoon-music
journalctl -u bloodmoon-music -f
~~~

Configuration is stored in `/etc/bloodmoon-music/bot.env`. The SQLite license database is stored in `/var/lib/bloodmoon-music/licenses.sqlite3`; back it up securely.

## Playback notes

Search is YouTube-only. Flat search keeps result selection quick, and full stream extraction happens only for the selected song when it is ready to play. Deno and yt-dlp EJS support handle YouTube JavaScript challenges; the bot prefers an HLS-capable stream where available and passes yt-dlp's HTTP headers to FFmpeg.

YouTube can change its delivery system or restrict individual videos. No bot can guarantee that every video will always be playable; if YouTube rejects one video, the player reports the error and continues with the next queued track when possible. The bot does not bypass provider access controls.

## Development and tests

~~~bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m compileall -q bot.py core.py tests
python -m unittest discover -s tests -v
~~~

GitHub Actions checks Python compilation, shell installer syntax, unit tests, FFmpeg, and the Opus encoder.

---

**Made by PritamGaming**
