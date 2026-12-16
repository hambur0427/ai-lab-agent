"""Local authentication and Role-Based Access Control (RBAC) backed by SQLite.

Uses Python standard library `hashlib.scrypt` for password hashing and
HMAC-SHA256 signed tokens (zero native C compiler dependencies on ARM64 GB10).
"""

from __future__ import annotations

import base64
import os
import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

Role = Literal["admin", "user"]


@dataclass(slots=True)
class AuthenticatedUser:
    username: str
    role: Role
    auth_method: str  # "token" | "service_key"
    agent_email: str = ""


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def hash_password(password: str) -> str:
    """Hash a password with a random 16-byte salt using scrypt."""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    return f"scrypt${_b64url_encode(salt)}${_b64url_encode(dk)}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash in constant time."""
    try:
        scheme, salt_b64, dk_b64 = stored_hash.split("$")
        if scheme != "scrypt":
            return False
        salt = _b64url_decode(salt_b64)
        expected = _b64url_decode(dk_b64)
    except Exception:
        return False

    actual = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**14,
        r=8,
        p=1,
        dklen=len(expected),
    )
    return hmac.compare_digest(actual, expected)


class AuthManager:
    """Manages users in SQLite and signs/verifies Bearer access tokens."""

    def __init__(
        self,
        db_path: Path,
        secret_key: str = "",
        secret_file: Path | None = None,
        token_ttl_seconds: int = 86400,
        mail_domain: str = "agent.prlab.io",
    ) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.token_ttl_seconds = token_ttl_seconds
        self.mail_domain = mail_domain.strip() or "agent.prlab.io"
        self._secret = self._resolve_secret(secret_key, secret_file or (db_path.parent / ".auth_secret"))
        self._init_schema()

    @staticmethod
    def _resolve_secret(secret_key: str, secret_file: Path) -> bytes:
        if secret_key.strip():
            return secret_key.strip().encode("utf-8")
        if secret_file.exists():
            saved = secret_file.read_text(encoding="utf-8").strip()
            if saved:
                return saved.encode("utf-8")
        generated = secrets.token_urlsafe(48)
        secret_file.parent.mkdir(parents=True, exist_ok=True)
        secret_file.write_text(generated, encoding="utf-8")
        return generated.encode("utf-8")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('admin', 'user')),
                    is_active INTEGER NOT NULL DEFAULT 1,
                    agent_email TEXT,
                    created_at TEXT NOT NULL,
                    last_login_at TEXT
                );
                """
            )
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(users)").fetchall()
            }
            if "agent_email" not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN agent_email TEXT")
            # Backfill existing accounts with <username>@<mail_domain>
            rows = conn.execute(
                "SELECT username FROM users WHERE agent_email IS NULL OR agent_email = ''"
            ).fetchall()
            for r in rows:
                uname = str(r["username"])
                conn.execute(
                    "UPDATE users SET agent_email = ? WHERE username = ?",
                    (f"{uname}@{self.mail_domain}", uname),
                )

    def create_user(self, username: str, password: str, role: Role = "user") -> str:
        username = username.strip()
        if not username or len(username) > 64:
            raise ValueError("使用者名稱長度須介於 1–64 字元。")
        if len(password) < 6:
            raise ValueError("密碼長度至少需 6 個字元。")
        if role not in ("admin", "user"):
            raise ValueError("角色僅支援 admin 或 user。")

        now_iso = datetime.now(timezone.utc).isoformat()
        pw_hash = hash_password(password)
        agent_email = f"{username}@{self.mail_domain}"
        with self._connect() as conn:
            try:
                conn.execute(
                    """
                    INSERT INTO users (username, password_hash, role, is_active, agent_email, created_at)
                    VALUES (?, ?, ?, 1, ?, ?)
                    """,
                    (username, pw_hash, role, agent_email, now_iso),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"使用者 `{username}` 已存在。") from exc
        return agent_email

    def ensure_initial_admin(self, username: str, password: str) -> bool:
        """Create an initial admin account if no admin exists yet."""
        if not username.strip() or not password:
            return False
        with self._connect() as conn:
            cnt = conn.execute(
                "SELECT COUNT(*) FROM users WHERE role = 'admin'"
            ).fetchone()[0]
            if cnt > 0:
                return False
        self.create_user(username=username, password=password, role="admin")
        return True

    def has_any_user(self) -> bool:
        with self._connect() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            return cnt > 0

    def authenticate(self, username: str, password: str) -> AuthenticatedUser | None:
        username = username.strip()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT username, password_hash, role, is_active, agent_email FROM users WHERE username = ?",
                (username,),
            ).fetchone()
            if row is None or not row["is_active"]:
                return None
            if not verify_password(password, row["password_hash"]):
                return None

            now_iso = datetime.now(timezone.utc).isoformat()
            conn.execute(
                "UPDATE users SET last_login_at = ? WHERE username = ?",
                (now_iso, username),
            )
            return AuthenticatedUser(
                username=row["username"],
                role=row["role"],
                auth_method="token",
                agent_email=row["agent_email"] or f"{row['username']}@{self.mail_domain}",
            )

    def create_access_token(self, user: AuthenticatedUser) -> tuple[str, int]:
        """Issue an HMAC-SHA256 signed JWT-format Bearer token."""
        now = int(time.time())
        exp = now + self.token_ttl_seconds
        header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
        payload = _b64url_encode(
            json.dumps(
                {
                    "sub": user.username,
                      "jti": os.urandom(16).hex(),
                    "role": user.role,
                    "iat": now,
                    "exp": exp,
                }
            ).encode("utf-8")
        )
        signing_input = f"{header}.{payload}".encode("ascii")
        sig = _b64url_encode(hmac.new(self._secret, signing_input, hashlib.sha256).digest())
        return f"{header}.{payload}.{sig}", self.token_ttl_seconds

    def verify_access_token(self, token: str) -> AuthenticatedUser | None:
        """Validate signature, expiration, and current active status in SQLite."""
        parts = token.split(".")
        if len(parts) != 3:
            return None
        header_b64, payload_b64, sig_b64 = parts
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = _b64url_encode(
            hmac.new(self._secret, signing_input, hashlib.sha256).digest()
        )
        if not hmac.compare_digest(sig_b64, expected_sig):
            return None

        try:
            payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        except Exception:
            return None

        if int(payload.get("exp", 0)) < int(time.time()):
            return None

        username = str(payload.get("sub", ""))
        with self._connect() as conn:
            row = conn.execute(
                "SELECT username, role, is_active, agent_email FROM users WHERE username = ?",
                (username,),
            ).fetchone()
            if row is None or not row["is_active"]:
                return None
            return AuthenticatedUser(
                username=row["username"],
                role=row["role"],
                auth_method="token",
                agent_email=row["agent_email"] or f"{row['username']}@{self.mail_domain}",
            )

    def list_users(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT username, role, is_active, agent_email, created_at, last_login_at "
                "FROM users ORDER BY created_at ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def update_user(
        self,
        username: str,
        role: Role | None = None,
        is_active: bool | None = None,
        new_password: str | None = None,
    ) -> bool:
        updates: list[str] = []
        params: list = []
        if role is not None:
            if role not in ("admin", "user"):
                raise ValueError("角色僅支援 admin 或 user。")
            updates.append("role = ?")
            params.append(role)
        if is_active is not None:
            updates.append("is_active = ?")
            params.append(1 if is_active else 0)
        if new_password is not None:
            if len(new_password) < 6:
                raise ValueError("密碼長度至少需 6 個字元。")
            updates.append("password_hash = ?")
            params.append(hash_password(new_password))

        if not updates:
            return False

        params.append(username.strip())
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE users SET {', '.join(updates)} WHERE username = ?",
                params,
            )
            return cur.rowcount > 0
