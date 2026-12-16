"""Gmail OAuth 2.0 manager and live read-only email search (Mode A).

Zero extra dependencies beyond `httpx` and Python stdlib.
Each logged-in user stores their own isolated OAuth tokens in SQLite (`gmail_tokens`).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlencode

import httpx

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"
GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
GMAIL_SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly "
    "https://www.googleapis.com/auth/gmail.compose "
    "https://www.googleapis.com/auth/userinfo.email"
)

_EMAIL_INTENT_RE = re.compile(
    r"(?:gmail|e-?mail|inbox|信箱|信件|郵件|來信|收件匣|收件箱|未讀|寄信|寄來|寄給|誰寄|回信|信裡|信中)",
    re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_STOP_WORDS_RE = re.compile(
    r"(?:幫我|請幫我|請問|查一下|查詢|搜尋|找一下|找出|看看|查看|整理|摘要|總結|"
    r"你可以|你能|看到|讀取|存取|我的|一下|最近|有沒有|有哪些|哪些|什麼|內容|"
    r"信箱|信件|郵件|來信|收件匣|收件箱|未讀|gmail|email|mail|inbox|的|了|嗎|呢|？|\?|。|，|,)",
    re.IGNORECASE,
)


@dataclass(slots=True)
class GmailMessage:
    message_id: str
    subject: str
    sender: str
    date: str
    snippet: str
    body: str


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def _extract_google_error(res: httpx.Response) -> str:
    try:
        data = res.json()
        err = data.get("error")
        if isinstance(err, dict):
            return f"HTTP {res.status_code}: {err.get('message', res.text[:200])}"
        if isinstance(err, str):
            desc = data.get("error_description", "")
            return f"HTTP {res.status_code}: {err} {desc}".strip()
    except Exception:
        pass
    return f"HTTP {res.status_code}: {res.text[:200]}"


def should_search_gmail(query: str) -> bool:
    """Detect whether the user's message asks to search or read their Gmail."""
    return bool(_EMAIL_INTENT_RE.search(query))


def build_gmail_search_query(user_query: str) -> str:
    """Translate a natural Chinese/English request into a Gmail search query string."""
    parts: list[str] = []
    if "未讀" in user_query or "unread" in user_query.lower():
        parts.append("is:unread")

    if any(k in user_query for k in ("今天", "今日", "today")):
        parts.append("newer_than:1d")
    elif any(k in user_query for k in ("昨天", "昨日", "yesterday")):
        parts.append("newer_than:2d")
    elif any(k in user_query for k in ("這週", "本週", "這周", "本周", "上週", "上周", "最近", "recent")):
        parts.append("newer_than:14d")
    elif any(k in user_query for k in ("這個月", "本月", "上個月")):
        parts.append("newer_than:35d")

    cleaned = _STOP_WORDS_RE.sub(" ", user_query)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if cleaned and len(cleaned) <= 80:
        parts.append(cleaned)

    return " ".join(parts).strip()


def _extract_body_from_payload(payload: dict) -> str:
    """Recursively extract plain text (or stripped HTML) from a Gmail message payload."""
    mime_type = str(payload.get("mimeType", ""))
    body_data = payload.get("body", {}).get("data")

    if mime_type == "text/plain" and body_data:
        return _b64url_decode(body_data).decode("utf-8", errors="replace")

    parts = payload.get("parts") or []
    plain_texts: list[str] = []
    html_texts: list[str] = []

    for part in parts:
        part_mime = str(part.get("mimeType", ""))
        if part_mime.startswith("multipart/"):
            nested = _extract_body_from_payload(part)
            if nested:
                plain_texts.append(nested)
        elif part_mime == "text/plain":
            data = part.get("body", {}).get("data")
            if data:
                plain_texts.append(_b64url_decode(data).decode("utf-8", errors="replace"))
        elif part_mime == "text/html":
            data = part.get("body", {}).get("data")
            if data:
                raw_html = _b64url_decode(data).decode("utf-8", errors="replace")
                stripped = html.unescape(_HTML_TAG_RE.sub(" ", raw_html))
                html_texts.append(stripped)

    if plain_texts:
        raw = "\n".join(plain_texts)
    elif html_texts:
        raw = "\n".join(html_texts)
    elif body_data:
        raw = html.unescape(
            _HTML_TAG_RE.sub(" ", _b64url_decode(body_data).decode("utf-8", errors="replace"))
        )
    else:
        raw = ""

    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    raw = _MULTI_SPACE_RE.sub(" ", raw)
    raw = _MULTI_NEWLINE_RE.sub("\n\n", raw)
    return raw.strip()


def format_gmail_context(messages: list[GmailMessage]) -> str:
    """Format retrieved Gmail messages for injection into the LLM system prompt."""
    if not messages:
        return ""
    blocks: list[str] = []
    for idx, m in enumerate(messages, start=1):
        body_excerpt = m.body[:1200] if m.body else m.snippet
        blocks.append(
            f"[Gmail #{idx}]\n"
            f"主旨：{m.subject}\n"
            f"寄件者：{m.sender}\n"
            f"時間：{m.date}\n"
            f"內容摘要：\n{body_excerpt}"
        )
    return "\n\n---\n\n".join(blocks)


class GmailIntegration:
    """Manages per-user Google OAuth 2.0 tokens and live Gmail read-only search."""

    def __init__(
        self,
        db_path: Path,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        state_secret: bytes,
    ) -> None:
        self.db_path = db_path
        self.client_id = client_id.strip()
        self.client_secret = client_secret.strip()
        self.redirect_uri = redirect_uri.strip()
        self._state_secret = state_secret
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @property
    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret and self.redirect_uri)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS gmail_tokens (
                    username TEXT PRIMARY KEY,
                    email_address TEXT NOT NULL,
                    access_token TEXT NOT NULL,
                    refresh_token TEXT,
                    expires_at INTEGER NOT NULL,
                    connected_at TEXT NOT NULL,
                    last_error TEXT
                );
                """
            )
            # Migrate older table if `last_error` column is missing
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(gmail_tokens)").fetchall()
            }
            if "last_error" not in cols:
                conn.execute("ALTER TABLE gmail_tokens ADD COLUMN last_error TEXT")

    def _sign_state(self, username: str) -> str:
        payload = {
            "u": username,
            "exp": int(time.time()) + 600,
            "n": secrets.token_urlsafe(8),
        }
        payload_b64 = _b64url_encode(json.dumps(payload).encode("utf-8"))
        sig = _b64url_encode(
            hmac.new(self._state_secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        )
        return f"{payload_b64}.{sig}"

    def verify_state(self, state: str) -> str | None:
        parts = state.split(".")
        if len(parts) != 2:
            return None
        payload_b64, sig_b64 = parts
        expected = _b64url_encode(
            hmac.new(self._state_secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(sig_b64, expected):
            return None
        try:
            payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        except Exception:
            return None
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return str(payload.get("u", "")) or None

    def build_authorize_url(self, username: str) -> str:
        if not self.is_configured:
            raise ValueError(
                "尚未設定 Google OAuth 憑證（請於 .env 設定 LAB_RAG_GMAIL_CLIENT_ID 與 LAB_RAG_GMAIL_CLIENT_SECRET）。"
            )
        params = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": GMAIL_SCOPES,
            "access_type": "offline",
            "prompt": "consent",
            "state": self._sign_state(username),
        }
        return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"

    def handle_callback(self, code: str, state: str) -> tuple[str, str]:
        """Exchange authorization code for tokens and save for the user. Returns (username, email)."""
        username = self.verify_state(state)
        if not username:
            raise ValueError("OAuth state 無效或已過期，請重新點擊連接 Gmail。")

        with httpx.Client(timeout=20) as client:
            token_res = client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "code": code,
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "redirect_uri": self.redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            if token_res.status_code != 200:
                raise ValueError(f"Google Token 交換失敗：{_extract_google_error(token_res)}")
            token_data = token_res.json()

            access_token = str(token_data["access_token"])
            refresh_token = token_data.get("refresh_token")
            expires_in = int(token_data.get("expires_in", 3600))
            expires_at = int(time.time()) + expires_in
            headers = {"Authorization": f"Bearer {access_token}"}

            email_address = ""
            last_error: str | None = None

            prof_res = client.get(f"{GMAIL_API_BASE}/profile", headers=headers)
            if prof_res.status_code == 200:
                email_address = str(prof_res.json().get("emailAddress", "")).strip()
            else:
                last_error = _extract_google_error(prof_res)
                # Fallback to Google OAuth userinfo to get the email address cleanly
                info_res = client.get(GOOGLE_USERINFO_URL, headers=headers)
                if info_res.status_code == 200:
                    email_address = str(info_res.json().get("email", "")).strip()

            if not email_address:
                email_address = "已授權（無法取得信箱）"

        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT refresh_token FROM gmail_tokens WHERE username = ?", (username,)
            ).fetchone()
            final_refresh = refresh_token or (existing["refresh_token"] if existing else None)
            conn.execute(
                """
                INSERT INTO gmail_tokens (
                    username, email_address, access_token, refresh_token,
                    expires_at, connected_at, last_error
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(username) DO UPDATE SET
                    email_address = excluded.email_address,
                    access_token = excluded.access_token,
                    refresh_token = excluded.refresh_token,
                    expires_at = excluded.expires_at,
                    connected_at = excluded.connected_at,
                    last_error = excluded.last_error
                """,
                (username, email_address, access_token, final_refresh, expires_at, now_iso, last_error),
            )
        return username, email_address

    def get_status(self, username: str) -> dict:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT email_address, connected_at, last_error FROM gmail_tokens WHERE username = ?",
                (username,),
            ).fetchone()
        return {
            "configured": self.is_configured,
            "connected": row is not None,
            "email": row["email_address"] if row else None,
            "connected_at": row["connected_at"] if row else None,
            "last_error": row["last_error"] if row else None,
            "redirect_uri": self.redirect_uri,
        }

    def disconnect(self, username: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM gmail_tokens WHERE username = ?", (username,))

    def _set_last_error(self, username: str, error: str | None) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE gmail_tokens SET last_error = ? WHERE username = ?",
                (error, username),
            )

    def _get_valid_access_token(self, username: str) -> tuple[str | None, str | None]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT access_token, refresh_token, expires_at FROM gmail_tokens WHERE username = ?",
                (username,),
            ).fetchone()
        if row is None:
            return None, None

        now = int(time.time())
        if int(row["expires_at"]) - 60 > now:
            return str(row["access_token"]), None

        refresh_token = row["refresh_token"]
        if not refresh_token or not self.is_configured:
            return None, "OAuth Token 已過期，請於設定中重新連接 Gmail。"

        with httpx.Client(timeout=20) as client:
            res = client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                },
            )
            if res.status_code != 200:
                err = f"Token 更新失敗（{_extract_google_error(res)}），請重新連接 Gmail。"
                self._set_last_error(username, err)
                return None, err
            data = res.json()
            new_access = str(data["access_token"])
            new_exp = now + int(data.get("expires_in", 3600))

        with self._connect() as conn:
            conn.execute(
                "UPDATE gmail_tokens SET access_token = ?, expires_at = ?, last_error = NULL WHERE username = ?",
                (new_access, new_exp, username),
            )
        return new_access, None

    def test_connection(self, username: str) -> dict:
        """Verify live Gmail API access and refresh stored email address if successful."""
        access_token, err = self._get_valid_access_token(username)
        if not access_token:
            return {"ok": False, "error": err or "尚未連接 Gmail。"}

        headers = {"Authorization": f"Bearer {access_token}"}
        with httpx.Client(timeout=20) as client:
            prof = client.get(f"{GMAIL_API_BASE}/profile", headers=headers)
            if prof.status_code != 200:
                api_err = _extract_google_error(prof)
                self._set_last_error(username, api_err)
                return {
                    "ok": False,
                    "error": api_err,
                    "hint": "請確認 Google Cloud Console 中已啟用「Gmail API」，且您的信箱已加入 OAuth Test Users。",
                }

            email_addr = str(prof.json().get("emailAddress", ""))
            msgs = client.get(
                f"{GMAIL_API_BASE}/messages",
                headers=headers,
                params={"maxResults": 3},
            )
            sample_count = len(msgs.json().get("messages") or []) if msgs.status_code == 200 else 0

        with self._connect() as conn:
            conn.execute(
                "UPDATE gmail_tokens SET email_address = ?, last_error = NULL WHERE username = ?",
                (email_addr, username),
            )
        return {
            "ok": True,
            "email": email_addr,
            "sample_count": sample_count,
        }

    def search_messages(
        self,
        username: str,
        user_query: str,
        max_results: int = 5,
    ) -> tuple[list[GmailMessage], str | None]:
        """Live search the user's Gmail using Gmail REST API (Mode A). Returns (messages, error)."""
        access_token, tok_err = self._get_valid_access_token(username)
        if not access_token:
            return [], tok_err

        headers = {"Authorization": f"Bearer {access_token}"}
        gmail_q = build_gmail_search_query(user_query)

        with httpx.Client(timeout=20) as client:
            params: dict[str, str | int] = {"maxResults": max_results}
            if gmail_q:
                params["q"] = gmail_q
            list_res = client.get(f"{GMAIL_API_BASE}/messages", headers=headers, params=params)
            if list_res.status_code != 200:
                api_err = _extract_google_error(list_res)
                self._set_last_error(username, api_err)
                return [], api_err

            self._set_last_error(username, None)
            msg_refs = list_res.json().get("messages") or []
            if not msg_refs and gmail_q:
                fallback_res = client.get(
                    f"{GMAIL_API_BASE}/messages",
                    headers=headers,
                    params={"maxResults": max_results},
                )
                if fallback_res.status_code == 200:
                    msg_refs = fallback_res.json().get("messages") or []

            results: list[GmailMessage] = []
            for ref in msg_refs[:max_results]:
                mid = ref.get("id")
                if not mid:
                    continue
                detail_res = client.get(
                    f"{GMAIL_API_BASE}/messages/{mid}",
                    headers=headers,
                    params={"format": "full"},
                )
                if detail_res.status_code != 200:
                    continue
                detail = detail_res.json()
                payload = detail.get("payload") or {}
                hdrs = {
                    str(h.get("name", "")).lower(): str(h.get("value", ""))
                    for h in (payload.get("headers") or [])
                }
                results.append(
                    GmailMessage(
                        message_id=str(mid),
                        subject=hdrs.get("subject", "(無主旨)"),
                        sender=hdrs.get("from", "(未知寄件者)"),
                        date=hdrs.get("date", ""),
                        snippet=html.unescape(str(detail.get("snippet", ""))),
                        body=_extract_body_from_payload(payload),
                    )
                )
            return results, None

    def list_labels(self, username: str) -> tuple[list[dict[str, str]], str | None]:
        """List Gmail labels/folders for the connected user."""
        access_token, tok_err = self._get_valid_access_token(username)
        if not access_token:
            return [], tok_err or "尚未連接 Gmail。"

        headers = {"Authorization": f"Bearer {access_token}"}
        with httpx.Client(timeout=20) as client:
            res = client.get(f"{GMAIL_API_BASE}/labels", headers=headers)
            if res.status_code != 200:
                api_err = _extract_google_error(res)
                self._set_last_error(username, api_err)
                return [], api_err

            self._set_last_error(username, None)
            labels = [
                {
                    "id": str(lb.get("id", "")),
                    "name": str(lb.get("name", "")),
                    "type": str(lb.get("type", "")),
                }
                for lb in (res.json().get("labels") or [])
            ]
            return labels, None

    def get_message_detail(
        self,
        username: str,
        message_id: str,
    ) -> tuple[GmailMessage | None, str | None]:
        """Fetch full content of a single Gmail message by message_id."""
        access_token, tok_err = self._get_valid_access_token(username)
        if not access_token:
            return None, tok_err or "尚未連接 Gmail。"

        headers = {"Authorization": f"Bearer {access_token}"}
        with httpx.Client(timeout=20) as client:
            res = client.get(
                f"{GMAIL_API_BASE}/messages/{message_id}",
                headers=headers,
                params={"format": "full"},
            )
            if res.status_code != 200:
                api_err = _extract_google_error(res)
                self._set_last_error(username, api_err)
                return None, api_err

            detail = res.json()
            payload = detail.get("payload") or {}
            hdrs = {
                str(h.get("name", "")).lower(): str(h.get("value", ""))
                for h in (payload.get("headers") or [])
            }
            return (
                GmailMessage(
                    message_id=str(message_id),
                    subject=hdrs.get("subject", "(無主旨)"),
                    sender=hdrs.get("from", "(未知寄件者)"),
                    date=hdrs.get("date", ""),
                    snippet=html.unescape(str(detail.get("snippet", ""))),
                    body=_extract_body_from_payload(payload),
                ),
                None,
            )

    @staticmethod
    def _encode_raw_email(
        to: str,
        subject: str,
        body: str,
        cc: str = "",
    ) -> str:
        msg = EmailMessage()
        msg["To"] = to.strip()
        if cc.strip():
            msg["Cc"] = cc.strip()
        msg["Subject"] = subject.strip()
        msg.set_content(body, subtype="plain", charset="utf-8")
        return _b64url_encode(msg.as_bytes())

    def create_draft(
        self,
        username: str,
        to: str,
        subject: str,
        body: str,
        cc: str = "",
    ) -> tuple[dict | None, str | None]:
        """Create a draft email in the user's Gmail."""
        access_token, tok_err = self._get_valid_access_token(username)
        if not access_token:
            return None, tok_err or "尚未連接 Gmail。"

        raw = self._encode_raw_email(to=to, subject=subject, body=body, cc=cc)
        headers = {"Authorization": f"Bearer {access_token}"}
        with httpx.Client(timeout=20) as client:
            res = client.post(
                f"{GMAIL_API_BASE}/drafts",
                headers=headers,
                json={"message": {"raw": raw}},
            )
            if res.status_code not in (200, 201):
                api_err = _extract_google_error(res)
                self._set_last_error(username, api_err)
                return None, f"{api_err}（若為權限不足 403，請於左下角「設定 → 重新授權」取得寄信權限。）"
            data = res.json()
            return {"draft_id": data.get("id"), "to": to, "subject": subject}, None

    def send_message(
        self,
        username: str,
        to: str,
        subject: str,
        body: str,
        cc: str = "",
    ) -> tuple[dict | None, str | None]:
        """Send an email directly via the user's connected Gmail."""
        access_token, tok_err = self._get_valid_access_token(username)
        if not access_token:
            return None, tok_err or "尚未連接 Gmail。"

        raw = self._encode_raw_email(to=to, subject=subject, body=body, cc=cc)
        headers = {"Authorization": f"Bearer {access_token}"}
        with httpx.Client(timeout=20) as client:
            res = client.post(
                f"{GMAIL_API_BASE}/messages/send",
                headers=headers,
                json={"raw": raw},
            )
            if res.status_code not in (200, 201):
                api_err = _extract_google_error(res)
                self._set_last_error(username, api_err)
                return None, f"{api_err}（若為權限不足 403，請於左下角「設定 → 重新授權」取得寄信權限。）"
            data = res.json()
            return {"message_id": data.get("id"), "to": to, "subject": subject}, None
