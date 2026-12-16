"""Admin-only knowledge registry, document releases and per-login grants."""

import hashlib
import json
import os
import tempfile
from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from src.access_policy import Scope


class Change(BaseModel):
    revision: str
    kind: Literal["grant", "project", "release"]
    key: str = Field(min_length=1, max_length=180)
    projects: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list, max_length=24)
    version: str = Field(default="", max_length=64)
    start: date | None = None
    end: date | None = None
    active: bool = True
    digest: str = ""


def write_atomic(path, data):
    path = Path(path)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, mode="w", encoding="utf8"
    ) as f:
        tmp = Path(f.name)
        try:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        except Exception:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def install(app, state, settings, require_admin):
    def snapshot():
        users = ["token:" + u["username"] for u in state.auth.list_users()]
        users.append("service_key:openwebui-service")
        docs = [
            {k: row[k] for k in ("doc_id", "file_name", "file_hash", "project")}
            for row in state.rag.sqlite.get_all_documents().values()
        ]
        raw = (
            settings.access_policy.read_bytes()
            if settings.access_policy
            else b'{"grants":{}}'
        )
        policy = json.loads(raw)
        projects = sorted(
            set(policy.get("catalog", {}))
            | {d["project"] for d in docs}
            | {p for grants in policy["grants"].values() for p in grants}
        )
        return dict(
            enabled=bool(settings.access_policy),
            users=users,
            docs=docs,
            projects=projects,
            revision=hashlib.sha256(raw).hexdigest(),
            policy=policy,
        )

    @app.get("/v1/admin/governance")
    def read_registry(admin=Depends(require_admin)):
        with state.lock:
            return snapshot()

    @app.put("/v1/admin/governance")
    def update(change: Change, admin=Depends(require_admin)):
        if not settings.access_policy:
            raise HTTPException(409, "請先設定 LAB_RAG_ACCESS_POLICY")
        with state.lock:
            current = snapshot()
            if change.revision != current["revision"]:
                raise HTTPException(409, "設定已變更，請重新載入。")
            data, key = current["policy"], change.key
            if change.kind == "grant":
                if key not in current["users"] or set(change.projects) - set(
                    current["projects"]
                ):
                    raise HTTPException(422, "未知帳號或知識庫")
                data["grants"][key] = sorted(set(change.projects))
            elif change.kind == "project":
                if (
                    key in (".", "..")
                    or len(key) > 64
                    or not all(c.isalnum() or c in "-_" for c in key)
                ):
                    raise HTTPException(422, "名稱限中英文、數字、底線或連字號")
                data.setdefault("catalog", {})[key] = dict(
                    active=change.active,
                    keywords=list(
                        dict.fromkeys(w.strip() for w in change.keywords if w.strip())
                    ),
                )
            else:
                doc = next((d for d in current["docs"] if d["doc_id"] == key), None)
                if not doc or doc["file_hash"] != change.digest:
                    raise HTTPException(409, "文件已變更，請重新載入。")
                if not change.version.strip() or (
                    change.start and change.end and change.end < change.start
                ):
                    raise HTTPException(422, "請確認版本與日期順序")
                releases = data.setdefault("releases", {})
                if key in releases:
                    data.setdefault("history", {}).setdefault(key, []).append(
                        releases[key]
                    )
                releases[key] = change.model_dump(
                    mode="json", include={"version", "digest", "start", "end", "active"}
                )
            event = Scope(settings.access_policy, admin, "admin")
            event.log(
                "change_requested",
                kind=change.kind,
                target=hashlib.sha256(key.encode()).hexdigest(),
            )
            event.check()
            write_atomic(settings.access_policy, data)
            event.log(
                "saved",
                new_revision=hashlib.sha256(
                    settings.access_policy.read_bytes()
                ).hexdigest(),
            )
            return snapshot()

    import subprocess
    import sys
    import threading

    run_lock = threading.Lock()

    @app.get("/v1/admin/evaluation")
    def results(admin=Depends(require_admin)):
        saved = {}
        for mode in ("fixture", "gb10"):
            for file in (
                settings.storage_dir / f"evaluation-{mode}.json",
                Path(__file__).resolve().parents[1]
                / "docs"
                / f"evaluation-{mode}.json",
            ):
                if file.is_file():
                    saved[mode] = json.loads(file.read_bytes())
                    break
        return saved

    @app.post("/v1/admin/evaluation")
    def evaluate(
        mode: Literal["fixture", "gb10"] = "fixture", admin=Depends(require_admin)
    ):
        if not run_lock.acquire(blocking=False):
            raise HTTPException(409, "已有評估執行中。")
        try:
            args = [sys.executable, "-B", "-X", "utf8", "-m", "src.evaluate"]
            if mode == "gb10":
                args.append("--live")
            process = subprocess.run(
                args,
                cwd=Path(__file__).resolve().parents[1],
                capture_output=True,
                timeout=300,
            )
            if process.returncode:
                raise HTTPException(
                    503, "評估未完成。請確認模型與 Python 依賴，或由主機執行評估命令。"
                )
            report = json.loads(process.stdout.splitlines()[-1])
            write_atomic(settings.storage_dir / f"evaluation-{mode}.json", report)
            return report
        except subprocess.TimeoutExpired:
            raise HTTPException(504, "評估超過五分鐘，已停止。")
        finally:
            run_lock.release()
