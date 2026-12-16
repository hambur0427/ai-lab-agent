"""Configuration settings for the local Lab RAG system."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Centralized configuration, overridable via environment variables or .env."""

    model_config = SettingsConfigDict(
        env_prefix="LAB_RAG_",
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    profile_store: Path | None = None
    model_planning: bool = True
    access_policy: Path | None = None

    # Paths
    raw_data_dir: Path = Field(default=PROJECT_ROOT / "data" / "raw")
    storage_dir: Path = Field(default=PROJECT_ROOT / "storage")
    qdrant_path: Path = Field(default=PROJECT_ROOT / "storage" / "qdrant")
    sqlite_path: Path = Field(default=PROJECT_ROOT / "storage" / "rag.db")
    terminology_path: Path = Field(default=PROJECT_ROOT / "terminology.yaml")

    # Parsing
    pdf_parser_backend: Literal["docling", "pymupdf4llm"] = "docling"
    docling_enable_ocr: bool = False
    supported_extensions: tuple[str, ...] = (".pdf", ".md", ".markdown")

    # Parent-Child Chunking (token targets)
    parent_chunk_tokens: int = 1200
    child_chunk_tokens: int = 350
    child_chunk_overlap: int = 50
    min_chunk_tokens: int = 30

    # Local / GB10 Embedding & Reranker Models
    embedding_backend: Literal["bge_m3", "openai_compat"] = "openai_compat"
    reranker_backend: Literal["bge_reranker", "lexical_hybrid"] = "lexical_hybrid"
    embedding_model: str = "embeddinggemma:300m"
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    embedding_dim: int = 768
    embedding_batch_size: int = 16
    embedding_max_length: int = 2048
    use_fp16: bool = True
    device: str | None = None  # None -> auto-detect CUDA / CPU

    # Qdrant
    qdrant_collection: str = "lab_chunks"

    # Retrieval & Reranking
    dense_top_k: int = 30
    sparse_top_k: int = 30
    rrf_top_k: int = 25
    rerank_top_k: int = 4
    rerank_score_threshold: float = 0.45
    max_context_tokens: int = 8000

    # Local LLM Backend (default: Open WebUI OpenAI-compatible API on GB10)
    llm_backend: Literal["ollama", "openai_compat"] = "openai_compat"
    ollama_host: str = "http://192.168.0.53:11434"
    ollama_model: str = "gemma4:e4b"
    ollama_num_ctx: int = 16384
    ollama_temperature: float = 0.1
    llm_base_url: str = "http://192.168.0.53:12000/api"
    llm_api_key: str = ""
    enable_query_rewrite: bool = True

    # Open WebUI Integration Server & Authentication / RBAC
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_key: str = ""  # Optional read-only service Bearer key (for Open WebUI Connection)
    auth_secret: str = ""  # HMAC signing secret (auto-generated in storage/.auth_secret if empty)
    token_ttl_seconds: int = 86400  # 24 hours
    init_admin_user: str = ""  # Optional bootstrap admin username on first start
    init_admin_password: str = ""  # Optional bootstrap admin password on first start
    # Gmail Integration (Mode A: OAuth 2.0 live read-only search)
    gmail_client_id: str = ""
    gmail_client_secret: str = ""
    gmail_redirect_uri: str = "http://127.0.0.1:8000/integrations/gmail/callback"
    gmail_max_results: int = 5
    # Internal AI Mail Server (local aiosmtpd) & Proactive Watcher
    agent_smtp_enabled: bool = True
    agent_smtp_host: str = "127.0.0.1"
    agent_smtp_port: int = 2525
    agent_mail_domain: str = "agent.prlab.io"
    watcher_tick_seconds: int = 60  # background loop tick (rules control actual interval)
    served_model_name: str = "lab-rag"

    def ensure_directories(self) -> None:
        """Create required local directories if they do not exist."""
        self.raw_data_dir.mkdir(parents=True, exist_ok=True)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.qdrant_path.mkdir(parents=True, exist_ok=True)
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)


settings = Settings()
