# BloodMoon Music VIP Bot

A Discord music bot with private license activation, voice-channel selection, song search, a per-server queue, and four playback controls.

**Made by PritamGaming**

## Features

- /license activate - bind a private license key to one Discord account.
- /connect - open a voice-channel selector and connect to the chosen channel.
- /play - search by song name or play a supported YouTube / YouTube Music / SoundCloud HTTPS link.
- Search results appear in a selector so the requester can choose the right track.
- Each server has its own playback queue and listening history.
- Exactly four playback buttons: Stop, Next, Previous, and Start (resume).
- The bot disconnects from voice channels during a normal process shutdown.
- SQLite stores license hashes, not the original license keys.

## Requirements

- Python 3.12 or newer.
- FFmpeg installed on the machine that runs the bot.
- A Discord application and bot token.
- A private license key configured in the environment.

## Configuration

Copy .env.example to .env for local development, then set:

- DISCORD_TOKEN: the bot token from the Discord Developer Portal.
- LICENSE_KEYS: one or more private keys separated by commas.
- DATABASE_PATH: optional SQLite database path. Defaults to data/licenses.sqlite3.
- FFMPEG_PATH: optional FFmpeg executable path. Defaults to ffmpeg.

Do not commit .env, a real bot token, or real license keys. Keep them in your hosting provider's secret/environment-variable settings.

Generate a strong license key locally with:

    python -c "import secrets; print('BM-' + secrets.token_urlsafe(18))"

Put the generated value in LICENSE_KEYS on the machine that hosts the bot. The first Discord account to activate a key owns it; that key cannot be activated by another account. A Discord account can activate only one key in this database.

## Install and run

On Ubuntu / Debian, install FFmpeg and the Python dependencies:

    sudo apt update
    sudo apt install -y ffmpeg python3 python3-venv
    python3 -m venv .venv
    source .venv/bin/activate
    python -m pip install --upgrade pip
    python -m pip install -r requirements.txt
    python bot.py

Set DISCORD_TOKEN and LICENSE_KEYS in the process environment before starting the bot. A local .env file is not loaded automatically; export the variables or use your hosting provider's environment settings.

## Discord setup

Invite the bot with the bot and applications.commands scopes. Grant the permissions it needs to view channels, send messages, embed links, connect to voice, and speak. Make sure it can connect and speak in the voice channels you want it to use.

Global slash commands can take a short while to appear after the first sync.

## Commands

| Command | Purpose |
| --- | --- |
| /license activate key | Activate a license on the current Discord account. |
| /connect | Choose a voice channel for the bot. |
| /play query | Search for a song or play a supported link. |

## GitHub Actions

The workflow in .github/workflows/ci.yml installs dependencies, compiles the Python files, runs the unit tests, and verifies FFmpeg. It is a test workflow only. GitHub Actions is not used as a 24/7 music-bot host.

## Notes

- The SQLite database file must persist between restarts; otherwise license activations will be lost.
- Back up the database file securely.
- YouTube and SoundCloud availability can change. Some tracks may be unavailable or blocked by the source provider.
- Use content you have permission to play and follow the relevant platform terms.
