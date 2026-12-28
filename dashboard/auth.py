"""Hardened authentication, opaque sessions, RBAC, rate limiting, and audit logs for AETHER."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
import threading
import time
from collections import defaultdict, deque
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

try:
    from argon2 import PasswordHasher
    from argon2.exceptions import InvalidHashError, VerifyMismatchError

    _ARGON2 = PasswordHasher()
    HAS_ARGON2 = True
except ImportError:
    _ARGON2 = None
    HAS_ARGON2 = False

VALID_ROLES = ("admin", "engineer", "technician", "viewer")
DEFAULT_AUTH_DB = os.getenv("AETHER_AUTH_DB", "data/aether_auth.db")
COOKIE_NAME = os.getenv("AETHER_COOKIE_NAME", "aether_session")
COOKIE_SECURE = os.getenv("AETHER_COOKIE_SECURE", "false").lower() in ("1", "true", "yes")
SESSION_TTL_HOURS = int(os.getenv("AETHER_SESSION_TTL_HOURS", "12"))
RATE_LIMIT_MAX = int(os.getenv("AETHER_RATE_LIMIT_MAX", "5"))
RATE_LIMIT_WINDOW_SEC = int(os.getenv("AETHER_RATE_LIMIT_WINDOW_SEC", "60"))

_PBKDF2_ITERATIONS = 310_000

AUTH_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS auth_users (
    username TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'engineer', 'technician', 'viewer')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    role TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    FOREIGN KEY (username) REFERENCES auth_users(username) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    actor TEXT NOT NULL,
    role TEXT,
    action TEXT NOT NULL,
    target TEXT,
    details TEXT,
    client_ip TEXT
);

CREATE INDEX IF NOT EXISTS idx_audit_timestamp
    ON audit_logs (timestamp);
"""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def hash_token(token: str) -> str:
    """Hash an opaque session token with SHA-256 before persistence."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    """Hash a password using Argon2id when available, otherwise PBKDF2-HMAC-SHA256."""
    if HAS_ARGON2 and _ARGON2 is not None:
        return _ARGON2.hash(password)
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against an Argon2id or PBKDF2-HMAC-SHA256 hash."""
    if stored_hash.startswith("pbkdf2_sha256$"):
        try:
            _, iter_str, salt, expected_hex = stored_hash.split("$", 3)
            dk = hashlib.pbkdf2_hmac(
                "sha256",
                password.encode("utf-8"),
                salt.encode("utf-8"),
                int(iter_str),
            )
            return hmac.compare_digest(dk.hex(), expected_hex)
        except Exception:
            return False

    if HAS_ARGON2 and _ARGON2 is not None:
        try:
            return _ARGON2.verify(stored_hash, password)
        except (VerifyMismatchError, InvalidHashError):
            return False
    return False


def get_auth_db_path(db_path: str | None = None) -> Path:
    target = Path(db_path or os.getenv("AETHER_AUTH_DB", DEFAULT_AUTH_DB))
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def connect_auth(db_path: str | None = None) -> sqlite3.Connection:
    path = get_auth_db_path(db_path)
    conn = sqlite3.connect(str(path), timeout=5.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


@contextmanager
def auth_session(db_path: str | None = None) -> Iterator[sqlite3.Connection]:
    conn = connect_auth(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_auth_db(db_path: str | None = None) -> Path:
    path = get_auth_db_path(db_path)
    with auth_session(str(path)) as conn:
        conn.executescript(AUTH_SCHEMA_SQL)
    return path


def needs_initial_setup(db_path: str | None = None) -> bool:
    init_auth_db(db_path)
    with auth_session(db_path) as conn:
        row = conn.execute("SELECT COUNT(*) AS cnt FROM auth_users").fetchone()
        return row["cnt"] == 0


def setup_initial_admin(
    username: str,
    password: str,
    client_ip: str = "unknown",
    db_path: str | None = None,
) -> bool:
    """Atomically create the very first admin account using BEGIN IMMEDIATE.

    Returns True if created, False if an account already exists.
    """
    init_auth_db(db_path)
    clean_user = username.strip()
    if len(clean_user) < 3 or len(password) < 8:
        raise ValueError("Username must be at least 3 chars and password at least 8 chars.")

    pw_hash = hash_password(password)
    now_iso = _utc_iso()

    conn = connect_auth(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE;")
        count = conn.execute("SELECT COUNT(*) AS cnt FROM auth_users").fetchone()["cnt"]
        if count > 0:
            conn.rollback()
            return False
        conn.execute(
            "INSERT INTO auth_users (username, password_hash, role, created_at) VALUES (?, ?, ?, ?)",
            (clean_user, pw_hash, "admin", now_iso),
        )
        conn.execute(
            """
            INSERT INTO audit_logs (timestamp, actor, role, action, target, details, client_ip)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (now_iso, clean_user, "admin", "AUTH_SETUP", clean_user, "Initial admin account created", client_ip),
        )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_user(
    username: str,
    password: str,
    role: str,
    actor: str = "system",
    client_ip: str = "internal",
    db_path: str | None = None,
) -> None:
    """Create a new user with one of VALID_ROLES."""
    if role not in VALID_ROLES:
        raise ValueError(f"Invalid role: {role}. Must be one of {VALID_ROLES}.")
    init_auth_db(db_path)
    now_iso = _utc_iso()
    with auth_session(db_path) as conn:
        conn.execute(
            "INSERT INTO auth_users (username, password_hash, role, created_at) VALUES (?, ?, ?, ?)",
            (username.strip(), hash_password(password), role, now_iso),
        )
        conn.execute(
            """
            INSERT INTO audit_logs (timestamp, actor, role, action, target, details, client_ip)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (now_iso, actor, role, "USER_CREATED", username.strip(), f"role={role}", client_ip),
        )


def authenticate_user(username: str, password: str, db_path: str | None = None) -> dict[str, str] | None:
    """Verify credentials and return user info dict or None."""
    init_auth_db(db_path)
    clean_user = username.strip()
    with auth_session(db_path) as conn:
        row = conn.execute(
            "SELECT username, password_hash, role FROM auth_users WHERE username = ?",
            (clean_user,),
        ).fetchone()
    if row is None:
        return None
    if not verify_password(password, row["password_hash"]):
        return None
    return {"username": row["username"], "role": row["role"]}


def create_session(
    username: str,
    role: str,
    ttl_hours: int | None = None,
    db_path: str | None = None,
) -> tuple[str, str]:
    """Create an opaque session token, persist only its SHA-256 hash, and return (token, expires_at)."""
    init_auth_db(db_path)
    token = secrets.token_urlsafe(32)
    now = _utc_now()
    expires = now + timedelta(hours=ttl_hours or SESSION_TTL_HOURS)
    expires_iso = _utc_iso(expires)

    with auth_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO auth_sessions (token_hash, username, role, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (hash_token(token), username, role, _utc_iso(now), expires_iso),
        )
    return token, expires_iso


def get_session(token: str | None, db_path: str | None = None) -> dict[str, str] | None:
    """Look up a session by raw opaque token and ensure it has not expired."""
    if not token:
        return None
    init_auth_db(db_path)
    t_hash = hash_token(token)
    now_iso = _utc_iso()
    with auth_session(db_path) as conn:
        row = conn.execute(
            "SELECT username, role, expires_at FROM auth_sessions WHERE token_hash = ?",
            (t_hash,),
        ).fetchone()
        if row is None:
            return None
        if row["expires_at"] <= now_iso:
            conn.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (t_hash,))
            return None
    return {"username": row["username"], "role": row["role"], "expires_at": row["expires_at"]}


def revoke_session(token: str | None, db_path: str | None = None) -> bool:
    """Delete a session row by its raw opaque token."""
    if not token:
        return False
    init_auth_db(db_path)
    with auth_session(db_path) as conn:
        cur = conn.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (hash_token(token),))
        return cur.rowcount > 0


def write_audit_log(
    actor: str,
    action: str,
    role: str | None = None,
    target: str | None = None,
    details: str | None = None,
    client_ip: str | None = None,
    db_path: str | None = None,
) -> None:
    """Append an immutable entry to audit_logs."""
    init_auth_db(db_path)
    with auth_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO audit_logs (timestamp, actor, role, action, target, details, client_ip)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (_utc_iso(), actor, role, action, target, details, client_ip),
        )


def has_role(user_role: str, allowed_roles: tuple[str, ...] | set[str]) -> bool:
    """Check whether a role belongs to the allowed set."""
    return user_role in allowed_roles


class LoginRateLimiter:
    """In-memory sliding-window rate limiter keyed by (client_ip, username)."""

    def __init__(self, max_attempts: int = RATE_LIMIT_MAX, window_seconds: int = RATE_LIMIT_WINDOW_SEC) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._attempts: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def is_allowed(self, client_ip: str, username: str) -> bool:
        key = (client_ip or "unknown", username.strip().lower())
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._attempts[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_attempts:
                return False
            bucket.append(now)
            return True

    def reset(self, client_ip: str, username: str) -> None:
        key = (client_ip or "unknown", username.strip().lower())
        with self._lock:
            self._attempts.pop(key, None)


def get_client_ip(headers: dict[str, str] | object, fallback_host: str | None = None) -> str:
    """Resolve client IP respecting proxy header CF-Connecting-IP when present."""
    getter = getattr(headers, "get", None)
    if callable(getter):
        cf_ip = getter("cf-connecting-ip") or getter("CF-Connecting-IP")
        if cf_ip:
            return str(cf_ip).strip()
    return fallback_host or "unknown"
