"""Local user authentication (Argon2id password hashes + hashed opaque SQLite sessions).

API endpoints (/find, /inspect, /open, /claims, /research, /index) remain accessible without
signing in so benchmark runners and AI agents keep working seamlessly.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from pydantic import BaseModel, Field, field_validator

SESSION_COOKIE = "verity_session"
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PH = PasswordHasher()
# Used when an account does not exist so response timing stays closer to a real password check.
_DUMMY_HASH = _PH.hash("verity-dummy-password-for-timing-padding")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at REAL NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_exp ON sessions(expires_at);
"""


def _norm_email(email: str) -> str:
    e = (email or "").strip().lower()
    if len(e) > 254 or not _EMAIL_RE.match(e):
        raise ValueError("Enter a valid email address")
    return e


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class SignupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, v: str) -> str:
        s = " ".join(v.split())
        if not s:
            raise ValueError("Name cannot be blank")
        return s

    @field_validator("email")
    @classmethod
    def _clean_email(cls, v: str) -> str:
        return _norm_email(v)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)
    remember_me: bool = False

    @field_validator("email")
    @classmethod
    def _clean_email(cls, v: str) -> str:
        return _norm_email(v)


class AuthError(Exception):
    def __init__(self, code: str, message: str, status: int):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class AuthStore:
    def __init__(self, db: sqlite3.Connection, lock: threading.RLock, session_ttl_days: int = 7):
        self._db = db
        self._lock = lock
        self.session_ttl_seconds = max(3600, int(session_ttl_days) * 86400)
        self.short_session_ttl_seconds = 86400
        with self._lock:
            self._db.execute("PRAGMA foreign_keys = ON")
            self._db.executescript(_SCHEMA)

    @staticmethod
    def _public_user(row: tuple) -> dict:
        uid, name, email, created_at = row
        return {"id": uid, "name": name, "email": email, "created_at": created_at}

    def signup(self, name: str, email: str, password: str) -> tuple[dict, str]:
        email = _norm_email(email)
        uid = uuid.uuid4().hex[:16]
        created = datetime.now(timezone.utc).isoformat(timespec="seconds")
        pw_hash = _PH.hash(password)
        with self._lock:
            try:
                self._db.execute(
                    "INSERT INTO users(id,name,email,password_hash,created_at) VALUES (?,?,?,?,?)",
                    (uid, name.strip(), email, pw_hash, created),
                )
                self._db.commit()
            except sqlite3.IntegrityError:
                raise AuthError("email_exists", "An account with this email already exists.", 409) from None
        token = self._create_session(uid)
        return {"id": uid, "name": name.strip(), "email": email, "created_at": created}, token

    def login(self, email: str, password: str, remember_me: bool = False) -> tuple[dict, str]:
        email = _norm_email(email)
        with self._lock:
            row = self._db.execute(
                "SELECT id,name,email,password_hash,created_at FROM users WHERE email=?",
                (email,),
            ).fetchone()
        if not row:
            try:
                _PH.verify(_DUMMY_HASH, password)
            except (VerifyMismatchError, VerificationError, InvalidHashError):
                pass
            raise AuthError("invalid_credentials", "Incorrect email or password.", 401)
        uid, name, em, pw_hash, created = row
        try:
            _PH.verify(pw_hash, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            raise AuthError("invalid_credentials", "Incorrect email or password.", 401) from None
        if _PH.check_needs_rehash(pw_hash):
            with self._lock:
                self._db.execute("UPDATE users SET password_hash=? WHERE id=?", (_PH.hash(password), uid))
                self._db.commit()
        ttl = self.session_ttl_seconds if remember_me else self.short_session_ttl_seconds
        token = self._create_session(uid, ttl_seconds=ttl)
        return {"id": uid, "name": name, "email": em, "created_at": created}, token

    def _create_session(self, user_id: str, ttl_seconds: int | None = None) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        created = datetime.now(timezone.utc).isoformat(timespec="seconds")
        expires = now + (self.session_ttl_seconds if ttl_seconds is None else ttl_seconds)
        with self._lock:
            self._db.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
            self._db.execute(
                "INSERT INTO sessions(token_hash,user_id,created_at,expires_at) VALUES (?,?,?,?)",
                (_hash_token(token), user_id, created, expires),
            )
            self._db.commit()
        return token

    def get_session_user(self, token: str | None) -> dict | None:
        if not token:
            return None
        th = _hash_token(token)
        now = time.time()
        with self._lock:
            row = self._db.execute(
                "SELECT u.id,u.name,u.email,u.created_at,s.expires_at "
                "FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=?",
                (th,),
            ).fetchone()
            if not row:
                return None
            if row[4] < now:
                self._db.execute("DELETE FROM sessions WHERE token_hash=?", (th,))
                self._db.commit()
                return None
        return self._public_user(row[:4])

    def logout(self, token: str | None) -> None:
        if not token:
            return
        with self._lock:
            self._db.execute("DELETE FROM sessions WHERE token_hash=?", (_hash_token(token),))
            self._db.commit()
