from __future__ import annotations

import hashlib
import hmac
import sqlite3
from pathlib import Path
from urllib.parse import urlparse


class LicenseError(ValueError):
    """Raised when a license key cannot be activated."""


ALLOWED_MEDIA_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
}


def validate_media_url(value: str) -> str:
    """Allow only HTTPS links from supported public music providers."""
    raw = value.strip()
    if len(raw) > 2048:
        raise ValueError("The link is too long.")
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme != "https" or host not in ALLOWED_MEDIA_HOSTS:
        raise ValueError(
            "Use a public YouTube or YouTube Music HTTPS link."
        )
    if parsed.username or parsed.password:
        raise ValueError("Links containing user credentials are not supported.")
    return parsed.geturl()


def format_duration(seconds: int | float | None) -> str:
    if seconds is None:
        return "Live / unknown"
    try:
        total = max(0, int(seconds))
    except (TypeError, ValueError, OverflowError):
        return "Live / unknown"

    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


class LicenseStore:
    """Stores only SHA-256 hashes; each configured key can belong to one user."""

    def __init__(self, database_path: str, allowed_keys: list[str] | tuple[str, ...]):
        self.database_path = str(database_path)
        self._allowed_hashes = {
            self._hash(key.strip())
            for key in allowed_keys
            if key and key.strip()
        }
        if self.database_path != ":memory:":
            Path(self.database_path).expanduser().resolve().parent.mkdir(
                parents=True, exist_ok=True
            )
        self._initialize()

    @staticmethod
    def _hash(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS activated_licenses (
                    key_hash TEXT PRIMARY KEY,
                    discord_user_id TEXT NOT NULL UNIQUE,
                    activated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )

    def activate(self, key: str, discord_user_id: int | str) -> str:
        candidate = self._hash(key.strip())
        allowed = any(
            hmac.compare_digest(candidate, allowed_hash)
            for allowed_hash in self._allowed_hashes
        )
        if not allowed:
            raise LicenseError("That license key is not valid.")

        user_id = str(discord_user_id)
        with self._connect() as connection:
            existing_key = connection.execute(
                "SELECT discord_user_id FROM activated_licenses WHERE key_hash = ?",
                (candidate,),
            ).fetchone()
            if existing_key:
                if existing_key[0] == user_id:
                    return "already_active"
                raise LicenseError("That license key has already been used.")

            existing_user = connection.execute(
                "SELECT 1 FROM activated_licenses WHERE discord_user_id = ?",
                (user_id,),
            ).fetchone()
            if existing_user:
                raise LicenseError("Your Discord account already has an active license.")

            try:
                connection.execute(
                    """
                    INSERT INTO activated_licenses (key_hash, discord_user_id)
                    VALUES (?, ?)
                    """,
                    (candidate, user_id),
                )
            except sqlite3.IntegrityError as exc:
                raise LicenseError("This key or Discord account is already activated.") from exc

        return "activated"

    def is_licensed(self, discord_user_id: int | str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM activated_licenses WHERE discord_user_id = ?",
                (str(discord_user_id),),
            ).fetchone()
        return row is not None

    def has_any_active_license(self) -> bool:
        """Return whether a server owner/admin has activated the configured bot key."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM activated_licenses LIMIT 1"
            ).fetchone()
        return row is not None
