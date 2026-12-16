"""Read-only Gmail for an interactive local session. No mail index or chat persistence."""

import base64
import hashlib
import json
import os
import re
import secrets
import time
from email.message import Message
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from src.models import ContextItem

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
ORIGIN = "http://127.0.0.1:8000"
REDIRECT = ORIGIN + "/mail/"


class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "head"):
            self.hidden += 1
        if tag in ("br", "p", "div", "tr", "li"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("style", "script", "head"):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def parse_mail(raw, part):
    metadata = Message()
    for header in part.get("headers", []):
        if header.get("name", "").lower() == "content-type":
            metadata["Content-Type"] = header["value"]
            break
    try:
        body = raw.decode(metadata.get_content_charset() or "utf-8", errors="replace")
    except (LookupError, ValueError):
        body = raw.decode("utf-8", errors="replace")
    if part["mimeType"] == "text/html":
        text = Text()
        text.feed(body)
        body = "".join(text.parts)
    return re.sub(r"\n\s*\n+", "\n\n", body).strip()


class Connect(BaseModel):
    code: str = Field(max_length=4096)
    state: str = Field(max_length=180)


class Search(BaseModel):
    query: str = Field(default="", max_length=400)
    page: str = Field(default="", max_length=300)


class Ask(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=5)
    question: str = Field(min_length=1, max_length=1200)
    rag: bool = False


def google(url, *, token=None, data=None, params=None):
    try:
        headers = {"Authorization": "Bearer " + token} if token else {}
        r = httpx.request(
            "POST" if data else "GET",
            url,
            headers=headers,
            data=data,
            params=params,
            timeout=20,
            trust_env=False,
        )
        if not r.is_success:
            raise HTTPException(
                502, "Google 拒絕請求。請確認 Gmail API、測試使用者與授權是否有效。"
            )
        return r.json() if r.content else {}
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "無法連線至 Google 或回應無效。") from None


def vault():
    return Path(os.environ["LOCALAPPDATA"]) / "LabRAG" / "gmail-client.bin"


def client():
    import win32crypt

    try:
        return json.loads(
            win32crypt.CryptUnprotectData(vault().read_bytes(), None, None, None, 0)[1]
        )
    except Exception:
        raise HTTPException(409, "請先匯入有效的 Google Web OAuth 用戶端 JSON。") from None


def install_mail(app, state, require_user, access):
    # Keep OAuth authorization codes out of the Uvicorn access log.
    import logging

    class HideCallback(logging.Filter):
        def filter(self, record):
            if (
                isinstance(record.args, tuple)
                and len(record.args) == 5
                and str(record.args[2]).startswith("/mail/?")
            ):
                record.args = (*record.args[:2], "/mail/", *record.args[3:])
            return True

    logging.getLogger("uvicorn.access").addFilter(HideCallback())
    pending = {}
    sessions = {}

    def identity(request: Request, response: Response, user=Depends(require_user)):
        if (
            os.name != "nt"
            or user.auth_method != "token"
            or request.headers.get("host") != "127.0.0.1:8000"
            or request.client.host != "127.0.0.1"
            or request.headers.get("origin", ORIGIN) != ORIGIN
        ):
            raise HTTPException(403, "只允許本機 127.0.0.1:8000 的個人登入。")
        response.headers["Cache-Control"] = "no-store"
        key = hashlib.sha256(request.headers["authorization"].encode()).hexdigest()
        for pool in (pending, sessions):
            for k, v in list(pool.items()):
                if v[0] <= time.time():
                    pool.pop(k, None)
        return key, user

    def audit(user, action):
        with vault().with_name("gmail-events.jsonl").open("a", encoding="utf8") as out:
            out.write(
                json.dumps(
                    dict(
                        at=time.time(),
                        actor=hashlib.sha256(user.username.encode()).hexdigest(),
                        action=action,
                    )
                )
                + "\n"
            )

    def current(auth):
        key, user = auth
        row = sessions.get(key)
        if not row:
            raise HTTPException(409, "請重新連結 Gmail。")
        return row[1]

    router = APIRouter(prefix="/v1/mail")

    @router.get("/status")
    def status(auth=Depends(identity)):
        key, user = auth
        return dict(configured=vault().exists(), connected=key in sessions, redirect=REDIRECT)

    @router.post("/client")
    async def configure(request: Request, auth=Depends(identity)):
        import win32crypt

        if auth[1].role != "admin":
            raise HTTPException(403, "僅限管理員設定用戶端。")
        try:
            web = (await request.json())["web"]
            if (
                REDIRECT not in web["redirect_uris"]
                or not web["client_id"].endswith(".apps.googleusercontent.com")
                or not web["client_secret"]
            ):
                raise ValueError
            payload = json.dumps({k: web[k] for k in ("client_id", "client_secret")}).encode()
        except (KeyError, TypeError, ValueError, AttributeError):
            raise HTTPException(422, "請使用網頁應用程式 JSON，並登錄 " + REDIRECT) from None
        vault().parent.mkdir(parents=True, exist_ok=True)
        vault().write_bytes(
            win32crypt.CryptProtectData(payload, "LabRAG Gmail", None, None, None, 0)
        )
        pending.clear()
        audit(auth[1], "configure")
        return {"ok": True}

    @router.post("/start")
    def start(auth=Depends(identity)):
        nonce = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        pending[auth[0]] = (time.time() + 600, nonce, verifier)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        return {
            "url": "https://accounts.google.com/o/oauth2/v2/auth?"
            + urlencode(
                dict(
                    client_id=client()["client_id"],
                    redirect_uri=REDIRECT,
                    response_type="code",
                    scope=SCOPE,
                    state=nonce,
                    access_type="online",
                    prompt="select_account consent",
                    code_challenge=challenge,
                    code_challenge_method="S256",
                )
            )
        }

    @router.post("/finish")
    def finish(req: Connect, auth=Depends(identity)):
        row = pending.pop(auth[0], None)
        if not row or not secrets.compare_digest(row[1].encode(), req.state.encode()):
            raise HTTPException(400, "授權流程已失效，請重新連結。")
        data = google(
            "https://oauth2.googleapis.com/token",
            data=dict(
                **client(),
                code=req.code,
                code_verifier=row[2],
                redirect_uri=REDIRECT,
                grant_type="authorization_code",
            ),
        )
        if set(data.get("scope", "").split()) != {SCOPE}:
            raise HTTPException(403, "需要且僅接受 Gmail 唯讀權限。")
        sessions[auth[0]] = (time.time() + int(data["expires_in"]) - 30, data["access_token"])
        audit(auth[1], "connect")
        return {"ok": True}

    @router.post("/forget")
    def forget(auth=Depends(identity)):
        sessions.pop(auth[0], None)
        pending.pop(auth[0], None)
        return {"ok": True}

    @router.post("/disconnect")
    def disconnect(auth=Depends(identity)):
        row = sessions.pop(auth[0], None)
        pending.pop(auth[0], None)
        audit(auth[1], "disconnect")
        if row:
            try:
                google("https://oauth2.googleapis.com/revoke", data={"token": row[1]})
            except HTTPException:
                return {"warning": "已中斷本機連線。Google 撤銷未確認，請到 Google 帳戶檢查。"}
        return {"ok": True}

    @router.post("/search")
    def search(req: Search, auth=Depends(identity)):
        token = current(auth)
        audit(auth[1], "search")
        params = dict(q=req.query, maxResults=10)
        if req.page:
            params["pageToken"] = req.page
        result = google(BASE + "/messages", token=token, params=params)
        items = []
        for ref in result.get("messages", []):
            mid = ref["id"]
            m = google(
                BASE + "/messages/" + mid,
                token=token,
                params={"format": "metadata", "metadataHeaders": ["Subject", "From", "Date"]},
            )
            headers = {
                h["name"].lower(): h["value"] for h in m.get("payload", {}).get("headers", [])
            }
            items.append(
                dict(
                    id=mid,
                    subject=headers.get("subject", "（無主旨）"),
                    sender=headers.get("from", ""),
                    date=headers.get("date", ""),
                    unread="UNREAD" in m.get("labelIds", []),
                )
            )
        return {"items": items, "page": result.get("nextPageToken", "")}

    def read(mid, auth):
        if not re.fullmatch("[a-fA-F0-9]{1,64}", mid):
            raise HTTPException(400, "無效的信件編號")
        data = google(
            BASE + "/messages/" + mid,
            token=current(auth),
            params={"format": "full", "fields": "payload(mimeType,filename,headers,body,parts)"},
        )

        def extract(part):
            if part.get("filename") or part.get("mimeType") == "message/rfc822":
                return []
            blob = part.get("body", {}).get("data")
            typ = part.get("mimeType")
            if blob and typ in ("text/plain", "text/html"):
                raw = base64.urlsafe_b64decode(blob + "===")
                return [(typ, parse_mail(raw, part))]
            return [pair for child in part.get("parts", []) for pair in extract(child)]

        parts = extract(data["payload"])
        return "\n".join([v for k, v in parts if k == "text/plain"] or [v for _, v in parts])

    @router.post("/read")
    def body(req: dict, auth=Depends(identity)):
        audit(auth[1], "read")
        return {"body": read(str(req.get("id", "")), auth)[:60000]}

    @router.post("/ask")
    def ask(req: Ask, auth=Depends(identity)):
        from src.ingestion.chunker import count_tokens

        current(auth)
        audit(auth[1], "mail_rag" if req.rag else "mail_summary")
        texts = [read(mid, auth) for mid in dict.fromkeys(req.ids)]
        if not all(t.strip() for t in texts):
            raise HTTPException(422, "選取的信件中有無法讀取的正文。")
        with state.lock, access(auth[1], "mail") as scope:
            refs = []
            if req.rag:
                _, refs, _ = state.rag.retrieve(req.question, scope=scope)
                if not refs:
                    raise HTTPException(422, "找不到可用的知識庫依據。")
            budget = state.rag.config.max_context_tokens
            available = budget // (2 if req.rag else 1) // len(texts)
            contexts = []
            shortened = False
            for i, t in enumerate(texts, 1):
                chunk = t[:6000]
                while chunk and count_tokens(chunk) > available:
                    chunk = chunk[: len(chunk) // 2]
                shortened |= len(chunk) < len(t)
                contexts.append(
                    ContextItem(
                        i,
                        "mail",
                        "mail",
                        f"郵件 {i}",
                        "",
                        "Gmail",
                        "mail",
                        "",
                        None,
                        None,
                        chunk,
                        1.0,
                    )
                )
            left = budget - sum(count_tokens(c.content) for c in contexts)
            sources = []
            for ref in refs:
                size = count_tokens(ref.content)
                if size <= left:
                    ref.citation_id = len(contexts) + 1
                    contexts.append(ref)
                    sources.append(ref.file_name)
                    left -= size
            if req.rag and not sources:
                raise HTTPException(422, "可用篇幅不足，請減少信件。")
            current(auth)
            if scope:
                scope.check()
            answer = state.rag.generator.generate(req.question, contexts, history=None)
            current(auth)
            return dict(answer=answer, sources=sources, truncated=shortened)

    app.include_router(router)
