"""Periodic & event-driven proactive watcher agents sending internal SMTP mail to main@lab.ai."""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.integrations.agent_mail import AgentMailSystem
from src.integrations.gmail import GmailIntegration


class ProactiveWatcher:
    """Runs periodic Gmail / custom-rule checks and dispatches events via local SMTP."""

    def __init__(
        self,
        db_path: Path,
        mail_system: AgentMailSystem,
        gmail: GmailIntegration,
        tick_seconds: int = 60,
    ) -> None:
        self.db_path = db_path
        self.mail_system = mail_system
        self.gmail = gmail
        self.tick_seconds = max(15, tick_seconds)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS watcher_seen_items (
                    rule_id TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    seen_at TEXT NOT NULL,
                    PRIMARY KEY (rule_id, item_id)
                );
                """
            )

    def _filter_unseen(self, rule_id: str, item_ids: list[str]) -> list[str]:
        if not item_ids:
            return []
        placeholders = ",".join("?" for _ in item_ids)
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT item_id FROM watcher_seen_items WHERE rule_id = ? AND item_id IN ({placeholders})",
                [rule_id, *item_ids],
            ).fetchall()
        seen = {r["item_id"] for r in rows}
        return [iid for iid in item_ids if iid not in seen]

    def _mark_seen(self, rule_id: str, item_ids: list[str]) -> None:
        if not item_ids:
            return
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.executemany(
                "INSERT OR IGNORE INTO watcher_seen_items (rule_id, item_id, seen_at) VALUES (?, ?, ?)",
                [(rule_id, iid, now_iso) for iid in item_ids],
            )

    def _is_rule_due(self, rule: dict[str, Any]) -> bool:
        interval = int(rule.get("interval_minutes") or 0)
        if interval <= 0:
            return False
        last_run = rule.get("last_run_at")
        if not last_run:
            return True
        try:
            last_dt = datetime.fromisoformat(str(last_run))
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=timezone.utc)
            return datetime.now(timezone.utc) >= last_dt + timedelta(minutes=interval)
        except Exception:
            return True

    def _run_gmail_rule(self, rule: dict[str, Any], force: bool = False) -> int:
        username = str(rule["username"])
        rule_id = str(rule["rule_id"])
        rule_name = str(rule["name"])
        cfg = rule.get("config") or {}
        query = str(cfg.get("query") or "is:unread newer_than:7d").strip()
        max_results = max(1, min(int(cfg.get("max_results") or 5), 10))

        status = self.gmail.get_status(username)
        if not status["connected"]:
            return 0

        msgs, err = self.gmail.search_messages(
            username=username,
            user_query=query,
            max_results=max_results,
        )
        self.mail_system.mark_rule_ran(rule_id)
        if err or not msgs:
            return 0

        if force:
            new_msgs = msgs
        else:
            unseen_ids = set(self._filter_unseen(rule_id, [m.message_id for m in msgs]))
            new_msgs = [m for m in msgs if m.message_id in unseen_ids]

        if not new_msgs:
            return 0

        self._mark_seen(rule_id, [m.message_id for m in new_msgs])

        lines = [f"依據規則「**{rule_name}**」檢查到 **{len(new_msgs)}** 封需要留意的信件：\n"]
        for idx, m in enumerate(new_msgs, start=1):
            snippet = (m.snippet or m.body[:120]).replace("\n", " ").strip()
            lines.append(
                f"{idx}. **{m.subject}**\n"
                f"   - 寄件者：`{m.sender}`｜時間：{m.date}\n"
                f"   - 摘要：{snippet[:140]}"
            )
        lines.append("\n如需我幫您細讀其中哪一封信、整理待辦或擬定回信草稿，直接回覆我即可！")

        self.mail_system.send_agent_mail(
            from_agent="gmail-watcher",
            to_agent=username,
            subject=f"📌 近期信件提醒（{rule_name}）",
            body="\n".join(lines),
            target_user=username,
            priority="normal",
            deliver_to_main=True,
        )
        return len(new_msgs)

    def run_user_check_now(self, username: str) -> dict[str, Any]:
        """Manually trigger all enabled Gmail rules for a specific user."""
        rules = self.mail_system.list_rules(username)
        total_found = 0
        checked_rules = 0
        for rule in rules:
            if not rule["enabled"]:
                continue
            if rule["rule_type"] in ("gmail_digest", "gmail_keyword"):
                checked_rules += 1
                total_found += self._run_gmail_rule(rule, force=True)
        return {"checked_rules": checked_rules, "notified_items": total_found}

    def notify_new_lab_doc(self, file_name: str, project: str, child_chunks: int) -> int:
        """Event-driven push: notify users whose `new_lab_doc` rule is enabled via local SMTP."""
        rules = self.mail_system.get_all_enabled_rules_by_type(("new_lab_doc",))
        notified = 0
        for rule in rules:
            username = str(rule["username"])
            self.mail_system.send_agent_mail(
                from_agent="rag-librarian",
                to_agent=username,
                subject=f"📚 知識庫新文件入庫：{file_name}",
                body=(
                    f"實驗室知識庫已新增並完成索引：\n"
                    f"- **檔案**：`{file_name}`\n"
                    f"- **專案**：`{project}`\n"
                    f"- **建立檢索區塊**：{child_chunks} 筆\n\n"
                    f"您現在可以直接向我詢問這份文件的內容。"
                ),
                target_user=username,
                priority="normal",
                deliver_to_main=True,
            )
            self.mail_system.mark_rule_ran(str(rule["rule_id"]))
            notified += 1
        return notified

    def _loop(self) -> None:
        while not self._stop_event.wait(self.tick_seconds):
            try:
                rules = self.mail_system.get_all_enabled_rules_by_type(
                    ("gmail_digest", "gmail_keyword")
                )
                for rule in rules:
                    if self._stop_event.is_set():
                        break
                    if self._is_rule_due(rule):
                        try:
                            self._run_gmail_rule(rule, force=False)
                        except Exception:
                            pass
            except Exception:
                pass

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="proactive-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
