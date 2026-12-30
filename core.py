from __future__ import annotations

import hashlib
import hmac
import sqlite3
import time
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
    """Allow only HTTPS links from supported public YouTube hosts."""
    raw = value.strip()
    if len(raw) > 2048:
        raise ValueError("The link is too long.")
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme != "https" or host not in ALLOWED_MEDIA_HOSTS:
        raise ValueError("Use a public YouTube or YouTube Music HTTPS link.")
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
    """
    Stores only SHA-256 key hashes.
    Each key is bound to one Discord server and one activating administrator.
    Invalid activation attempts are rate-limited persistently in SQLite.
    """

    ATTEMPT_WINDOW_SECONDS = 600
    MAX_FAILED_ATTEMPTS = 5
    MAX_SERVER_FAILED_ATTEMPTS = 20
    LOCKOUT_SECONDS = 3600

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
        connection = sqlite3.connect(self.database_path, timeout=15)
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 15000")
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
            columns = {
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(activated_licenses)"
                ).fetchall()
            }
            # Backward-compatible migration. An existing activation has a
            # NULL guild until the same admin claims it inside their server.
            if "guild_id" not in columns:
                connection.execute(
                    "ALTER TABLE activated_licenses ADD COLUMN guild_id TEXT"
                )
            connection.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS
                idx_activated_licenses_guild_id
                ON activated_licenses(guild_id)
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS license_activation_attempts (
                    guild_id TEXT NOT NULL,
                    discord_user_id TEXT NOT NULL,
                    window_started INTEGER NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    blocked_until INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (guild_id, discord_user_id)
                )
                """
            )

    def _check_rate_limit(
        self,
        connection: sqlite3.Connection,
        guild_id: str,
        user_id: str,
        now: int,
    ) -> tuple[int, int]:
        row = connection.execute(
            """
            SELECT window_started, attempts, blocked_until
            FROM license_activation_attempts
            WHERE guild_id = ? AND discord_user_id = ?
            """,
            (guild_id, user_id),
        ).fetchone()

        if row and int(row[2]) > now:
            remaining = max(1, int(row[2]) - now)
            minutes = (remaining + 59) // 60
            raise LicenseError(
                f"Too many incorrect keys. Try again in about {minutes} minute(s)."
            )

        if not row or now - int(row[0]) >= self.ATTEMPT_WINDOW_SECONDS:
            return now, 0
        return int(row[0]), int(row[1])

    def _record_failed_attempt(
        self,
        connection: sqlite3.Connection,
        guild_id: str,
        user_id: str,
        window_started: int,
        attempts: int,
        now: int,
        max_attempts: int | None = None,
    ) -> None:
        attempts += 1
        threshold = max_attempts or self.MAX_FAILED_ATTEMPTS
        blocked_until = (
            now + self.LOCKOUT_SECONDS
            if attempts >= threshold
            else 0
        )
        connection.execute(
            """
            INSERT INTO license_activation_attempts
                (guild_id, discord_user_id, window_started, attempts, blocked_until)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(guild_id, discord_user_id) DO UPDATE SET
                window_started = excluded.window_started,
                attempts = excluded.attempts,
                blocked_until = excluded.blocked_until
            """,
            (guild_id, user_id, window_started, attempts, blocked_until),
        )

    def activate(
        self,
        key: str,
        discord_user_id: int | str,
        guild_id: int | str,
    ) -> str:
        user_id = str(discord_user_id)
        server_id = str(guild_id)
        if not key or not key.strip():
            raise LicenseError("Enter a valid license key.")

        candidate = self._hash(key.strip())
        allowed = any(
            hmac.compare_digest(candidate, allowed_hash)
            for allowed_hash in self._allowed_hashes
        )
        now = int(time.time())

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            window_started, attempts = self._check_rate_limit(
                connection, server_id, user_id, now
            )
            server_window_started, server_attempts = self._check_rate_limit(
                connection, server_id, "__SERVER__", now
            )

            if not allowed:
                self._record_failed_attempt(
                    connection,
                    server_id,
                    user_id,
                    window_started,
                    attempts,
                    now,
                )
                self._record_failed_attempt(
                    connection,
                    server_id,
                    "__SERVER__",
                    server_window_started,
                    server_attempts,
                    now,
                    max_attempts=self.MAX_SERVER_FAILED_ATTEMPTS,
                )
                connection.commit()
                if attempts + 1 >= self.MAX_FAILED_ATTEMPTS:
                    raise LicenseError(
                        "Too many incorrect keys. This administrator is locked out for one hour."
                    )
                if server_attempts + 1 >= self.MAX_SERVER_FAILED_ATTEMPTS:
                    raise LicenseError(
                        "Too many incorrect keys have been entered for this server. "
                        "License activation is locked for one hour."
                    )
                raise LicenseError("That license key is not valid.")

            existing_key = connection.execute(
                """
                SELECT discord_user_id, guild_id
                FROM activated_licenses
                WHERE key_hash = ?
                """,
                (candidate,),
            ).fetchone()

            if existing_key:
                existing_user_id, existing_guild_id = existing_key
                if existing_user_id != user_id:
                    raise LicenseError("That license key has already been used.")
                if existing_guild_id is None:
                    # Claim a legacy pre-server-binding activation only for
                    # the same administrator who originally activated it.
                    try:
                        connection.execute(
                            """
                            UPDATE activated_licenses
                            SET guild_id = ?
                            WHERE key_hash = ?
                              AND discord_user_id = ?
                              AND guild_id IS NULL
                            """,
                            (server_id, candidate, user_id),
                        )
                    except sqlite3.IntegrityError as exc:
                        raise LicenseError(
                            "This server already has a different active license."
                        ) from exc
                    connection.execute(
                        """
                        DELETE FROM license_activation_attempts
                        WHERE guild_id = ? AND discord_user_id IN (?, '__SERVER__')
                        """,
                        (server_id, user_id),
                    )
                    connection.commit()
                    return "activated"
                if str(existing_guild_id) == server_id:
                    connection.execute(
                        """
                        DELETE FROM license_activation_attempts
                        WHERE guild_id = ? AND discord_user_id IN (?, '__SERVER__')
                        """,
                        (server_id, user_id),
                    )
                    connection.commit()
                    return "already_active"
                raise LicenseError("That license key is already bound to another server.")

            existing_user = connection.execute(
                """
                SELECT guild_id
                FROM activated_licenses
                WHERE discord_user_id = ?
                """,
                (user_id,),
            ).fetchone()
            if existing_user:
                raise LicenseError(
                    "This administrator has already activated a different license key."
                )

            existing_server = connection.execute(
                "SELECT 1 FROM activated_licenses WHERE guild_id = ?",
                (server_id,),
            ).fetchone()
            if existing_server:
                raise LicenseError("This server already has an active music license.")

            try:
                connection.execute(
                    """
                    INSERT INTO activated_licenses
                        (key_hash, discord_user_id, guild_id)
                    VALUES (?, ?, ?)
                    """,
                    (candidate, user_id, server_id),
                )
            except sqlite3.IntegrityError as exc:
                raise LicenseError(
                    "This key, administrator, or server is already licensed."
                ) from exc

            connection.execute(
                """
                DELETE FROM license_activation_attempts
                WHERE guild_id = ? AND discord_user_id IN (?, '__SERVER__')
                """,
                (server_id, user_id),
            )
            connection.commit()

        return "activated"

    def is_licensed(self, discord_user_id: int | str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM activated_licenses WHERE discord_user_id = ?",
                (str(discord_user_id),),
            ).fetchone()
        return row is not None

    def has_active_license(self, guild_id: int | str) -> bool:
        """Return whether this specific Discord server has an activated license."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM activated_licenses WHERE guild_id = ?",
                (str(guild_id),),
            ).fetchone()
        return row is not None
