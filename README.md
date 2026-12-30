# 🌙 BloodMoon Music VIP Bot

A licensed Discord music bot with voice-channel selection, song search, per-server queues, playback controls, and persistent SQLite license activation.

**Made by PritamGaming**

## Features

- `/play song_or_url` — every member can search YouTube or submit a public YouTube link.
- Song-name searches use fast flat YouTube search and show up to five results; the requester selects the exact result.
- Every member's selected track joins one shared queue for that server.
- Automatically starts the next queued track after the current song finishes.
- Skips unavailable tracks and continues with the next playable queue item.
- Member commands: `/help`, `/play`, `/queue`, `/nowplaying`, `/pause`, `/resume`, `/skip`, `/previous`, and `/stop`.
- Administrator-only setup commands: `/connect` and `/license activate`.
- All commands remain visible in the Discord slash-command picker; setup commands reject non-administrators when invoked.
- One administrator activates the configured bot license once; all server members can then use music features.
- Playback buttons: Stop, Next, Previous, and Pause / Resume.
- SQLite stores SHA-256 license hashes, not the original license keys.
- FFmpeg receives the HTTP headers supplied by yt-dlp for the extracted stream.
- systemd service and installer for Ubuntu / Debian VPS hosting.

## Requirements

- Ubuntu 24.04 or newer, or Debian 13 or newer.
- Python 3.12 or newer.
- FFmpeg (installed automatically by the VPS installer).
- Deno JavaScript runtime (installed system-wide by the VPS installer for YouTube extraction).
- A Discord application with a bot user and a private license key.

## Install on a fresh VPS

Run these commands as `root` (or prefix them with `sudo`):

```bash
apt-get update
apt-get install -y git
git clone https://github.com/PritamYt403/bloodmoon-music-bot.git /opt/bloodmoon-music-bot
cd /opt/bloodmoon-music-bot
bash install.sh
```

The installer will:

1. Install Python, FFmpeg, and required system packages.
2. Create a restricted `bloodmoon` Linux service account.
3. Create a Python virtual environment and install the pinned requirements.
4. Ask privately for the Discord bot token and license key(s).
5. Store credentials in `/etc/bloodmoon-music/bot.env` with restricted permissions.
6. Keep the SQLite database in `/var/lib/bloodmoon-music/licenses.sqlite3`.
7. Install and enable the `bloodmoon-music.service` systemd unit.

The installer hides the token and license-key inputs while typing. In Discord, license keys are entered in a private modal rather than a slash-command option. Do not paste secrets into GitHub files, chat messages, or screenshots.

## Service management

```bash
systemctl status bloodmoon-music
systemctl restart bloodmoon-music
systemctl stop bloodmoon-music
journalctl -u bloodmoon-music -f
```

To update after a new GitHub commit:

```bash
cd /opt/bloodmoon-music-bot
git pull
bash install.sh
```

The installer keeps the existing private environment file and SQLite database. To change the token or configured license keys:

```bash
nano /etc/bloodmoon-music/bot.env
systemctl restart bloodmoon-music
```

Back up `/var/lib/bloodmoon-music/licenses.sqlite3` securely. It contains activated-license ownership records.

## Discord setup

1. Create the application and bot in the Discord Developer Portal.
2. Invite it with the `bot` and `applications.commands` scopes.
3. Give it View Channel, Send Messages, Embed Links, Connect, and Speak permissions in the intended server/voice channels.
4. A server Administrator runs `/license activate` and enters the private key modal.
5. A server Administrator runs `/connect` and selects the voice channel.
6. Any member can run `/play song name`, select the correct YouTube result, and add it to the shared server queue.

The application client ID and client secret are not required by this bot. Keep the bot token private.

## Commands

| Command | Who can use it | Purpose |
| --- | --- | --- |
| `/help` | All members | Display all commands and permissions. |
| `/play song_or_url` | All members | Search YouTube or add a public video URL to the shared queue. |
| `/queue` | All members | Show the current song and upcoming queue. |
| `/nowplaying` | All members | Show the current song. |
| `/pause`, `/resume` | All members | Pause or resume music. |
| `/skip`, `/previous` | All members | Skip or replay a previous track. |
| `/stop` | All members | Stop playback and clear the shared queue. |
| `/connect` | Server Administrators | Choose the voice channel. |
| `/license activate` | Server Administrators | Activate the private bot license once. |

Commands are globally synced and visible in the server's slash-command picker. Administrator-only commands use runtime permission checks, so members can see them but cannot execute them.

## Playback notes

The bot installs yt-dlp's EJS support and uses Deno to solve YouTube JavaScript challenges. It prefers YouTube's HLS-capable web_safari player client because some current Google Video Server formats require per-video PO Tokens and may return HTTP 403 without them. Fresh media URLs and the matching HTTP headers are passed to FFmpeg immediately before playback.

When a track ends, the bot waits for discord.py's audio thread to become idle before starting the next queued track. If one queued track cannot be opened, it records the failure and tries the next item instead of abandoning the queue.

YouTube can still change its delivery systems or restrict individual videos. A successful Discord voice connection does not guarantee every public track is playable. If YouTube does not provide a supported HLS audio format for a particular video, try another search result. The bot does not bypass provider access controls.

## Development and tests

Install dependencies and run the unit tests:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m compileall -q bot.py core.py tests
python -m unittest discover -s tests -v
```

GitHub Actions runs compilation, unit tests, and an FFmpeg availability check on pushes and pull requests to `main`.

---

**Made by PritamGaming**
