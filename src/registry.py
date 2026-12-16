"""Local Agent directory and Stalwart mailbox lifecycle."""

import hashlib, json, os, re, secrets, sqlite3, subprocess, time, threading
from pathlib import Path
from contextlib import closing
from fastapi import Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from typing import Literal

DIR = Path(os.getenv("LOCALAPPDATA", Path.home())) / "LabRAG" / "registry"
LOCK = threading.Lock()


def provision(op, name):
    try:
        result = subprocess.run(
            [
                "ssh",
                "-T",
                "-F",
                "none",
                "-o",
                "BatchMode=yes",
                "-o",
                "IdentitiesOnly=yes",
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                "UserKnownHostsFile=" + (DIR / "known_hosts").as_posix(),
                "-i",
                str(DIR / "provision"),
                "lab-registry@192.168.10.175",
                "provision",
            ],
            input=f"{op} {name}\n",
            capture_output=True,
            text=True,
            timeout=35,
        )
        data = json.loads(result.stdout)
        if data.get("error") == "conflict":
            raise HTTPException(409, "信箱已存在，未修改既有信箱。")
        if result.returncode or data.get("error") or (op == "issue" and not data.get("api_key")):
            raise ValueError()
        return data
    except (ValueError, OSError, subprocess.TimeoutExpired):
        raise HTTPException(503, "郵件主機未完成操作。請確認連線後重試。") from None


class Profile(BaseModel):
    description: str = Field(min_length=1, max_length=240)
    capabilities: list[str] = Field(max_length=32)


class Create(Profile):
    name: str = Field(pattern=r"^[a-z][a-z0-9-]{1,39}-agent$")


class Pulse(BaseModel):
    busy: bool = False


def connect():
    DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DIR / "agents.db", timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.executescript("""
    CREATE TABLE IF NOT EXISTS agents(name TEXT PRIMARY KEY,description TEXT,caps TEXT,state TEXT,
    token TEXT UNIQUE,last REAL,busy INTEGER DEFAULT 0,external INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS events(at REAL,actor TEXT,agent TEXT,action TEXT);
    """)
    return db


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def card(r):
    age = time.time() - (r["last"] or 0)
    status = r["state"]
    if status == "enabled":
        status = (
            "offline"
            if age > 180
            else "unhealthy"
            if age > 60
            else "busy"
            if r["busy"]
            else "online"
        )
    return dict(
        name=r["name"],
        description=r["description"],
        capabilities=json.loads(r["caps"]),
        email=r["name"] + "@lab.internal",
        status=status,
        last=r["last"],
        external=bool(r["external"]),
        has_token=bool(r["token"]),
    )


def install_registry(app, require_admin):
    def local(request: Request, admin=Depends(require_admin)):
        if request.client.host not in ("127.0.0.1", "::1") or admin.auth_method != "token":
            raise HTTPException(403, "請在主機使用 http://127.0.0.1:8000 管理 Agent。")
        return admin.username

    def caller(request: Request):
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        with closing(connect()) as db:
            r = db.execute(
                "SELECT * FROM agents WHERE token=? AND state='enabled'", (digest(token),)
            ).fetchone()
        if not r:
            raise HTTPException(401, "無效或已停用的 Agent Token")
        return r["name"], digest(token)

    @app.get("/v1/admin/agents")
    def listing(actor=Depends(local)):
        with closing(connect()) as db:
            return [card(r) for r in db.execute("SELECT * FROM agents ORDER BY name")]

    @app.get("/v1/agents")
    def discover(capability: str = "", status: str = "", who=Depends(caller)):
        items = listing(who[0])
        return [
            i
            for i in items
            if i["status"] in ("online", "busy", "offline", "unhealthy")
            and (not capability or capability in i["capabilities"])
            and (not status or status == i["status"])
        ]

    @app.post("/v1/agents/heartbeat")
    def heartbeat(p: Pulse, who=Depends(caller)):
        with closing(connect()) as db:
            changed = db.execute(
                "UPDATE agents SET last=?, busy=? WHERE name=? AND token=? AND state='enabled'",
                (time.time(), p.busy, *who),
            )
            if not changed.rowcount:
                raise HTTPException(401)
        return {"ok": True}

    def fields(p):
        if not p.description.strip() or any(
            not re.fullmatch("[a-z0-9._-]{1,64}", c) for c in p.capabilities
        ):
            raise HTTPException(422, "能力限小寫英文、數字、點、底線與連字號。")
        return p.description.strip(), json.dumps(sorted(set(p.capabilities)))

    def event(db, actor, name, action):
        db.execute("INSERT INTO events VALUES (?,?,?,?)", (time.time(), actor, name, action))

    def action(db, actor, name, op, response):
        response.headers["Cache-Control"] = "no-store"
        row = db.execute("SELECT * FROM agents WHERE name=?", (name,)).fetchone()
        if not row:
            raise HTTPException(404)
        if row["external"] and op != "token":
            raise HTTPException(409, "外部管理信箱不允許變更。")
        if op == "token" and row["state"] != "enabled":
            raise HTTPException(409, "請先啟用")
        event(db, actor, name, op + "-requested")
        data = {}
        if op != "token":
            db.execute(
                "UPDATE agents SET state='pending',token=NULL,last=NULL WHERE name=?", (name,)
            )
            try:
                data = provision(op, name)
            except HTTPException as e:
                db.execute(
                    "UPDATE agents SET state=? WHERE name=?",
                    ("conflict" if e.status_code == 409 else "failed", name),
                )
                event(db, actor, name, "failed")
                raise
        if op == "disable":
            db.execute("UPDATE agents SET state='disabled' WHERE name=?", (name,))
            event(db, actor, name, op)
            return {"ok": True}
        token = "lab_" + secrets.token_urlsafe(32)
        db.execute(
            "UPDATE agents SET state='enabled',token=?,last=NULL,busy=0 WHERE name=?",
            (digest(token), name),
        )
        event(db, actor, name, op)
        return {"name": name, "token": token, "mail_key": data.get("api_key")}

    @app.post("/v1/admin/agents")
    def create(p: Create, response: Response, actor=Depends(local)):
        with LOCK, closing(connect()) as db:
            try:
                db.execute(
                    "INSERT INTO agents(name,description,caps,state) VALUES(?,?,?,'pending')",
                    (p.name, *fields(p)),
                )
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Agent 已登錄")
            return action(db, actor, p.name, "issue", response)

    @app.put("/v1/admin/agents/{name}")
    def edit(name: str, p: Profile, actor=Depends(local)):
        with LOCK, closing(connect()) as db:
            if not db.execute(
                "UPDATE agents SET description=?,caps=? WHERE name=?", (*fields(p), name)
            ).rowcount:
                raise HTTPException(404)
            event(db, actor, name, "edit")
        return {"ok": True}

    @app.post("/v1/admin/agents/{name}/{op}")
    def change(
        name: str,
        op: Literal["issue", "disable", "token"],
        response: Response,
        actor=Depends(local),
    ):
        with LOCK, closing(connect()) as db:
            return action(db, actor, name, op, response)
