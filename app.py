"""Authenticated Streamlit web UI for the local Lab RAG system (with RBAC)."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import streamlit as st

from src.auth import AuthManager
from src.config import settings
from src.generation.generator import LabRAGService, build_generator
from src.generation.prompts import format_page_span
from src.ingestion.embedder import build_embedder
from src.ingestion.pipeline import IngestionPipeline
from src.retrieval.reranker import build_reranker
from src.storage.qdrant_store import QdrantHybridStore
from src.storage.sqlite_store import SQLiteStore

_SAFE_SEGMENT_RE = re.compile(r"[^A-Za-z0-9_\-\u4e00-\u9fff\.]+")

st.set_page_config(
    page_title="實驗室本地 RAG 助理",
    page_icon="🔬",
    layout="wide",
)


@st.cache_resource
def load_shared_components():
    """Share one embedded Qdrant instance, AuthManager, and GPU models."""
    settings.ensure_directories()
    sqlite_store = SQLiteStore(settings.sqlite_path)
    auth_manager = AuthManager(
        db_path=settings.sqlite_path,
        secret_key=settings.auth_secret,
        secret_file=settings.storage_dir / ".auth_secret",
        token_ttl_seconds=settings.token_ttl_seconds,
    )
    if settings.init_admin_user and settings.init_admin_password:
        auth_manager.ensure_initial_admin(
            username=settings.init_admin_user,
            password=settings.init_admin_password,
        )
    qdrant_store = QdrantHybridStore(
        qdrant_path=settings.qdrant_path,
        collection_name=settings.qdrant_collection,
        embedding_dim=settings.embedding_dim,
    )
    embedder = build_embedder(settings)
    reranker = build_reranker(settings)
    return sqlite_store, auth_manager, qdrant_store, embedder, reranker


sqlite_store, auth_manager, qdrant_store, embedder, reranker = load_shared_components()


def _sanitize_segment(raw: str, fallback: str) -> str:
    cleaned = _SAFE_SEGMENT_RE.sub("_", raw.strip()).strip("._")
    if not cleaned or cleaned in (".", ".."):
        return fallback
    return cleaned


def render_login_page() -> None:
    """Render login form when user is not authenticated."""
    st.title("🔐 實驗室知識庫 RAG 系統登入")

    if not auth_manager.has_any_user():
        st.warning(
            "系統尚未建立任何帳號。請先於終端機執行：\n\n"
            "`python cli.py create-user admin --role admin`\n\n"
            "建立管理者帳號後再重新整理頁面。"
        )
        return

    with st.form("login_form", clear_on_submit=False):
        username = st.text_input("帳號")
        password = st.text_input("密碼", type="password")
        submitted = st.form_submit_button("登入", use_container_width=True)

    if submitted:
        user = auth_manager.authenticate(username, password)
        if user is None:
            st.error("帳號或密碼錯誤，或此帳號已停用。")
        else:
            st.session_state["auth_user"] = {
                "username": user.username,
                "role": user.role,
            }
            st.rerun()


# Enforce login before rendering any knowledge-base functionality
current_user = st.session_state.get("auth_user")
if not current_user:
    render_login_page()
    st.stop()

is_admin = current_user["role"] == "admin"

# Sidebar: User Info, Admin Controls, and Retrieval Filters
with st.sidebar:
    st.title("🔬 實驗室知識庫")
    role_badge = "管理者 (admin)" if is_admin else "一般使用者 (user)"
    st.info(f"登入帳號：`{current_user['username']}`\n\n權限：{role_badge}")
    if st.button("🚪 登出", use_container_width=True):
        st.session_state.pop("auth_user", None)
        st.session_state.pop("messages", None)
        st.rerun()

    stats = sqlite_store.get_stats()
    child_count = qdrant_store.count_points()
    col1, col2 = st.columns(2)
    col1.metric("文件數", stats["documents"])
    col2.metric("索引區塊", child_count)

    # Admin-only section: Upload, Ingest, and User Management
    if is_admin:
        st.divider()
        st.subheader("🛠️ 管理者知識庫維護")

        with st.expander("📤 上傳檔案並立即 Embedding"):
            upload_project = st.text_input("專案資料夾名稱", value="lab_guides")
            uploaded_file = st.file_uploader(
                "選擇 PDF 或 Markdown 檔案",
                type=["pdf", "md", "markdown"],
            )
            if st.button("上傳並入庫", use_container_width=True, disabled=uploaded_file is None):
                assert uploaded_file is not None
                orig = Path(uploaded_file.name)
                safe_proj = _sanitize_segment(upload_project, "general")
                safe_stem = _sanitize_segment(orig.stem, f"doc_{uuid.uuid4().hex[:8]}")
                dest_dir = settings.raw_data_dir / safe_proj
                dest_dir.mkdir(parents=True, exist_ok=True)
                dest_path = dest_dir / f"{safe_stem}{orig.suffix.lower()}"
                dest_path.write_bytes(uploaded_file.getvalue())

                pipeline = IngestionPipeline(
                    config=settings,
                    sqlite_store=sqlite_store,
                    qdrant_store=qdrant_store,
                    embedder=embedder,
                )
                with st.spinner("正在解析與執行 bge-m3 Embedding..."):
                    report = pipeline.run(force_reindex=False)
                st.success(
                    f"已入庫 `{safe_proj}/{dest_path.name}`"
                    f"（新增 {report.added}、更新 {report.modified}）。"
                )
                st.rerun()

        if st.button("🔄 增量同步整個資料夾", use_container_width=True):
            pipeline = IngestionPipeline(
                config=settings,
                sqlite_store=sqlite_store,
                qdrant_store=qdrant_store,
                embedder=embedder,
            )
            log_box = st.empty()
            logs: list[str] = []

            def on_progress(msg: str) -> None:
                logs.append(msg)
                log_box.code("\n".join(logs[-8:]))

            with st.spinner("正在掃描、解析並更新索引..."):
                report = pipeline.run(progress_callback=on_progress)

            st.success(
                f"同步完成！新增 {report.added}、更新 {report.modified}、"
                f"刪除 {report.deleted}、略過 {report.unchanged}。"
            )
            if report.errors:
                st.error(f"有 {len(report.errors)} 份檔案處理失敗。")
                for fpath, err in report.errors:
                    st.write(f"- `{fpath}`: {err}")
            st.rerun()

        with st.expander("👥 使用者帳號管理"):
            with st.form("create_user_form", clear_on_submit=True):
                new_u = st.text_input("新帳號名稱")
                new_p = st.text_input("初始密碼（至少 6 碼）", type="password")
                new_r = st.selectbox("角色", ["user", "admin"])
                if st.form_submit_button("建立帳號", use_container_width=True):
                    try:
                        auth_manager.create_user(new_u, new_p, role=new_r)  # type: ignore[arg-type]
                        st.success(f"已建立 `{new_u}`（{new_r}）")
                    except ValueError as exc:
                        st.error(str(exc))

            st.caption("現有帳號列表：")
            for u in auth_manager.list_users():
                status_txt = "啟用" if u["is_active"] else "停用"
                st.write(f"- `{u['username']}` ({u['role']}) — {status_txt}")

    st.divider()
    st.subheader("檢索篩選條件")
    avail = sqlite_store.list_distinct_filters()

    selected_project = st.selectbox("專案", ["全部"] + avail["projects"])
    selected_doc_type = st.selectbox("文件類型", ["全部"] + avail["doc_types"])
    selected_year = st.selectbox("年份", ["全部"] + [str(y) for y in avail["years"]])

    retrieve_only_mode = st.checkbox(
        "僅檢索原文（不呼叫 LLM 生成）",
        value=False,
        help="勾選後直接顯示向量檢索 + Rerank 命中的原始段落與分數",
    )

    threshold = st.slider(
        "Rerank 信心閾值",
        min_value=0.0,
        max_value=0.9,
        value=float(settings.rerank_score_threshold),
        step=0.05,
        help="分數低於此閾值時將觸發防幻覺拒答",
    )

    if st.button("🗑️ 清除對話紀錄", use_container_width=True):
        st.session_state["messages"] = []
        st.rerun()

# Main Chat Interface
st.header("實驗室文獻與筆記 RAG 查詢")

if "messages" not in st.session_state:
    st.session_state["messages"] = []

for msg in st.session_state["messages"]:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])
        if msg.get("contexts"):
            with st.expander(f"查看 {len(msg['contexts'])} 筆引用來源原文"):
                for ctx in msg["contexts"]:
                    pages = format_page_span(ctx["page_start"], ctx["page_end"])
                    st.markdown(
                        f"**[{ctx['citation_id']}] `{ctx['file_name']}`** "
                        f"（專案：`{ctx['project']}`｜章節：`{ctx['section_path']}`｜"
                        f"頁碼：{pages}｜分數：`{ctx['best_score']:.3f}`）"
                    )
                    st.markdown(ctx["content"])
                    st.divider()

if prompt := st.chat_input("請輸入要查詢的實驗室內容（例如：如何申請 GPU Server 帳號？）"):
    st.session_state["messages"].append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    explicit_filters = {}
    if selected_project != "全部":
        explicit_filters["project"] = selected_project
    if selected_doc_type != "全部":
        explicit_filters["doc_type"] = selected_doc_type
    if selected_year != "全部":
        explicit_filters["year"] = int(selected_year)

    runtime_config = settings.model_copy(update={"rerank_score_threshold": threshold})
    rag_service = LabRAGService(
        config=runtime_config,
        sqlite_store=sqlite_store,
        qdrant_store=qdrant_store,
        embedder=embedder,
        reranker=reranker,
        generator=build_generator(runtime_config),
    )

    with st.chat_message("assistant"):
        if retrieve_only_mode:
            with st.spinner("正在執行混合檢索與重排序..."):
                analysis, contexts, refusal = rag_service.retrieve(
                    prompt, explicit_filters=explicit_filters
                )
            if refusal:
                full_answer = refusal
                st.markdown(full_answer)
            else:
                full_answer = f"共檢索到 **{len(contexts)}** 筆高相關段落（僅檢索模式，未呼叫 LLM）。"
                st.markdown(full_answer)
        else:
            with st.spinner("正在執行混合檢索與重排序..."):
                analysis, contexts, token_stream, _ = rag_service.ask_stream(
                    prompt, explicit_filters=explicit_filters
                )
            if analysis.matched_terms or analysis.filters:
                info_parts = []
                if analysis.matched_terms:
                    info_parts.append(f"術語擴展：{', '.join(analysis.matched_terms)}")
                if analysis.filters:
                    info_parts.append(f"篩選條件：{analysis.filters}")
                st.caption(" ｜ ".join(info_parts))
            full_answer = st.write_stream(token_stream)

        serialized_contexts = []
        if contexts:
            with st.expander(
                f"查看 {len(contexts)} 筆引用來源原文",
                expanded=retrieve_only_mode,
            ):
                for ctx in contexts:
                    pages = format_page_span(ctx.page_start, ctx.page_end)
                    st.markdown(
                        f"**[{ctx.citation_id}] `{ctx.file_name}`** "
                        f"（專案：`{ctx.project}`｜章節：`{ctx.section_path}`｜"
                        f"頁碼：{pages}｜分數：`{ctx.best_score:.3f}`）"
                    )
                    st.markdown(ctx.content)
                    st.divider()
                    serialized_contexts.append(
                        {
                            "citation_id": ctx.citation_id,
                            "file_name": ctx.file_name,
                            "project": ctx.project,
                            "section_path": ctx.section_path,
                            "page_start": ctx.page_start,
                            "page_end": ctx.page_end,
                            "best_score": ctx.best_score,
                            "content": ctx.content,
                        }
                    )

    st.session_state["messages"].append(
        {
            "role": "assistant",
            "content": full_answer,
            "contexts": serialized_contexts,
        }
    )
