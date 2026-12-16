"""Local AI-to-AI SMTP Mail Server (aiosmtpd) + SQLite Mailbox, Main Feed & Rules Store.

Every internal AI agent has an address under `@lab.ai`:
  - main@lab.ai           : User-facing Main Assistant
  - gmail-watcher@lab.ai  : Periodic Gmail task/deadline watcher
  - rag-librarian@lab.ai  : Knowledge base update notifier
  - event-router@lab.ai   : Custom keyword/event trigger agent

Emails are sent over local SMTP (127.0.0.1:2525) via `aiosmtpd` and persisted
into SQLite (`agent_mails`). When mail arrives for `main@lab.ai` with a target
username header (`X-Target-User`), it is automatically delivered to that user's
Duet-style Main chat feed (`main_messages`).
"""

from __future__ import annotations

import json
import smtplib
import sqlite3
import uuid
from datetime import datetime, timezone
from email import message_from_bytes
from email.header import decode_header
from email.message import EmailMessage
from pathlib import Path
from typing import Any


def _decode_mime_header(value: str | None) -> str:
    if not value:
        return ""
    parts = decode_header(value)
    decoded: list[str] = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            decoded.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            decoded.append(str(chunk))
    return "".join(decoded)


def _extract_email_body(msg) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                payload = part.get_payload(decode=True)
                if payload is not None:
                    return payload.decode(part.get_content_charset() or "utf-8", errors="replace").strip()
        return ""
    payload = msg.get_payload(decode=True)
    if payload is None:
        return str(msg.get_payload() or "").strip()
    return payload.decode(msg.get_content_charset() or "utf-8", errors="replace").strip()


class AgentMailSystem:
    """Manages local aiosmtpd SMTP server, agent mailbox, Main feed, and notification rules."""

    def __init__(
        self,
        db_path: Path,
        smtp_host: str = "127.0.0.1",
        smtp_port: int = 2525,
        domain: str = "agent.prlab.io",
        enable_smtp: bool = True,
    ) -> None:
        self.db_path = db_path
        self.smtp_host = smtp_host
        self.smtp_port = smtp_port
        self.domain = domain
        self.enable_smtp = enable_smtp
        self._smtp_controller = None
        self.smtp_running = False
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS agent_mails (
                    mail_id TEXT PRIMARY KEY,
                    from_agent TEXT NOT NULL,
                    to_agent TEXT NOT NULL,
                    target_user TEXT,
                    subject TEXT NOT NULL,
                    body TEXT NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'normal',
                    transport TEXT NOT NULL DEFAULT 'smtp',
                    status TEXT NOT NULL DEFAULT 'unread',
                    starred INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_agent_mails_created
                    ON agent_mails(created_at DESC);

                CREATE TABLE IF NOT EXISTS main_messages (
                    msg_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system_event')),
                    source_agent TEXT,
                    title TEXT,
                    content TEXT NOT NULL,
                    is_read INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_main_messages_user
                    ON main_messages(username, created_at ASC);

                CREATE TABLE IF NOT EXISTS notification_rules (
                    rule_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    rule_type TEXT NOT NULL,
                    name TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    interval_minutes INTEGER NOT NULL DEFAULT 30,
                    config_json TEXT NOT NULL DEFAULT '{}',
                    last_run_at TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_rules_user
                    ON notification_rules(username);
                """
            )
            mail_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(agent_mails)").fetchall()
            }
            if "starred" not in mail_cols:
                conn.execute("ALTER TABLE agent_mails ADD COLUMN starred INTEGER NOT NULL DEFAULT 0")

    # ------------------------------------------------------------------
    # Local SMTP Server (aiosmtpd)
    # ------------------------------------------------------------------

    def start_smtp_server(self) -> bool:
        """Start embedded aiosmtpd server on localhost:smtp_port if installed."""
        if not self.enable_smtp or self._smtp_controller is not None:
            return self.smtp_running
        try:
            from aiosmtpd.controller import Controller
        except ImportError:
            self.smtp_running = False
            return False

        mail_system = self

        class _LabMailHandler:
            async def handle_DATA(self, server, session, envelope):  # noqa: N802
                raw_bytes = envelope.content
                if isinstance(raw_bytes, str):
                    raw_bytes = raw_bytes.encode("utf-8", errors="replace")
                parsed = message_from_bytes(raw_bytes)
                from_agent = str(envelope.mail_from or parsed.get("From", "unknown@lab.ai"))
                to_list = envelope.rcpt_tos or [str(parsed.get("To", f"main@{mail_system.domain}"))]
                subject = _decode_mime_header(parsed.get("Subject")) or "(無主旨)"
                body = _extract_email_body(parsed)
                target_user = parsed.get("X-Target-User")
                priority = str(parsed.get("X-Priority-Level") or "normal")
                deliver_main = str(parsed.get("X-Deliver-Main") or "1") == "1"

                for rcpt in to_list:
                    mail_system._record_incoming_mail(
                        from_agent=from_agent,
                        to_agent=str(rcpt),
                        target_user=target_user,
                        subject=subject,
                        body=body,
                        priority=priority,
                        transport="smtp",
                        deliver_to_main=deliver_main,
                    )
                return "250 Message accepted for delivery"

        try:
            self._smtp_controller = Controller(
                _LabMailHandler(),
                hostname=self.smtp_host,
                port=self.smtp_port,
            )
            self._smtp_controller.start()
            self.smtp_running = True
            return True
        except Exception:
            self._smtp_controller = None
            self.smtp_running = False
            return False

    def stop_smtp_server(self) -> None:
        if self._smtp_controller is not None:
            try:
                self._smtp_controller.stop()
            except Exception:
                pass
            self._smtp_controller = None
            self.smtp_running = False

    def _infer_target_user(self, to_agent: str, explicit_target: str | None) -> str | None:
        if explicit_target:
            return explicit_target.strip()
        lower = to_agent.strip().lower()
        suffix = f"@{self.domain.lower()}"
        if lower.endswith(suffix):
            local_part = to_agent.strip()[: -len(suffix)]
            if local_part and local_part.lower() not in ("main", "gmail-watcher", "rag-librarian", "system-check"):
                return local_part
        return None

    def _record_incoming_mail(
        self,
        from_agent: str,
        to_agent: str,
        target_user: str | None,
        subject: str,
        body: str,
        priority: str = "normal",
        transport: str = "smtp",
        deliver_to_main: bool = True,
    ) -> str:
        resolved_user = self._infer_target_user(to_agent, target_user)
        mail_id = str(uuid.uuid4())
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO agent_mails (
                    mail_id, from_agent, to_agent, target_user,
                    subject, body, priority, transport, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'unread', ?)
                """,
                (mail_id, from_agent, to_agent, resolved_user, subject, body, priority, transport, now_iso),
            )

        # Deliver mail sent to main@<domain> or <username>@<domain> into the user's Main chatroom
        if deliver_to_main and resolved_user:
            self.append_main_message(
                username=resolved_user,
                role="assistant",
                content=f"### {subject}\n\n{body}",
                source_agent=from_agent,
                title=subject,
                is_read=False,
            )
        return mail_id

    def send_agent_mail(
        self,
        from_agent: str,
        to_agent: str,
        subject: str,
        body: str,
        target_user: str | None = None,
        priority: str = "normal",
        deliver_to_main: bool = True,
    ) -> dict[str, Any]:
        """Send an internal email between AI agents via local SMTP (with direct fallback)."""
        if "@" not in from_agent:
            from_agent = f"{from_agent}@{self.domain}"
        if "@" not in to_agent:
            to_agent = f"{to_agent}@{self.domain}"

        if self.smtp_running:
            msg = EmailMessage()
            msg["From"] = from_agent
            msg["To"] = to_agent
            msg["Subject"] = subject
            msg["X-Priority-Level"] = priority
            msg["X-Deliver-Main"] = "1" if deliver_to_main else "0"
            if target_user:
                msg["X-Target-User"] = target_user
            msg.set_content(body, subtype="plain", charset="utf-8")

            try:
                with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=5) as client:
                    client.send_message(msg)
                return {
                    "status": "sent",
                    "transport": "smtp",
                    "from": from_agent,
                    "to": to_agent,
                    "subject": subject,
                }
            except Exception:
                pass

        # Fallback to direct SQLite delivery if aiosmtpd isn't installed or port busy
        mail_id = self._record_incoming_mail(
            from_agent=from_agent,
            to_agent=to_agent,
            target_user=target_user,
            subject=subject,
            body=body,
            priority=priority,
            transport="direct_fallback",
            deliver_to_main=deliver_to_main,
        )
        return {
            "status": "sent",
            "mail_id": mail_id,
            "transport": "direct_fallback",
            "from": from_agent,
            "to": to_agent,
            "subject": subject,
        }

    def list_agent_mails(
        self,
        limit: int = 50,
        to_agent: str | None = None,
        target_user: str | None = None,
        user_email: str | None = None,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list[Any] = []
        if to_agent:
            clauses.append("to_agent = ?")
            params.append(to_agent)
        if target_user and user_email:
            clauses.append("(target_user = ? OR lower(from_agent) = lower(?) OR lower(to_agent) = lower(?))")
            params.extend([target_user, user_email, user_email])
        elif target_user:
            clauses.append("target_user = ?")
            params.append(target_user)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM agent_mails {where_sql} ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["starred"] = bool(item.get("starred", 0))
            out.append(item)
        return out

    def update_agent_mail(
        self,
        mail_id: str,
        status: str | None = None,
        starred: bool | None = None,
    ) -> bool:
        updates: list[str] = []
        params: list[Any] = []
        if status in ("read", "unread"):
            updates.append("status = ?")
            params.append(status)
        if starred is not None:
            updates.append("starred = ?")
            params.append(1 if starred else 0)
        if not updates:
            return False
        params.append(mail_id)
        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE agent_mails SET {', '.join(updates)} WHERE mail_id = ?",
                params,
            )
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Duet-Style Main Chatroom Persistence
    # ------------------------------------------------------------------

    def append_main_message(
        self,
        username: str,
        role: str,
        content: str,
        source_agent: str | None = None,
        title: str | None = None,
        is_read: bool = True,
    ) -> dict[str, Any]:
        msg_id = str(uuid.uuid4())
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO main_messages (
                    msg_id, username, role, source_agent, title, content, is_read, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (msg_id, username, role, source_agent, title, content, 1 if is_read else 0, now_iso),
            )
        return {
            "msg_id": msg_id,
            "username": username,
            "role": role,
            "source_agent": source_agent,
            "title": title,
            "content": content,
            "is_read": is_read,
            "created_at": now_iso,
        }

    def get_main_messages(self, username: str, limit: int = 100) -> tuple[list[dict], int]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM main_messages
                    WHERE username = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                ) ORDER BY created_at ASC
                """,
                (username, limit),
            ).fetchall()
            unread = conn.execute(
                "SELECT COUNT(*) FROM main_messages WHERE username = ? AND is_read = 0",
                (username,),
            ).fetchone()[0]
        return [dict(r) for r in rows], int(unread)

    def mark_main_read(self, username: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE main_messages SET is_read = 1 WHERE username = ? AND is_read = 0",
                (username,),
            )

    def clear_main_messages(self, username: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM main_messages WHERE username = ?", (username,))

    # ------------------------------------------------------------------
    # Configurable Event & Periodic Watcher Rules (Manual + AI editable)
    # ------------------------------------------------------------------

    def ensure_default_rules(self, username: str) -> None:
        """Create default proactive rules for a user (NO login event rule)."""
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT COUNT(*) FROM notification_rules WHERE username = ?",
                (username,),
            ).fetchone()[0]
            if existing > 0:
                return

        now_iso = datetime.now(timezone.utc).isoformat()
        defaults = [
            (
                f"{username}:gmail_digest",
                username,
                "gmail_digest",
                "定時巡檢 Gmail 近期事項與未讀信件",
                1,
                30,
                json.dumps({"query": "is:unread newer_than:7d", "max_results": 5}, ensure_ascii=False),
                now_iso,
            ),
            (
                f"{username}:new_lab_doc",
                username,
                "new_lab_doc",
                "實驗室知識庫新增文件時即時提醒",
                1,
                0,
                json.dumps({}, ensure_ascii=False),
                now_iso,
            ),
        ]
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT OR IGNORE INTO notification_rules (
                    rule_id, username, rule_type, name, enabled,
                    interval_minutes, config_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                defaults,
            )

    def list_rules(self, username: str) -> list[dict[str, Any]]:
        self.ensure_default_rules(username)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM notification_rules WHERE username = ? ORDER BY rule_id ASC",
                (username,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            try:
                item["config"] = json.loads(item.pop("config_json", "{}") or "{}")
            except Exception:
                item["config"] = {}
            item["enabled"] = bool(item["enabled"])
            out.append(item)
        return out

    def create_rule(
        self,
        username: str,
        name: str,
        rule_type: str = "gmail_keyword",
        interval_minutes: int = 30,
        enabled: bool = True,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.ensure_default_rules(username)
        rule_id = f"{username}:{rule_type}:{uuid.uuid4().hex[:8]}"
        now_iso = datetime.now(timezone.utc).isoformat()
        cfg = config or {}
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO notification_rules (
                    rule_id, username, rule_type, name, enabled,
                    interval_minutes, config_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rule_id,
                    username,
                    rule_type,
                    name.strip(),
                    1 if enabled else 0,
                    max(0, int(interval_minutes)),
                    json.dumps(cfg, ensure_ascii=False),
                    now_iso,
                ),
            )
        return {
            "rule_id": rule_id,
            "username": username,
            "rule_type": rule_type,
            "name": name.strip(),
            "enabled": enabled,
            "interval_minutes": max(0, int(interval_minutes)),
            "config": cfg,
            "updated_at": now_iso,
        }

    def update_rule(
        self,
        username: str,
        rule_id: str,
        enabled: bool | None = None,
        interval_minutes: int | None = None,
        name: str | None = None,
        config: dict[str, Any] | None = None,
    ) -> bool:
        updates: list[str] = []
        params: list[Any] = []
        if enabled is not None:
            updates.append("enabled = ?")
            params.append(1 if enabled else 0)
        if interval_minutes is not None:
            updates.append("interval_minutes = ?")
            params.append(max(0, int(interval_minutes)))
        if name is not None:
            updates.append("name = ?")
            params.append(name.strip())
        if config is not None:
            updates.append("config_json = ?")
            params.append(json.dumps(config, ensure_ascii=False))
        if not updates:
            return False

        updates.append("updated_at = ?")
        params.append(datetime.now(timezone.utc).isoformat())
        params.extend([rule_id, username])

        with self._connect() as conn:
            cur = conn.execute(
                f"UPDATE notification_rules SET {', '.join(updates)} WHERE rule_id = ? AND username = ?",
                params,
            )
            return cur.rowcount > 0

    def delete_rule(self, username: str, rule_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM notification_rules WHERE rule_id = ? AND username = ?",
                (rule_id, username),
            )
            return cur.rowcount > 0

    def mark_rule_ran(self, rule_id: str) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "UPDATE notification_rules SET last_run_at = ? WHERE rule_id = ?",
                (now_iso, rule_id),
            )

    def get_all_enabled_rules_by_type(self, rule_types: tuple[str, ...]) -> list[dict[str, Any]]:
        placeholders = ",".join("?" for _ in rule_types)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM notification_rules WHERE enabled = 1 AND rule_type IN ({placeholders})",
                rule_types,
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            try:
                item["config"] = json.loads(item.pop("config_json", "{}") or "{}")
            except Exception:
                item["config"] = {}
            item["enabled"] = bool(item["enabled"])
            out.append(item)
        return out
