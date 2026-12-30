#!/usr/bin/env bash
set -Eeuo pipefail

APP_DIR="/opt/bloodmoon-music-bot"
DATA_DIR="/var/lib/bloodmoon-music"
CONFIG_DIR="/etc/bloodmoon-music"
ENV_FILE="$CONFIG_DIR/bot.env"
SERVICE_NAME="bloodmoon-music"
SERVICE_USER="bloodmoon"
SOURCE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run this installer as root: sudo bash install.sh"
  exit 1
fi

if ! command -v apt-get >/dev/null 2>&1; then
  echo "This installer supports Ubuntu and Debian only."
  exit 1
fi

echo "[1/7] Installing system packages..."
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y \
  ca-certificates curl ffmpeg git python3 python3-venv python3-pip rsync

FFMPEG_ENCODERS="$(ffmpeg -hide_banner -encoders 2>/dev/null || true)"
if ! printf '%s\n' "$FFMPEG_ENCODERS" | grep -E '^[[:space:]]*[A-Z.]{6}[[:space:]]+libopus([[:space:]]|$)' >/dev/null; then
  echo "The installed FFmpeg build does not provide the required libopus encoder."
  exit 1
fi

if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)'; then
  echo "Python 3.12 or newer is required. Use Ubuntu 24.04+ or Debian 13+."
  exit 1
fi

echo "Installing Deno for YouTube JavaScript challenge support..."
if ! command -v deno >/dev/null 2>&1; then
  curl -fsSL https://deno.land/install.sh | DENO_INSTALL=/usr/local sh
fi
if ! command -v deno >/dev/null 2>&1; then
  echo "Deno installation failed; YouTube extraction requires a supported JavaScript runtime."
  exit 1
fi
deno --version | head -n 1

echo "[2/7] Creating service account and directories..."
if ! id "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --home-dir "$DATA_DIR" --shell /usr/sbin/nologin "$SERVICE_USER"
fi
install -d -o root -g root -m 0755 "$APP_DIR"
install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0750 "$DATA_DIR"
install -d -o root -g "$SERVICE_USER" -m 0750 "$CONFIG_DIR"
chown "$SERVICE_USER:$SERVICE_USER" "$DATA_DIR"
chown "root:$SERVICE_USER" "$CONFIG_DIR"
chmod 0750 "$CONFIG_DIR"

echo "[3/7] Installing bot files..."
if [[ "$SOURCE_DIR" != "$APP_DIR" ]]; then
  rsync -a --delete \
    --exclude='.git/' \
    --exclude='.venv/' \
    --include='.env.example' \
    --exclude='.env' \
    --exclude='.env.*' \
    "$SOURCE_DIR/" "$APP_DIR/"
fi
chown -R root:root "$APP_DIR"

echo "[4/7] Creating Python environment..."
install -d -o "$SERVICE_USER" -g "$SERVICE_USER" "$APP_DIR/.venv"
chown -R "$SERVICE_USER:$SERVICE_USER" "$APP_DIR/.venv"
runuser -u "$SERVICE_USER" -- python3 -m venv "$APP_DIR/.venv"
runuser -u "$SERVICE_USER" -- "$APP_DIR/.venv/bin/python" -m pip install --upgrade pip
runuser -u "$SERVICE_USER" -- "$APP_DIR/.venv/bin/python" -m pip install --upgrade -r "$APP_DIR/requirements.txt"
runuser -u "$SERVICE_USER" -- "$APP_DIR/.venv/bin/python" -c 'import discord, yt_dlp; print("Python dependencies imported successfully.")'

echo "[5/7] Configuring private credentials..."
if [[ ! -f "$ENV_FILE" ]]; then
  read -r -s -p "Enter Discord bot token: " DISCORD_TOKEN
  printf '\n'
  read -r -s -p "Enter license key(s), comma-separated: " LICENSE_KEYS
  printf '\n'

  if [[ -z "$DISCORD_TOKEN" || -z "$LICENSE_KEYS" ]]; then
    echo "Both the Discord token and at least one license key are required."
    exit 1
  fi

  umask 077
  {
    printf 'DISCORD_TOKEN=%s\n' "$DISCORD_TOKEN"
    printf 'LICENSE_KEYS=%s\n' "$LICENSE_KEYS"
    printf 'DATABASE_PATH=%s/licenses.sqlite3\n' "$DATA_DIR"
    printf 'FFMPEG_PATH=ffmpeg\n'
    printf 'DISCORD_GUILD_ID=\n'
    printf 'DISCORD_VOICE_CHANNEL_ID=\n'
    printf 'LOG_LEVEL=INFO\n'
  } > "$ENV_FILE"
  unset DISCORD_TOKEN LICENSE_KEYS
  chown root:"$SERVICE_USER" "$ENV_FILE"
  chmod 0640 "$ENV_FILE"
else
  echo "Existing credentials kept. Edit $ENV_FILE to change token/license keys."
fi

# Add optional auto-connect settings to older installations without overwriting values.
grep -q '^DISCORD_GUILD_ID=' "$ENV_FILE" || printf '\nDISCORD_GUILD_ID=\n' >> "$ENV_FILE"
grep -q '^DISCORD_VOICE_CHANNEL_ID=' "$ENV_FILE" || printf 'DISCORD_VOICE_CHANNEL_ID=\n' >> "$ENV_FILE"
chown root:"$SERVICE_USER" "$ENV_FILE"
chmod 0640 "$ENV_FILE"

echo "[6/7] Locking application files and installing systemd service..."
chown -R root:root "$APP_DIR"
chmod -R u=rwX,go=rX "$APP_DIR"
# Keep any legacy local environment files private; the service reads only
# /etc/bloodmoon-music/bot.env.
find "$APP_DIR" -maxdepth 1 -type f -name '.env*' ! -name '.env.example' \
  -exec chown root:root {} \; -exec chmod 0600 {} \;
install -o root -g root -m 0644 \
  "$APP_DIR/deploy/bloodmoon-music.service" \
  "/etc/systemd/system/$SERVICE_NAME.service"
systemctl daemon-reload
systemctl enable "$SERVICE_NAME"

echo "[7/7] Starting BloodMoon Music VIP Bot..."
systemctl restart "$SERVICE_NAME"
sleep 2
systemctl --no-pager --full status "$SERVICE_NAME" || true

echo
echo "Installation finished."
echo "Logs:   journalctl -u $SERVICE_NAME -f"
echo "Status: systemctl status $SERVICE_NAME"
echo "Config: nano $ENV_FILE"
echo "Auto-connect: set DISCORD_GUILD_ID and DISCORD_VOICE_CHANNEL_ID in that file."
echo "Update: cd $APP_DIR && git fetch origin && git stash push -u -m pre-bloodmoon-update && git pull --ff-only origin main && bash install.sh"
