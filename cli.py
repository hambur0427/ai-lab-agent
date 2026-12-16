"""Command-line interface for Lab RAG (ingest, query, status)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from src.auth import AuthManager
from src.config import settings
from src.generation.generator import LabRAGService
from src.generation.prompts import format_page_span
from src.ingestion.pipeline import IngestionPipeline
from src.storage.qdrant_store import QdrantHybridStore
from src.storage.sqlite_store import SQLiteStore

app = typer.Typer(help="實驗室全地端 RAG 系統 CLI (PDF & Markdown)")
console = Console()


@app.command()
def ingest(
    data_dir: Optional[Path] = typer.Option(
        None,
        "--data-dir",
        "-d",
        help="原始 PDF / Markdown 資料夾路徑（預設讀取 data/raw）",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        "-f",
        help="強制重新解析並重建所有檔案索引",
    ),
) -> None:
    """增量掃描實驗室資料夾並更新本地向量索引。"""
    target_dir = data_dir or settings.raw_data_dir
    console.print(f"[bold cyan]開始增量同步：[/bold cyan]{target_dir}")

    pipeline = IngestionPipeline(config=settings)
    try:
        report = pipeline.run(
            raw_data_dir=target_dir,
            force_reindex=force,
            progress_callback=lambda msg: console.print(f"  {msg}"),
        )
    finally:
        pipeline.qdrant.close()

    table = Table(title="入庫結果摘要")
    table.add_column("項目", style="cyan")
    table.add_column("數量", justify="right", style="green")
    table.add_row("新增檔案", str(report.added))
    table.add_row("更新檔案", str(report.modified))
    table.add_row("刪除檔案", str(report.deleted))
    table.add_row("未變更（略過）", str(report.unchanged))
    table.add_row("新建 Parent Chunks", str(report.parent_chunks_created))
    table.add_row("新建 Child Chunks", str(report.child_chunks_created))
    table.add_row("失敗檔案", str(len(report.errors)))
    console.print(table)

    if report.errors:
        console.print("[bold red]處理失敗清單：[/bold red]")
        for path_str, err in report.errors:
            console.print(f"  - {path_str}: {err}")


@app.command()
def query(
    question: str = typer.Argument(..., help="要查詢的實驗室問題"),
    project: Optional[str] = typer.Option(None, "--project", "-p", help="限定專案子資料夾名稱"),
    doc_type: Optional[str] = typer.Option(None, "--doc-type", "-t", help="限定 pdf 或 markdown"),
    year: Optional[int] = typer.Option(None, "--year", "-y", help="限定文件年份"),
) -> None:
    """執行混合檢索、重排序並透過本地 Ollama 生成帶引用回答。"""
    service = LabRAGService(config=settings)
    try:
        filters = {
            "project": project,
            "doc_type": doc_type,
            "year": year,
        }
        with console.status("[bold green]檢索與生成中...[/bold green]"):
            result = service.ask(question, explicit_filters=filters)
    finally:
        service.qdrant.close()

    console.print(Panel(Markdown(result.answer), title="回答", border_style="green"))

    if result.contexts:
        ref_table = Table(title="引用來源")
        ref_table.add_column("#", style="bold cyan", justify="right")
        ref_table.add_column("檔案", style="white")
        ref_table.add_column("專案", style="magenta")
        ref_table.add_column("章節", style="yellow")
        ref_table.add_column("頁碼", justify="center")
        ref_table.add_column("Rerank", justify="right", style="green")

        for ctx in result.contexts:
            ref_table.add_row(
                f"[{ctx.citation_id}]",
                ctx.file_name,
                ctx.project,
                ctx.section_path,
                format_page_span(ctx.page_start, ctx.page_end),
                f"{ctx.best_score:.3f}",
            )
        console.print(ref_table)


@app.command()
def status() -> None:
    """查看目前本地索引的檔案數與區塊統計。"""
    settings.ensure_directories()
    sqlite = SQLiteStore(settings.sqlite_path)
    qdrant = QdrantHybridStore(
        qdrant_path=settings.qdrant_path,
        collection_name=settings.qdrant_collection,
        embedding_dim=settings.embedding_dim,
    )
    try:
        stats = sqlite.get_stats()
        child_count = qdrant.count_points()
        filters = sqlite.list_distinct_filters()
    finally:
        qdrant.close()

    table = Table(title="Lab RAG 本地索引狀態")
    table.add_column("指標", style="cyan")
    table.add_column("數值", style="green")
    table.add_row("已索引檔案數", str(stats["documents"]))
    table.add_row("Parent Chunks 數", str(stats["parent_chunks"]))
    table.add_row("Child Vectors 數", str(child_count))
    table.add_row("專案列表", ", ".join(filters["projects"]) or "(無)")
    table.add_row("年份列表", ", ".join(str(y) for y in filters["years"]) or "(無)")
    table.add_row("PDF 解析後端", settings.pdf_parser_backend)
    table.add_row("Ollama 模型", settings.ollama_model)
    console.print(table)


@app.command("create-user")
def create_user(
    username: str = typer.Argument(..., help="使用者帳號名稱"),
    role: str = typer.Option("user", "--role", "-r", help="角色：admin 或 user"),
) -> None:
    """建立本地系統使用者帳號（密碼透過安全隱藏輸入）。"""
    if role not in ("admin", "user"):
        console.print("[bold red]錯誤：--role 僅支援 admin 或 user[/bold red]")
        raise typer.Exit(code=1)

    password = typer.prompt("請輸入密碼（至少 6 碼）", hide_input=True, confirmation_prompt=True)
    settings.ensure_directories()
    auth = AuthManager(
        db_path=settings.sqlite_path,
        secret_key=settings.auth_secret,
        secret_file=settings.storage_dir / ".auth_secret",
        mail_domain=settings.agent_mail_domain,
    )
    try:
        agent_email = auth.create_user(username=username, password=password, role=role)  # type: ignore[arg-type]
    except ValueError as exc:
        console.print(f"[bold red]建立失敗：{exc}[/bold red]")
        raise typer.Exit(code=1)
    console.print(
        f"[bold green]已建立帳號：[/bold green]{username}（角色：{role}，AI 信箱：{agent_email}）"
    )


@app.command("list-users")
def list_users() -> None:
    """列出目前系統內所有帳號與角色狀態。"""
    settings.ensure_directories()
    auth = AuthManager(
        db_path=settings.sqlite_path,
        secret_key=settings.auth_secret,
        secret_file=settings.storage_dir / ".auth_secret",
    )
    users = auth.list_users()
    table = Table(title="Lab RAG 使用者清單")
    table.add_column("帳號", style="cyan")
    table.add_column("角色", style="magenta")
    table.add_column("狀態", style="green")
    table.add_column("最後登入時間", style="yellow")
    for u in users:
        table.add_row(
            u["username"],
            u["role"],
            "啟用" if u["is_active"] else "停用",
            u["last_login_at"] or "-",
        )
    console.print(table)


if __name__ == "__main__":
    app()
