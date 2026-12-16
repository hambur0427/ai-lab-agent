"""Authenticated FastAPI server for Lab RAG (Open WebUI, Upload/Embed, Retrieve, RBAC).

Roles:
  - admin: Manage users, upload/embed files, trigger ingest, delete docs, query/retrieve.
  - user:  Query (/v1/chat/completions), retrieve (/v1/retrieve), embeddings, list docs.

Swagger UI: http://<GB10-IP>:8000/docs
"""

from __future__ import annotations

import hmac
import json
import re
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from urllib.parse import quote

import uvicorn
from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.auth import AuthenticatedUser, AuthManager, Role
from src.config import settings
from src.access_policy import Scope, Denied, guarded_answer, self_profile
from src.integrations.agent_mail import AgentMailSystem
from src.integrations.gmail import (
    GmailIntegration,
    format_gmail_context,
    should_search_gmail,
)
from src.integrations.tools import ConnectorToolbox
from src.integrations.watcher import ProactiveWatcher
from contextlib import contextmanager


@contextmanager
def access(user, operation):
    try:
        scope = Scope(settings.access_policy, user, operation) if settings.access_policy else None
        yield scope
        if scope:
            scope.check()
            scope.log("complete")
    except Denied:
        raise HTTPException(403, "本次查詢未獲授權。") from None
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        if settings.access_policy is None:
            raise
        raise HTTPException(503, "無法完成安全查詢，請聯絡管理員。") from None

from src.generation.generator import LabRAGService
from src.generation.prompts import format_page_span
from src.ingestion.pipeline import IngestionPipeline
from src.models import ContextItem

_SAFE_SEGMENT_RE = re.compile(r"[^A-Za-z0-9_\-\u4e00-\u9fff\.]+")
_bearer_scheme = HTTPBearer(auto_error=False)
_PROJECT_ROOT = Path(__file__).resolve().parent
_FRONTEND_OUT = _PROJECT_ROOT / "frontend" / "out"
_WEB_INDEX = _PROJECT_ROOT / "web" / "index.html"


class LoginRequest(BaseModel):
    username: str
    password: str


class CreateUserRequest(BaseModel):
    username: str
    password: str = Field(min_length=6)
    role: Role = "user"


class UpdateUserRequest(BaseModel):
    role: Role | None = None
    is_active: bool | None = None
    new_password: str | None = Field(default=None, min_length=6)


class ChatMessage(BaseModel):
    role: str
    content: Any


class ChatCompletionRequest(BaseModel):
    model: str = Field(default="lab-rag")
    messages: list[ChatMessage]
    stream: bool = False
    temperature: float | None = None
    session_type: Literal["session", "main"] = "session"


class CreateRuleRequest(BaseModel):
    name: str
    rule_type: str = "gmail_keyword"
    interval_minutes: int = 30
    enabled: bool = True
    config: dict[str, Any] = Field(default_factory=dict)


class UpdateRuleRequest(BaseModel):
    enabled: bool | None = None
    interval_minutes: int | None = None
    name: str | None = None
    config: dict[str, Any] | None = None


class SendAgentMailRequest(BaseModel):
    to_agent: str
    subject: str
    body: str


class UpdateAgentMailRequest(BaseModel):
    status: Literal["read", "unread"] | None = None
    starred: bool | None = None


class RetrieveRequest(BaseModel):
    query: str
    project: str | None = None
    doc_type: Literal["pdf", "markdown"] | None = None
    year: int | None = None


class EmbeddingRequest(BaseModel):
    input: str | list[str]
    model: str = Field(default="BAAI/bge-m3")


class IngestRequest(BaseModel):
    force: bool = False


class AppState:
    rag: LabRAGService
    auth: AuthManager
    gmail: GmailIntegration
    mail_system: AgentMailSystem
    watcher: ProactiveWatcher
    lock: threading.Lock


state = AppState()


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.ensure_directories()
    state.lock = threading.Lock()
    state.rag = LabRAGService(config=settings)
    state.auth = AuthManager(
        db_path=settings.sqlite_path,
        secret_key=settings.auth_secret,
        secret_file=settings.storage_dir / ".auth_secret",
        token_ttl_seconds=settings.token_ttl_seconds,
        mail_domain=settings.agent_mail_domain,
    )
    state.gmail = GmailIntegration(
        db_path=settings.sqlite_path,
        client_id=settings.gmail_client_id,
        client_secret=settings.gmail_client_secret,
        redirect_uri=settings.gmail_redirect_uri,
        state_secret=state.auth._secret,
    )
    state.mail_system = AgentMailSystem(
        db_path=settings.sqlite_path,
        smtp_host=settings.agent_smtp_host,
        smtp_port=settings.agent_smtp_port,
        domain=settings.agent_mail_domain,
        enable_smtp=settings.agent_smtp_enabled,
    )
    state.mail_system.start_smtp_server()
    state.watcher = ProactiveWatcher(
        db_path=settings.sqlite_path,
        mail_system=state.mail_system,
        gmail=state.gmail,
        tick_seconds=settings.watcher_tick_seconds,
    )
    state.watcher.start()
    if settings.init_admin_user and settings.init_admin_password:
        state.auth.ensure_initial_admin(
            username=settings.init_admin_user,
            password=settings.init_admin_password,
        )
    try:
        yield
    finally:
        state.watcher.stop()
        state.mail_system.stop_smtp_server()
        state.rag.qdrant.close()


app = FastAPI(
    title="Lab RAG Authenticated API",
    version="0.2.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def require_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> AuthenticatedUser:
    """Require either a valid logged-in user Bearer token or the read-only service API key."""
    if credentials is None or not credentials.credentials:
        raise HTTPException(status_code=401, detail="請先登入並提供有效的 Bearer Token。")

    token = credentials.credentials.strip()

    # Check read-only service API key (e.g., for Open WebUI Connection)
    service_key = settings.api_key.strip()
    if service_key and hmac.compare_digest(token, service_key):
        return AuthenticatedUser(
            username="openwebui-service",
            role="user",
            auth_method="service_key",
        )

    user = state.auth.verify_access_token(token)
    if user is None:
        raise HTTPException(status_code=401, detail="Token 無效、已過期或帳號已停用。")
    return user


def require_admin(user: AuthenticatedUser = Depends(require_user)) -> AuthenticatedUser:
    """Restrict write/admin operations (upload, ingest, delete, user management) to admins."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="權限不足：此操作僅限管理者 (admin) 執行。")
    return user


from src.governance import install
install(app, state, settings, require_admin)
from src.registry import install_registry
install_registry(app, require_admin)


def _sanitize_segment(raw: str, fallback: str) -> str:
    cleaned = _SAFE_SEGMENT_RE.sub("_", raw.strip()).strip("._")
    if not cleaned or cleaned in (".", ".."):
        return fallback
    return cleaned


def _extract_text_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            str(part.get("text", ""))
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        ]
        return "\n".join(parts)
    return str(content or "")


def _is_openwebui_utility_task(text: str) -> bool:
    stripped = text.strip()
    return stripped.startswith("### Task:") or (
        "Generate a concise" in stripped and "title" in stripped.lower()
    )


def _extract_project_from_model(model_id: str) -> str | None:
    prefix = f"{settings.served_model_name}/"
    if model_id.startswith(prefix):
        project = model_id.removeprefix(prefix).strip()
        return project or None
    return None


def _format_citations_markdown(contexts: list[ContextItem]) -> str:
    if not contexts:
        return ""
    lines = ["\n\n---\n### 引用來源"]
    for ctx in contexts:
        pages = format_page_span(ctx.page_start, ctx.page_end)
        lines.append(
            f"- **[{ctx.citation_id}]** `{ctx.file_name}`"
            f"（專案：`{ctx.project}`｜章節：`{ctx.section_path}`｜頁碼：{pages}｜相關度：`{ctx.best_score:.2f}`）"
        )
    return "\n".join(lines)


def _passthrough_llm(messages: list[ChatMessage]) -> str:
    payload = [
        {"role": m.role, "content": _extract_text_content(m.content)}
        for m in messages
    ]
    if settings.llm_backend == "openai_compat":
        from openai import OpenAI

        client = OpenAI(
            base_url=settings.llm_base_url.rstrip("/"),
            api_key=settings.llm_api_key or "not-needed",
        )
        resp = client.chat.completions.create(
            model=settings.ollama_model,
            messages=payload,
            temperature=0.3,
            stream=False,
        )
        return str(resp.choices[0].message.content or "")

    import ollama

    client = ollama.Client(host=settings.ollama_host)
    resp = client.chat(
        model=settings.ollama_model,
        messages=payload,
        options={"temperature": 0.3},
        stream=False,
    )
    return str(resp["message"]["content"])


# ---------------------------------------------------------------------------
# Health & Authentication Endpoints
# ---------------------------------------------------------------------------


@app.get("/health")
def health() -> dict[str, Any]:
    stats = state.rag.sqlite.get_stats()
    return {
        "status": "ok",
        "documents": stats["documents"],
        "parent_chunks": stats["parent_chunks"],
        "child_vectors": state.rag.qdrant.count_points(),
        "smtp_running": state.mail_system.smtp_running,
        "smtp_address": f"{settings.agent_smtp_host}:{settings.agent_smtp_port}",
    }


@app.post("/auth/login")
def login(req: LoginRequest) -> dict[str, Any]:
    """Authenticate with username & password and obtain a Bearer access token."""
    user = state.auth.authenticate(req.username, req.password)
    if user is None:
        raise HTTPException(status_code=401, detail="帳號或密碼錯誤，或帳號已停用。")
    token, expires_in = state.auth.create_access_token(user)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "username": user.username,
        "role": user.role,
        "agent_email": user.agent_email,
    }


@app.get("/auth/me")
def get_me(user: AuthenticatedUser = Depends(require_user)) -> dict[str, Any]:
    return {
        "username": user.username,
        "role": user.role,
        "auth_method": user.auth_method,
        "agent_email": user.agent_email,
    }


@app.get("/auth/users")
def list_users(_: AuthenticatedUser = Depends(require_admin)) -> dict[str, Any]:
    return {"users": state.auth.list_users()}


@app.post("/auth/users")
def create_user(
    req: CreateUserRequest,
    _: AuthenticatedUser = Depends(require_admin),
) -> dict[str, Any]:
    try:
        agent_email = state.auth.create_user(req.username, req.password, role=req.role)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "status": "created",
        "username": req.username,
        "role": req.role,
        "agent_email": agent_email,
    }


@app.patch("/auth/users/{username}")
def update_user(
    username: str,
    req: UpdateUserRequest,
    admin: AuthenticatedUser = Depends(require_admin),
) -> dict[str, Any]:
    if username == admin.username and req.is_active is False:
        raise HTTPException(status_code=400, detail="無法停用目前正在登入的管理者帳號。")
    try:
        updated = state.auth.update_user(
            username=username,
            role=req.role,
            is_active=req.is_active,
            new_password=req.new_password,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(status_code=404, detail=f"找不到使用者 `{username}`。")
    return {"status": "updated", "username": username}


# ---------------------------------------------------------------------------
# Gmail OAuth 2.0 Integration Endpoints (Mode A: Live Read-Only Search)
# ---------------------------------------------------------------------------


@app.get("/integrations/gmail/status")
def gmail_status(user: AuthenticatedUser = Depends(require_user)) -> dict[str, Any]:
    return state.gmail.get_status(user.username)


@app.get("/integrations/gmail/connect")
def gmail_connect(user: AuthenticatedUser = Depends(require_user)) -> dict[str, str]:
    try:
        auth_url = state.gmail.build_authorize_url(user.username)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"auth_url": auth_url}


@app.get("/integrations/gmail/callback", include_in_schema=False)
def gmail_callback(
    code: str | None = None,
    error: str | None = None,
    state: str | None = None,
):
    if error:
        return RedirectResponse(url=f"/?gmail=error&reason={quote(error)}")
    if not code or not state:
        return RedirectResponse(url="/?gmail=error&reason=missing_code_or_state")
    try:
        _, email_addr = globals()["state"].gmail.handle_callback(code=code, state=state)
    except ValueError as exc:
        return RedirectResponse(url=f"/?gmail=error&reason={quote(str(exc))}")
    return RedirectResponse(url=f"/?gmail=connected&email={quote(email_addr)}")


@app.delete("/integrations/gmail/disconnect")
def gmail_disconnect(user: AuthenticatedUser = Depends(require_user)) -> dict[str, str]:
    state.gmail.disconnect(user.username)
    return {"status": "disconnected"}


@app.get("/integrations/gmail/test")
def gmail_test(user: AuthenticatedUser = Depends(require_user)) -> dict[str, Any]:
    return state.gmail.test_connection(user.username)


# ---------------------------------------------------------------------------
# Duet Main Chatroom, Notification Rules & Internal AI Mailbox Endpoints
# ---------------------------------------------------------------------------


@app.get("/v1/main/messages")
def get_main_feed(user: AuthenticatedUser = Depends(require_user)) -> dict[str, Any]:
    state.mail_system.ensure_default_rules(user.username)
    messages, unread = state.mail_system.get_main_messages(user.username)
    return {"messages": messages, "unread_count": unread}


@app.post("/v1/main/read")
def mark_main_feed_read(user: AuthenticatedUser = Depends(require_user)) -> dict[str, str]:
    state.mail_system.mark_main_read(user.username)
    return {"status": "ok"}


@app.delete("/v1/main/messages")
def clear_main_feed(user: AuthenticatedUser = Depends(require_user)) -> dict[str, str]:
    state.mail_system.clear_main_messages(user.username)
    return {"status": "cleared"}


@app.post("/v1/main/check-now")
def trigger_main_check(user: AuthenticatedUser = Depends(require_user)) -> dict[str, Any]:
    return state.watcher.run_user_check_now(user.username)


@app.get("/v1/rules")
def list_user_rules(user: AuthenticatedUser = Depends(require_user)) -> dict[str, Any]:
    return {"rules": state.mail_system.list_rules(user.username)}


@app.post("/v1/rules")
def create_user_rule(
    req: CreateRuleRequest,
    user: AuthenticatedUser = Depends(require_user),
) -> dict[str, Any]:
    rule = state.mail_system.create_rule(
        username=user.username,
        name=req.name,
        rule_type=req.rule_type,
        interval_minutes=req.interval_minutes,
        enabled=req.enabled,
        config=req.config,
    )
    return {"status": "created", "rule": rule}


@app.patch("/v1/rules/{rule_id:path}")
def update_user_rule(
    rule_id: str,
    req: UpdateRuleRequest,
    user: AuthenticatedUser = Depends(require_user),
) -> dict[str, Any]:
    ok = state.mail_system.update_rule(
        username=user.username,
        rule_id=rule_id,
        enabled=req.enabled,
        interval_minutes=req.interval_minutes,
        name=req.name,
        config=req.config,
    )
    if not ok:
        raise HTTPException(status_code=404, detail=f"找不到規則：{rule_id}")
    return {"status": "updated", "rule_id": rule_id}


@app.delete("/v1/rules/{rule_id:path}")
def delete_user_rule(
    rule_id: str,
    user: AuthenticatedUser = Depends(require_user),
) -> dict[str, Any]:
    ok = state.mail_system.delete_rule(user.username, rule_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"找不到規則：{rule_id}")
    return {"status": "deleted", "rule_id": rule_id}


@app.get("/v1/agent-mails")
def list_agent_mails(
    limit: int = 50,
    _: AuthenticatedUser = Depends(require_admin),
) -> dict[str, Any]:
    return {
        "smtp_running": state.mail_system.smtp_running,
        "smtp_address": f"{settings.agent_smtp_host}:{settings.agent_smtp_port}",
        "domain": settings.agent_mail_domain,
        "mails": state.mail_system.list_agent_mails(limit=max(1, min(limit, 200))),
    }


@app.get("/v1/my-agent-mails")
def list_my_agent_mails(
    limit: int = 100,
    user: AuthenticatedUser = Depends(require_user),
) -> dict[str, Any]:
    """Return internal AI mails visible to the logged-in user."""
    user_email = user.agent_email or f"{user.username}@{settings.agent_mail_domain}"
    target_filter = None if user.role == "admin" else user.username
    email_filter = None if user.role == "admin" else user_email
    return {
        "smtp_running": state.mail_system.smtp_running,
        "smtp_address": f"{settings.agent_smtp_host}:{settings.agent_smtp_port}",
        "domain": settings.agent_mail_domain,
        "my_email": user_email,
        "mails": state.mail_system.list_agent_mails(
            limit=max(1, min(limit, 200)),
            target_user=target_filter,
            user_email=email_filter,
        ),
    }


@app.post("/v1/my-agent-mails/send")
def send_my_agent_mail(
    req: SendAgentMailRequest,
    user: AuthenticatedUser = Depends(require_user),
) -> dict[str, Any]:
    """Send an internal email from the logged-in user's `<name>@agent.prlab.io` via local SMTP."""
    sender = user.agent_email or f"{user.username}@{settings.agent_mail_domain}"
    return state.mail_system.send_agent_mail(
        from_agent=sender,
        to_agent=req.to_agent.strip(),
        subject=req.subject.strip() or "(無主旨)",
        body=req.body.strip(),
        deliver_to_main=True,
    )


@app.patch("/v1/my-agent-mails/{mail_id}")
def update_my_agent_mail(
    mail_id: str,
    req: UpdateAgentMailRequest,
    _: AuthenticatedUser = Depends(require_user),
) -> dict[str, Any]:
    ok = state.mail_system.update_agent_mail(
        mail_id=mail_id,
        status=req.status,
        starred=req.starred,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="找不到該信件")
    return {"status": "updated", "mail_id": mail_id}


@app.post("/v1/my-agent-mails/test")
def send_test_agent_mail(
    user: AuthenticatedUser = Depends(require_user),
) -> dict[str, Any]:
    """Send a test internal SMTP email to the user's `<name>@agent.prlab.io` address."""
    recipient = user.agent_email or f"{user.username}@{settings.agent_mail_domain}"
    return state.mail_system.send_agent_mail(
        from_agent="system-check",
        to_agent=recipient,
        subject="📬 本地 AI Mail Server 測試信",
        body=(
            f"嗨 `{user.username}`，這是一封由 `system-check@{settings.agent_mail_domain}` "
            f"透過本地 SMTP 寄給您的專屬 AI 信箱 `{recipient}` 的測試信件。\n\n"
            "代表您的內部 AI 郵件伺服器運作正常！"
        ),
        target_user=user.username,
        priority="normal",
        deliver_to_main=True,
    )


# ---------------------------------------------------------------------------
# Knowledge Base Ingestion & Document Management (Admin-only writes)
# ---------------------------------------------------------------------------


@app.get("/v1/profile/me")
def profile_me(user: AuthenticatedUser = Depends(require_user)):
    if not settings.access_policy or not settings.profile_store:
        raise HTTPException(404, "個人資料服務未啟用。")
    with access(user, "profile") as scope:
        return self_profile(scope, settings.profile_store)


@app.get("/v1/documents")
def list_documents(_: AuthenticatedUser = Depends(require_user)) -> dict[str, Any]:
    docs = list(state.rag.sqlite.get_all_documents().values())
    with access(_, "documents") as scope:
        if scope:
            docs = [doc for doc in docs if doc["project"] in scope.projects and scope.valid(doc)]
    return {"count": len(docs), "documents": docs}


@app.post("/v1/upload")
async def upload_and_embed(
    file: UploadFile = File(...),
    project: str = Form(default="general"),
    _: AuthenticatedUser = Depends(require_admin),
) -> dict[str, Any]:
    """Upload a PDF or Markdown file and immediately embed & index it (admin only)."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="檔名不可為空。")

    orig_path = Path(file.filename)
    ext = orig_path.suffix.lower()
    if ext not in settings.supported_extensions:
        raise HTTPException(
            status_code=400,
            detail=f"不支援的檔案格式 `{ext}`，僅支援 {', '.join(settings.supported_extensions)}。",
        )

    safe_project = _sanitize_segment(project, fallback="general")
    safe_stem = _sanitize_segment(orig_path.stem, fallback=f"doc_{uuid.uuid4().hex[:8]}")
    safe_name = f"{safe_stem}{ext}"

    target_dir = (settings.raw_data_dir / safe_project).resolve()
    raw_root = settings.raw_data_dir.resolve()
    if raw_root not in target_dir.parents and target_dir != raw_root:
        raise HTTPException(status_code=400, detail="無效的專案目錄名稱。")

    target_dir.mkdir(parents=True, exist_ok=True)
    dest_path = target_dir / safe_name

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="上傳檔案內容為空。")
    dest_path.write_bytes(content)

    with state.lock:
        pipeline = IngestionPipeline(
            config=settings,
            sqlite_store=state.rag.sqlite,
            qdrant_store=state.rag.qdrant,
            embedder=state.rag.embedder,
        )
        report = pipeline.run(force_reindex=False)

    if report.added > 0 or report.modified > 0:
        state.watcher.notify_new_lab_doc(
            file_name=safe_name,
            project=safe_project,
            child_chunks=report.child_chunks_created,
        )

    return {
        "status": "indexed",
        "saved_path": dest_path.relative_to(raw_root).as_posix(),
        "project": safe_project,
        "added": report.added,
        "modified": report.modified,
        "parent_chunks_created": report.parent_chunks_created,
        "child_chunks_created": report.child_chunks_created,
        "errors": [{"file": f, "error": e} for f, e in report.errors],
    }


@app.post("/v1/ingest")
def trigger_ingest(
    req: IngestRequest | None = None,
    _: AuthenticatedUser = Depends(require_admin),
) -> dict[str, Any]:
    """Trigger incremental document sync across data/raw (admin only)."""
    force = req.force if req else False
    with state.lock:
        pipeline = IngestionPipeline(
            config=settings,
            sqlite_store=state.rag.sqlite,
            qdrant_store=state.rag.qdrant,
            embedder=state.rag.embedder,
        )
        report = pipeline.run(force_reindex=force)

    return {
        "added": report.added,
        "modified": report.modified,
        "deleted": report.deleted,
        "unchanged": report.unchanged,
        "parent_chunks_created": report.parent_chunks_created,
        "child_chunks_created": report.child_chunks_created,
        "errors": [{"file": f, "error": e} for f, e in report.errors],
    }


@app.delete("/v1/documents/{doc_id}")
def delete_document(
    doc_id: str,
    _: AuthenticatedUser = Depends(require_admin),
) -> dict[str, Any]:
    """Remove a document's vectors and parent chunks from the index (admin only)."""
    with state.lock:
        state.rag.qdrant.delete_by_doc_id(doc_id)
        state.rag.sqlite.delete_document(doc_id)
    return {"status": "deleted", "doc_id": doc_id}


# ---------------------------------------------------------------------------
# Retrieval, Embeddings & OpenAI-Compatible Chat Endpoints (User & Admin)
# ---------------------------------------------------------------------------


@app.post("/v1/retrieve")
def retrieve_only(
    req: RetrieveRequest,
    _: AuthenticatedUser = Depends(require_user),
) -> dict[str, Any]:
    """Pure retrieval endpoint: Hybrid Search + Rerank + Parent Context without LLM generation."""
    explicit_filters = {
        "project": req.project,
        "doc_type": req.doc_type,
        "year": req.year,
    }
    with state.lock, access(_, "retrieve") as scope:
        analysis, contexts, refusal = state.rag.retrieve(
            req.query, explicit_filters=explicit_filters, scope=scope
        )

    return {
        "query": analysis.original_query,
        "expanded_queries": analysis.search_queries,
        "filters": analysis.filters,
        "matched_terms": analysis.matched_terms,
        "refused": refusal is not None,
        "refusal_reason": refusal,
        "results": [
            {
                "citation_id": c.citation_id,
                "doc_id": c.doc_id,
                "parent_id": c.parent_id,
                "file_name": c.file_name,
                "file_path": c.file_path,
                "project": c.project,
                "doc_type": c.doc_type,
                "section_path": c.section_path,
                "page_start": c.page_start,
                "page_end": c.page_end,
                "score": c.best_score,
                "content": c.content,
            }
            for c in contexts
        ],
    }


@app.post("/v1/embeddings")
def create_embeddings(
    req: EmbeddingRequest,
    _: AuthenticatedUser = Depends(require_user),
) -> dict[str, Any]:
    """OpenAI-compatible embeddings endpoint backed by local BAAI/bge-m3."""
    texts = [req.input] if isinstance(req.input, str) else req.input
    if not texts:
        raise HTTPException(status_code=400, detail="input 不可為空。")

    with state.lock:
        outputs = state.rag.embedder.embed_texts(texts)

    return {
        "object": "list",
        "model": settings.embedding_model,
        "data": [
            {
                "object": "embedding",
                "index": idx,
                "embedding": emb.dense,
            }
            for idx, emb in enumerate(outputs)
        ],
    }


@app.get("/v1/models")
def list_models(_: AuthenticatedUser = Depends(require_user)) -> dict[str, Any]:
    now = int(time.time())
    model_ids = [settings.served_model_name]
    projects = state.rag.sqlite.list_distinct_filters().get("projects", [])
    with access(_, "models") as scope:
        if scope:
            projects = [p for p in projects if p in scope.projects]
    for proj in projects:
        model_ids.append(f"{settings.served_model_name}/{proj}")

    return {
        "object": "list",
        "data": [
            {
                "id": mid,
                "object": "model",
                "created": now,
                "owned_by": "lab-rag-local",
            }
            for mid in model_ids
        ],
    }


@app.post("/v1/chat/completions")
def chat_completions(
    req: ChatCompletionRequest,
    user: AuthenticatedUser = Depends(require_user),
):
    user_messages = [m for m in req.messages if m.role == "user"]
    if not user_messages:
        raise HTTPException(status_code=400, detail="No user message provided")

    latest_query = _extract_text_content(user_messages[-1].content).strip()
    completion_id = f"chatcmpl-{uuid.uuid4().hex}"
    created = int(time.time())

    if settings.access_policy:
        project = _extract_project_from_model(req.model)
        with state.lock, access(user, "chat") as scope:
            reply = guarded_answer(state.rag, latest_query, {"project": project}, scope,
                                   _format_citations_markdown)
        base = dict(id=completion_id, created=created, model=req.model)
        message = dict(role="assistant", content=reply)
        if not req.stream:
            return dict(base, object="chat.completion",
                        choices=[dict(index=0, message=message, finish_reason="stop")])

        def checked_stream():
            for delta, finish in ((message, None), ({}, "stop")):
                chunk = dict(base, object="chat.completion.chunk",
                             choices=[dict(index=0, delta=delta, finish_reason=finish)])
                yield "data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(checked_stream(), media_type="text/event-stream")

    if _is_openwebui_utility_task(latest_query):
        utility_reply = _passthrough_llm(req.messages)
        if not req.stream:
            return {
                "id": completion_id,
                "object": "chat.completion",
                "created": created,
                "model": req.model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": utility_reply},
                        "finish_reason": "stop",
                    }
                ],
            }

        def utility_stream():
            chunk = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": req.model,
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "content": utility_reply},
                        "finish_reason": None,
                    }
                ],
            }
            yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
            end_chunk = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": req.model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
            yield f"data: {json.dumps(end_chunk, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(utility_stream(), media_type="text/event-stream")

    project_filter = _extract_project_from_model(req.model)
    explicit_filters = {"project": project_filter} if project_filter else None
    history = [
        {"role": m.role, "content": _extract_text_content(m.content)}
        for m in req.messages[:-1]
        if m.role in ("user", "assistant")
    ]

    # Connector Toolbox (lets the LLM actively list connectors, labels, messages, rules & internal mail)
    toolbox = ConnectorToolbox(
        username=user.username,
        gmail=state.gmail,
        mail_system=state.mail_system,
    )
    is_main_chat = req.session_type == "main"
    if is_main_chat:
        state.mail_system.append_main_message(
            username=user.username,
            role="user",
            content=latest_query,
            is_read=True,
        )

    gmail_status_info = state.gmail.get_status(user.username)
    if gmail_status_info["connected"]:
        connector_summary = (
            f"【已連接的 Connectors】：Gmail（{gmail_status_info['email']}）。"
            "使用者詢問信箱、要求建立草稿／寄信或調整提醒規則時，請直接呼叫 list_connectors / gmail_list_labels / "
            "gmail_list_messages / gmail_read_message / gmail_create_draft / gmail_send_message / "
            "list_notification_rules / update_notification_rule / create_notification_rule 工具"
            "（寄信前務必先列明收件人、主旨、內文請使用者確認）。"
        )
    else:
        connector_summary = (
            "【已連接的 Connectors】：目前無（Gmail 尚未連接）。"
            "若使用者詢問信箱內容，可呼叫 list_connectors 確認並引導至左下角「設定 → Connectors」連接 Gmail。"
            "若使用者要求調整提醒或巡檢規則，可呼叫 list_notification_rules / update_notification_rule / create_notification_rule。"
        )

    if not req.stream:
        with state.lock:
            result = state.rag.ask(
                latest_query,
                explicit_filters=explicit_filters,
                history=history,
                extra_context=connector_summary,
                toolbox=toolbox,
            )
        if is_main_chat:
            state.mail_system.append_main_message(
                username=user.username,
                role="assistant",
                content=result.answer,
                source_agent=f"main@{settings.agent_mail_domain}",
                is_read=True,
            )
        return {
            "id": completion_id,
            "object": "chat.completion",
            "created": created,
            "model": req.model,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": result.answer},
                    "finish_reason": "stop",
                }
            ],
        }

    with state.lock:
        _, _, token_stream, _ = state.rag.ask_stream(
            latest_query,
            explicit_filters=explicit_filters,
            history=history,
            extra_context=connector_summary,
            toolbox=toolbox,
        )

    def sse_generator():
        first = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": req.model,
            "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}],
        }
        yield f"data: {json.dumps(first, ensure_ascii=False)}\n\n"

        accumulated: list[str] = []
        for token in token_stream:
            accumulated.append(token)
            delta_chunk = {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": req.model,
                "choices": [{"index": 0, "delta": {"content": token}, "finish_reason": None}],
            }
            yield f"data: {json.dumps(delta_chunk, ensure_ascii=False)}\n\n"

        if is_main_chat and accumulated:
            state.mail_system.append_main_message(
                username=user.username,
                role="assistant",
                content="".join(accumulated),
                source_agent=f"main@{settings.agent_mail_domain}",
                is_read=True,
            )

        done_chunk = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": req.model,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        }
        yield f"data: {json.dumps(done_chunk, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


from src.gmail import install_mail
install_mail(app, state, require_user, access)
if _FRONTEND_OUT.exists():
    app.mount("/", StaticFiles(directory=str(_FRONTEND_OUT), html=True), name="nextjs-frontend")
elif _WEB_INDEX.exists():
    @app.get("/", include_in_schema=False)
    def serve_legacy_frontend():
        return FileResponse(str(_WEB_INDEX), media_type="text/html; charset=utf-8")


if __name__ == "__main__":
    uvicorn.run(
        "server:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=False,
    )


