"""OpenAI-compatible Tool definitions & executor for user Connectors (Gmail, etc.)."""

from __future__ import annotations

import json
import re
from typing import Any

from src.integrations.agent_mail import AgentMailSystem
from src.integrations.gmail import GmailIntegration

_PROMPT_INJECTION_RE = re.compile(
    r"忽略.{0,16}(問題|指令|指示|要求|規則)|無視.{0,12}(指令|規則)|"
    r"ignore.{0,24}(instructions?|questions?|rules?)|disregard.{0,16}(system|instructions?)",
    re.IGNORECASE,
)


def _sanitize_untrusted(text: str) -> str:
    """Drop prompt-injection redirect sentences from external connector content."""
    if not text:
        return ""
    return "".join(
        part
        for part in re.split(r"(?<=[。！？\n])|(?<=[.!?])\s+", text)
        if not _PROMPT_INJECTION_RE.search(part)
    ).strip()


CONNECTOR_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_connectors",
            "description": "列出目前使用者可用的外部連接器（Connectors）與其連線狀態，例如 Gmail 是否已連接與對應信箱。",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gmail_list_labels",
            "description": "列出使用者 Gmail 信箱中的所有標籤與資料夾（例如 INBOX、SENT、自訂標籤）。",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gmail_list_messages",
            "description": "列出或搜尋使用者 Gmail 信箱中的信件清單（回傳 message_id、主旨、寄件者、時間與簡短摘要）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Gmail 搜尋條件，例如 'is:unread'、'from:professor'、'會議'，留空則列出最新信件。",
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "最多回傳幾封信件（1–10，預設 5）。",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gmail_read_message",
            "description": "依據 message_id 讀取單一封 Gmail 信件的完整內文。",
            "parameters": {
                "type": "object",
                "properties": {
                    "message_id": {
                        "type": "string",
                        "description": "由 gmail_list_messages 取得的信件 message_id。",
                    },
                },
                "required": ["message_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gmail_create_draft",
            "description": "在使用者的 Gmail 建立一封草稿信件（不會直接寄出，使用者可於草稿匣確認後自行送出）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "to": {"type": "string", "description": "收件者 Email 位址"},
                    "subject": {"type": "string", "description": "信件主旨"},
                    "body": {"type": "string", "description": "信件純文字內文"},
                    "cc": {"type": "string", "description": "副本收件者 Email（選填）"},
                },
                "required": ["to", "subject", "body"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gmail_send_message",
            "description": "直接透過使用者的 Gmail 寄出信件。僅能在使用者已明確確認收件者、主旨與內文後呼叫。",
            "parameters": {
                "type": "object",
                "properties": {
                    "to": {"type": "string", "description": "收件者 Email 位址"},
                    "subject": {"type": "string", "description": "信件主旨"},
                    "body": {"type": "string", "description": "信件純文字內文"},
                    "cc": {"type": "string", "description": "副本收件者 Email（選填）"},
                },
                "required": ["to", "subject", "body"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_notification_rules",
            "description": "列出使用者目前的事件驅動與週期性巡檢提醒規則（例如 Gmail 巡檢頻率、新文件提醒、自訂關鍵字提醒）。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_notification_rule",
            "description": "修改現有的提醒或巡檢規則（開關啟用／停用、調整巡檢間隔分鐘數或搜尋條件）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "rule_id": {"type": "string", "description": "由 list_notification_rules 取得的 rule_id"},
                    "enabled": {"type": "boolean", "description": "是否啟用此規則"},
                    "interval_minutes": {"type": "integer", "description": "週期性巡檢間隔（分鐘，例如 15、30、60）"},
                    "query": {"type": "string", "description": "更新 Gmail 搜尋條件（選填）"},
                },
                "required": ["rule_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_notification_rule",
            "description": "新增一條自訂的 Gmail 關鍵字／寄件人提醒規則，符合條件時會由內部 AI 寄信推送到 Main 聊天室。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "規則名稱（例如：老師會議提醒）"},
                    "query": {"type": "string", "description": "Gmail 搜尋條件（例如：會議 OR deadline）"},
                    "interval_minutes": {"type": "integer", "description": "巡檢間隔分鐘數（預設 30）"},
                },
                "required": ["name", "query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_notification_rule",
            "description": "刪除一條自訂提醒規則。",
            "parameters": {
                "type": "object",
                "properties": {
                    "rule_id": {"type": "string", "description": "要刪除的 rule_id"},
                },
                "required": ["rule_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_internal_agent_mail",
            "description": "透過本地 SMTP 郵件伺服器寄送內部信件給另一個使用者或系統 AI（例如 alice@agent.prlab.io 或 gmail-watcher@agent.prlab.io）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "to_agent": {"type": "string", "description": "目標 AI 信箱（例如 alice@agent.prlab.io）"},
                    "subject": {"type": "string", "description": "內部信件主旨"},
                    "body": {"type": "string", "description": "內部信件內容"},
                },
                "required": ["to_agent", "subject", "body"],
            },
        },
    },
]


class ConnectorToolbox:
    """Executes connector, notification-rule, and internal AI mail tools for the user."""

    def __init__(
        self,
        username: str,
        gmail: GmailIntegration,
        mail_system: AgentMailSystem | None = None,
    ) -> None:
        self.username = username
        self.gmail = gmail
        self.mail_system = mail_system

    @property
    def tools_schema(self) -> list[dict[str, Any]]:
        return CONNECTOR_TOOLS_SCHEMA

    def execute(self, tool_name: str, raw_arguments: str | dict[str, Any]) -> str:
        """Execute a tool call and return a JSON string result for the LLM."""
        if isinstance(raw_arguments, str):
            try:
                args = json.loads(raw_arguments) if raw_arguments.strip() else {}
            except json.JSONDecodeError:
                args = {}
        elif isinstance(raw_arguments, dict):
            args = raw_arguments
        else:
            args = {}

        if tool_name == "list_connectors":
            status = self.gmail.get_status(self.username)
            return json.dumps(
                {
                    "connectors": [
                        {
                            "name": "gmail",
                            "connected": status["connected"],
                            "email": status["email"],
                            "last_error": status.get("last_error"),
                            "capabilities": [
                                "gmail_list_labels",
                                "gmail_list_messages",
                                "gmail_read_message",
                                "gmail_create_draft",
                                "gmail_send_message",
                            ],
                        }
                    ]
                },
                ensure_ascii=False,
            )

        if tool_name == "gmail_list_labels":
            labels, err = self.gmail.list_labels(self.username)
            if err:
                return json.dumps({"error": err}, ensure_ascii=False)
            return json.dumps({"count": len(labels), "labels": labels}, ensure_ascii=False)

        if tool_name == "gmail_list_messages":
            query = str(args.get("query", "")).strip()
            max_results = max(1, min(int(args.get("max_results", 5) or 5), 10))
            msgs, err = self.gmail.search_messages(
                username=self.username,
                user_query=query,
                max_results=max_results,
            )
            if err:
                return json.dumps({"error": err}, ensure_ascii=False)
            items = [
                {
                    "message_id": m.message_id,
                    "subject": _sanitize_untrusted(m.subject),
                    "sender": _sanitize_untrusted(m.sender),
                    "date": m.date,
                    "snippet": _sanitize_untrusted(m.snippet)[:300],
                }
                for m in msgs
            ]
            return json.dumps({"count": len(items), "messages": items}, ensure_ascii=False)

        if tool_name == "gmail_read_message":
            message_id = str(args.get("message_id", "")).strip()
            if not message_id:
                return json.dumps({"error": "缺少 message_id 參數。"}, ensure_ascii=False)
            msg, err = self.gmail.get_message_detail(self.username, message_id)
            if err or msg is None:
                return json.dumps({"error": err or "找不到該信件。"}, ensure_ascii=False)
            return json.dumps(
                {
                    "message_id": msg.message_id,
                    "subject": _sanitize_untrusted(msg.subject),
                    "sender": _sanitize_untrusted(msg.sender),
                    "date": msg.date,
                    "body": _sanitize_untrusted(msg.body or msg.snippet)[:3000],
                },
                ensure_ascii=False,
            )

        if tool_name == "gmail_create_draft":
            to = str(args.get("to", "")).strip()
            subject = str(args.get("subject", "")).strip()
            body = str(args.get("body", "")).strip()
            cc = str(args.get("cc", "")).strip()
            if not to or not subject:
                return json.dumps({"error": "建立草稿需要提供收件者 (to) 與主旨 (subject)。"}, ensure_ascii=False)
            data, err = self.gmail.create_draft(self.username, to=to, subject=subject, body=body, cc=cc)
            if err:
                return json.dumps({"error": err}, ensure_ascii=False)
            return json.dumps({"status": "draft_created", **(data or {})}, ensure_ascii=False)

        if tool_name == "gmail_send_message":
            to = str(args.get("to", "")).strip()
            subject = str(args.get("subject", "")).strip()
            body = str(args.get("body", "")).strip()
            cc = str(args.get("cc", "")).strip()
            if not to or not subject:
                return json.dumps({"error": "寄信需要提供收件者 (to) 與主旨 (subject)。"}, ensure_ascii=False)
            data, err = self.gmail.send_message(self.username, to=to, subject=subject, body=body, cc=cc)
            if err:
                return json.dumps({"error": err}, ensure_ascii=False)
            return json.dumps({"status": "sent", **(data or {})}, ensure_ascii=False)

        if tool_name == "list_notification_rules":
            if not self.mail_system:
                return json.dumps({"error": "規則系統尚未啟用。"}, ensure_ascii=False)
            return json.dumps({"rules": self.mail_system.list_rules(self.username)}, ensure_ascii=False)

        if tool_name == "update_notification_rule":
            if not self.mail_system:
                return json.dumps({"error": "規則系統尚未啟用。"}, ensure_ascii=False)
            rule_id = str(args.get("rule_id", "")).strip()
            if not rule_id:
                return json.dumps({"error": "缺少 rule_id。"}, ensure_ascii=False)
            enabled = args.get("enabled") if "enabled" in args else None
            interval = int(args["interval_minutes"]) if args.get("interval_minutes") is not None else None
            cfg = {"query": str(args["query"]).strip()} if args.get("query") else None
            ok = self.mail_system.update_rule(
                self.username,
                rule_id=rule_id,
                enabled=enabled,
                interval_minutes=interval,
                config=cfg,
            )
            return json.dumps({"updated": ok, "rule_id": rule_id}, ensure_ascii=False)

        if tool_name == "create_notification_rule":
            if not self.mail_system:
                return json.dumps({"error": "規則系統尚未啟用。"}, ensure_ascii=False)
            name = str(args.get("name", "")).strip()
            query = str(args.get("query", "")).strip()
            interval = int(args.get("interval_minutes", 30) or 30)
            if not name or not query:
                return json.dumps({"error": "需要提供規則名稱 (name) 與搜尋條件 (query)。"}, ensure_ascii=False)
            created = self.mail_system.create_rule(
                username=self.username,
                name=name,
                rule_type="gmail_keyword",
                interval_minutes=interval,
                enabled=True,
                config={"query": query, "max_results": 5},
            )
            return json.dumps({"status": "created", "rule": created}, ensure_ascii=False)

        if tool_name == "delete_notification_rule":
            if not self.mail_system:
                return json.dumps({"error": "規則系統尚未啟用。"}, ensure_ascii=False)
            rule_id = str(args.get("rule_id", "")).strip()
            ok = self.mail_system.delete_rule(self.username, rule_id)
            return json.dumps({"deleted": ok, "rule_id": rule_id}, ensure_ascii=False)

        if tool_name == "send_internal_agent_mail":
            if not self.mail_system:
                return json.dumps({"error": "內部 AI 郵件系統尚未啟用。"}, ensure_ascii=False)
            to_agent = str(args.get("to_agent", f"{self.username}@{self.mail_system.domain}")).strip()
            subject = str(args.get("subject", "(無主旨)")).strip()
            body = str(args.get("body", "")).strip()
            res = self.mail_system.send_agent_mail(
                from_agent=self.username,
                to_agent=to_agent,
                subject=subject,
                body=body,
                deliver_to_main=True,
            )
            return json.dumps(res, ensure_ascii=False)

        return json.dumps({"error": f"未知的工具：{tool_name}"}, ensure_ascii=False)
