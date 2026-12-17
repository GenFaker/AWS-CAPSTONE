"""User accounts, password hashing, and server-side login sessions.

Passwords are stored as salted scrypt hashes. Session tokens are random and
only their SHA-256 hash is stored, so a database leak cannot be replayed as a login.
"""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
from typing import Any
from uuid import uuid4

from services.storage import PersistentWorkspace, StorageConflict, StorageNotFound, _identifier, _now

ROLES = ("customer", "admin")
SESSION_DAYS = 7
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 14, 8, 1


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt),
                                n=int(n), r=int(r), p=int(p), dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


# Checked against unknown emails so a failed login takes the same time either way.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _public(row: Any) -> dict[str, Any]:
    return {"id": row["id"], "email": row["email"], "name": row["name"], "role": row["role"],
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


class Accounts:
    """Account and session operations on the application's database."""

    def __init__(self, workspace: PersistentWorkspace) -> None:
        self.workspace = workspace

    def _tx(self, write: bool = False):
        return self.workspace._transaction(write=write)

    # Users -----------------------------------------------------------------
    def create_user(self, email: str, name: str, password: str, role: str = "customer") -> dict[str, Any]:
        if role not in ROLES:
            raise ValueError("Unknown role.")
        user_id, timestamp = str(uuid4()), _now()
        password_hash = hash_password(password)
        with self._tx(write=True) as connection:
            if connection.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
                raise StorageConflict("An account with this email already exists.")
            connection.execute("""INSERT INTO users(id,email,name,password_hash,role,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?)""", (user_id, email, name, password_hash, role, timestamp, timestamp))
        user = self.get_user(user_id)
        assert user is not None
        return user

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        try:
            identifier = _identifier(user_id)
        except StorageNotFound:
            return None
        with self._tx() as connection:
            row = connection.execute("SELECT * FROM users WHERE id=?", (identifier,)).fetchone()
        return _public(row) if row else None

    def authenticate(self, email: str, password: str) -> dict[str, Any] | None:
        with self._tx() as connection:
            row = connection.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if row is None:
            verify_password(password, _DUMMY_HASH)
            return None
        return _public(row) if verify_password(password, row["password_hash"]) else None

    def check_password(self, user_id: str, password: str) -> bool:
        with self._tx() as connection:
            row = connection.execute("SELECT password_hash FROM users WHERE id=?", (_identifier(user_id),)).fetchone()
        return bool(row) and verify_password(password, row["password_hash"])

    def list_users(self) -> list[dict[str, Any]]:
        with self._tx() as connection:
            rows = connection.execute("""SELECT u.*,
                (SELECT COUNT(*) FROM folders f WHERE f.owner_id=u.id) AS folder_count,
                (SELECT COUNT(*) FROM assessments a JOIN folders f ON f.id=a.folder_id WHERE f.owner_id=u.id) AS assessment_count
                FROM users u ORDER BY u.created_at,u.id""").fetchall()
        return [{**_public(row), "folder_count": row["folder_count"], "assessment_count": row["assessment_count"]}
                for row in rows]

    @staticmethod
    def _keep_an_admin(connection: Any, user_id: str) -> None:
        others = connection.execute("SELECT COUNT(*) FROM users WHERE role='admin' AND id<>?", (user_id,)).fetchone()[0]
        if not others:
            raise StorageConflict("Keep at least one admin account.")

    def update_user(self, user_id: str, *, name: str | None = None, email: str | None = None,
                    role: str | None = None, password: str | None = None) -> dict[str, Any]:
        identifier = _identifier(user_id)
        if role is not None and role not in ROLES:
            raise ValueError("Unknown role.")
        password_hash = hash_password(password) if password else None
        with self._tx(write=True) as connection:
            row = connection.execute("SELECT * FROM users WHERE id=?", (identifier,)).fetchone()
            if row is None:
                raise StorageNotFound("User not found.")
            if email and email != row["email"] and connection.execute(
                    "SELECT 1 FROM users WHERE email=? AND id<>?", (email, identifier)).fetchone():
                raise StorageConflict("An account with this email already exists.")
            if role and role != row["role"] and row["role"] == "admin":
                self._keep_an_admin(connection, identifier)
            connection.execute("UPDATE users SET name=?,email=?,role=?,password_hash=?,updated_at=? WHERE id=?",
                               (name or row["name"], email or row["email"], role or row["role"],
                                password_hash or row["password_hash"], _now(), identifier))
            if password_hash:
                connection.execute("DELETE FROM sessions WHERE user_id=?", (identifier,))
        user = self.get_user(identifier)
        assert user is not None
        return user

    def delete_user(self, user_id: str) -> None:
        """Delete an account with its folders, assessments, reports, and sessions."""
        identifier = _identifier(user_id)
        with self._tx(write=True) as connection:
            row = connection.execute("SELECT role FROM users WHERE id=?", (identifier,)).fetchone()
            if row is None:
                raise StorageNotFound("User not found.")
            if row["role"] == "admin":
                self._keep_an_admin(connection, identifier)
            connection.execute("DELETE FROM assessments WHERE folder_id IN (SELECT id FROM folders WHERE owner_id=?)", (identifier,))
            connection.execute("DELETE FROM folders WHERE owner_id=?", (identifier,))
            connection.execute("DELETE FROM sessions WHERE user_id=?", (identifier,))
            connection.execute("DELETE FROM users WHERE id=?", (identifier,))

    def ensure_admin(self, email: str, password: str) -> dict[str, Any] | None:
        """Create or promote the configured admin account. Returns None if refused.

        An existing customer account with this email is promoted only when the
        configured password matches it, so nobody can claim admin by registering first.
        """
        with self._tx() as connection:
            row = connection.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if row is None:
            try:
                user = self.create_user(email, "Administrator", password, role="admin")
            except StorageConflict:  # Another server instance created it first.
                return self.ensure_admin(email, password)
        elif row["role"] != "admin":
            if not verify_password(password, row["password_hash"]):
                return None
            user = self.update_user(row["id"], role="admin")
        else:
            user = _public(row)
        self.workspace.claim_unowned_folders(user["id"])
        return user

    # Sessions --------------------------------------------------------------
    def create_session(self, user_id: str) -> str:
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        with self._tx(write=True) as connection:
            connection.execute("DELETE FROM sessions WHERE expires_at<?", (now.isoformat(),))
            connection.execute("INSERT INTO sessions(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)",
                               (_token_hash(token), _identifier(user_id), now.isoformat(),
                                (now + timedelta(days=SESSION_DAYS)).isoformat()))
        return token

    def session_user(self, token: str | None) -> dict[str, Any] | None:
        if not token or len(token) > 128:
            return None
        with self._tx() as connection:
            row = connection.execute("""SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id
                WHERE s.token_hash=? AND s.expires_at>?""",
                (_token_hash(token), datetime.now(timezone.utc).isoformat())).fetchone()
        return _public(row) if row else None

    def delete_session(self, token: str | None) -> None:
        if token and len(token) <= 128:
            with self._tx(write=True) as connection:
                connection.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))
