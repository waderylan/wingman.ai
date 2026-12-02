"""The account store: one SQLite table of usernames, display names, timezones, scrypt password hashes, the
representative kind (`hosted` or `connected`), and a session generation that signing out raises, which ends
every session signed before it.

The username is the owner id. A row exists only once the account's records are provisioned, so a username
without a row cannot sign in.
"""

import base64
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

USERNAME = re.compile(r"^[a-z][a-z0-9-]{1,31}$")
SCRYPT = {"n": 2**14, "r": 8, "p": 1}
KEY_BYTES = 32
KINDS = ("hosted", "connected")


class Taken(Exception):
    """The username already belongs to an account, a state directory, or a Nextcloud user."""


def valid_timezone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return False
    return True


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=KEY_BYTES, maxmem=128 * n * r * 2)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = _derive(password, salt, **SCRYPT)
    return "$".join(["scrypt", str(SCRYPT["n"]), str(SCRYPT["r"]), str(SCRYPT["p"]),
                     base64.b64encode(salt).decode(), base64.b64encode(key).decode()])


def check_password(password: str, stored: str) -> bool:
    _, n, r, p, salt, key = stored.split("$")
    derived = _derive(password, base64.b64decode(salt), int(n), int(r), int(p))
    return hmac.compare_digest(derived, base64.b64decode(key))


NO_ACCOUNT = hash_password(secrets.token_urlsafe(16))


class Accounts:
    def __init__(self, path: Path):
        self.path = path
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS accounts (
                username TEXT PRIMARY KEY, display_name TEXT NOT NULL, timezone TEXT NOT NULL,
                password_hash TEXT NOT NULL, created_at REAL NOT NULL, session_generation INTEGER NOT NULL DEFAULT 0)""")
            columns = {row[1] for row in db.execute("PRAGMA table_info(accounts)")}
            if "session_generation" not in columns:
                db.execute("ALTER TABLE accounts ADD COLUMN session_generation INTEGER NOT NULL DEFAULT 0")
            if "representative" not in columns:
                db.execute("ALTER TABLE accounts ADD COLUMN representative TEXT NOT NULL DEFAULT 'hosted'")

    def _connect(self):
        return closing(sqlite3.connect(self.path, timeout=10))

    def add(self, username: str, display_name: str, timezone: str, password: str, representative: str = "hosted"):
        if representative not in KINDS:
            raise ValueError(f"unknown representative kind {representative!r}")
        row = (username, display_name, timezone, hash_password(password), time.time(), representative)
        with self._connect() as db:
            try:
                db.execute("INSERT INTO accounts (username, display_name, timezone, password_hash, created_at, "
                           "representative) VALUES (?, ?, ?, ?, ?, ?)", row)
                db.commit()
            except sqlite3.IntegrityError:
                raise Taken(username) from None

    def remove(self, username: str):
        with self._connect() as db:
            db.execute("DELETE FROM accounts WHERE username = ?", (username,))
            db.commit()

    def representative(self, username: str) -> str | None:
        """`hosted` or `connected`, or None when there is no such account."""
        with self._connect() as db:
            row = db.execute("SELECT representative FROM accounts WHERE username = ?", (username,)).fetchone()
        return row[0] if row else None

    def set_representative(self, username: str, representative: str):
        if representative not in KINDS:
            raise ValueError(f"unknown representative kind {representative!r}")
        with self._connect() as db:
            db.execute("UPDATE accounts SET representative = ? WHERE username = ?", (representative, username))
            db.commit()

    def session_generation(self, username: str) -> int | None:
        """None when there is no such account."""
        with self._connect() as db:
            row = db.execute("SELECT session_generation FROM accounts WHERE username = ?", (username,)).fetchone()
        return row[0] if row else None

    def end_sessions(self, username: str):
        """Every session signed so far for this account stops working."""
        with self._connect() as db:
            db.execute("UPDATE accounts SET session_generation = session_generation + 1 WHERE username = ?", (username,))
            db.commit()

    def get(self, username: str) -> dict | None:
        with self._connect() as db:
            row = db.execute("SELECT username, display_name, timezone, created_at FROM accounts WHERE username = ?",
                             (username,)).fetchone()
        return dict(zip(("username", "display_name", "timezone", "created_at"), row)) if row else None

    def usernames(self) -> list[str]:
        with self._connect() as db:
            return [row[0] for row in db.execute("SELECT username FROM accounts ORDER BY created_at, username")]

    def verify(self, username: str, password: str) -> bool:
        """Takes the same time whether or not the username exists."""
        with self._connect() as db:
            row = db.execute("SELECT password_hash FROM accounts WHERE username = ?", (username,)).fetchone()
        return check_password(password, row[0] if row else NO_ACCOUNT) and row is not None
