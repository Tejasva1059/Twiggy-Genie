"""Authentication, session management, rate limiting, and evaluation token creation."""
import secrets
import sqlite3
import threading
import time
from collections import defaultdict, deque
from fastapi import HTTPException
from app.core.config import settings
from app.core.logging import logger
from app.core.security import (
    digest,
    hash_password,
    hash_password_async,
    new_token,
    verify_password_async,
)
from app.database.db import db_manager
from app.models.domain import Login, Profile, Signup


class LoginRateLimiter:
    """Sliding-window in-memory rate limiter for login attempts."""

    def __init__(self):
        self._lock = threading.Lock()
        self._attempts: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        now = time.time()
        window = settings.login_rate_limit_window_seconds
        limit = settings.login_rate_limit_max
        with self._lock:
            q = self._attempts[key]
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                raise HTTPException(
                    429, "Too many login attempts. Please try again later."
                )
            q.append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._attempts.pop(key, None)


login_rate_limiter = LoginRateLimiter()


def _insert_user_and_session(
    profile: Profile,
    email: str | None = None,
    salt: str | None = None,
    pw_hash: str | None = None,
) -> dict[str, str]:
    token = new_token(32)
    now = time.time()
    expiry = now + settings.session_ttl_seconds
    profile_json = Profile.model_validate(profile.model_dump()).model_dump_json()

    try:
        with db_manager.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO users(email, salt, pw, profile, updated_at) VALUES(?,?,?,?,?)",
                (email, salt, pw_hash, profile_json, now),
            )
            uid = cur.lastrowid
            conn.execute(
                "INSERT INTO sessions(hash, uid, expiry) VALUES(?,?,?)",
                (digest(token), uid, expiry),
            )
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Email already registered")
    return {"token": token}


def create_user_sync(
    p: Profile, email: str | None = None, pw: str | None = None
) -> dict[str, str]:
    """Synchronous user creation (preserved for test_official.py compatibility)."""
    salt = secrets.token_hex(16)
    pw_hash = hash_password(pw, salt) if pw else None
    return _insert_user_and_session(p, email.lower() if email else None, salt, pw_hash)


async def create_eval_user(p: Profile) -> dict[str, str]:
    """Create a fresh passwordless evaluation user and session token."""
    return _insert_user_and_session(p, None, None, None)


async def signup_user(p: Signup) -> dict[str, str]:
    """Register a new user with scrypt password hashing off the event loop."""
    salt = secrets.token_hex(16)
    pw_hash = await hash_password_async(p.password, salt)
    res = _insert_user_and_session(p, p.email, salt, pw_hash)
    logger.info("New user registered")
    return res


async def login_user(p: Login, client_ip: str = "unknown") -> dict[str, str]:
    """Authenticate an existing user with rate limiting and off-loop scrypt verification."""
    rate_key = f"{client_ip}:{p.email}"
    login_rate_limiter.check(rate_key)

    row = db_manager.fetchone(
        "SELECT id, salt, pw FROM users WHERE email=?", p.email
    )
    valid = False
    if row and row["pw"] and row["salt"]:
        valid = await verify_password_async(p.password, row["salt"], row["pw"])

    if not valid:
        logger.warning("Failed login attempt")
        raise HTTPException(401, "Invalid email or password")

    login_rate_limiter.reset(rate_key)
    token = new_token(32)
    now = time.time()
    expiry = now + settings.session_ttl_seconds
    with db_manager.transaction() as conn:
        conn.execute("DELETE FROM sessions WHERE expiry <= ?", (now,))
        conn.execute(
            "INSERT INTO sessions(hash, uid, expiry) VALUES(?,?,?)",
            (digest(token), row["id"], expiry),
        )
    return {"token": token}


def authenticate_bearer(token: str) -> int | None:
    """Validate bearer token hash and return uid if active."""
    if not token:
        return None
    row = db_manager.fetchone(
        "SELECT uid FROM sessions WHERE hash=? AND expiry > ?",
        digest(token),
        time.time(),
    )
    return row["uid"] if row else None


def logout_current_session(token: str) -> dict[str, str]:
    """Revoke the current bearer token."""
    with db_manager.transaction() as conn:
        conn.execute("DELETE FROM sessions WHERE hash=?", (digest(token),))
    return {"status": "logged_out"}


def logout_all_sessions(uid: int) -> dict[str, str]:
    """Revoke all sessions belonging to the authenticated user."""
    with db_manager.transaction() as conn:
        conn.execute("DELETE FROM sessions WHERE uid=?", (uid,))
    return {"status": "all_sessions_logged_out"}


def cleanup_expired_sessions() -> int:
    """Delete expired sessions from SQLite."""
    with db_manager.transaction() as conn:
        cur = conn.execute("DELETE FROM sessions WHERE expiry <= ?", (time.time(),))
        return cur.rowcount
