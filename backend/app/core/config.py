import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
ENV_FILE = BACKEND_DIR / ".env"


class Settings(BaseSettings):
    """Application settings loaded strictly from environment variables / .env."""

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "RAIHA — The Arcane Intelligence Core API"
    app_version: str = "0.3.0"
    environment: Literal["development", "test", "staging", "production"] = "development"
    debug: bool = False

    database_url: str = Field(..., description="Primary PostgreSQL connection URL")
    test_database_url: str | None = Field(
        default=None, description="Separate PostgreSQL URL used for automated tests"
    )

    jwt_secret_key: str = Field(..., min_length=32)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = Field(default=30, ge=5, le=1440)
    refresh_token_expire_days: int = Field(default=7, ge=1, le=90)

    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    storage_backend: Literal["local"] = "local"
    local_storage_dir: str = "./storage"
    max_upload_size_bytes: int = Field(default=26_214_400, ge=1024)
    allowed_extensions: str = (
        ".pdf,.docx,.doc,.txt,.md,.csv,.xlsx,.fig,.json,.py,.ts,.tsx,.js"
    )

    # Server-side AI Core configuration (SecretStr prevents accidental serialization/logging)
    openai_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None

    ollama_enabled: bool = False
    ollama_base_url: str = "http://127.0.0.1:11434"

    ai_default_provider: str | None = None
    ai_default_model: str | None = "gemini-3.5-flash-lite"
    ai_enable_fallback: bool = True
    ai_request_timeout_seconds: float = Field(default=60.0, ge=1.0, le=300.0)
    ai_interactive_attempt_timeout_seconds: float = Field(default=18.0, ge=2.0, le=120.0)
    ai_model_cooldown_seconds: float = Field(default=120.0, ge=0.0, le=3600.0)
    ai_max_transient_retries: int = Field(default=0, ge=0, le=3)
    ai_rate_limit_requests_per_minute: int = Field(default=60, ge=1, le=6000)

    # Document Intelligence Pipeline settings
    ingestion_max_pdf_pages: int = Field(default=500, ge=1, le=5000)
    ingestion_max_extracted_chars: int = Field(default=5_000_000, ge=1000, le=50_000_000)
    ingestion_max_chunks_per_document: int = Field(default=5000, ge=10, le=50_000)
    ingestion_chunk_size: int = Field(default=1000, ge=100, le=10_000)
    ingestion_chunk_overlap: int = Field(default=150, ge=0, le=2000)
    ingestion_job_max_attempts: int = Field(default=3, ge=1, le=10)
    ingestion_job_lease_seconds: int = Field(default=120, ge=10, le=3600)
    ingestion_worker_poll_interval_seconds: float = Field(default=2.0, ge=0.1, le=60.0)
    ingestion_embedded_worker_enabled: bool | None = None

    # Embeddings & Qdrant Vector Storage (disabled by default until explicitly enabled)
    embedding_enabled: bool = False
    embedding_provider: str = "gemini"
    embedding_model: str = "gemini-embedding-001"
    embedding_dimensions: int = Field(default=1536, ge=64, le=4096)
    embedding_batch_size: int = Field(default=32, ge=1, le=256)
    embedding_max_retries: int = Field(default=2, ge=0, le=5)
    embedding_request_timeout_seconds: float = Field(default=60.0, ge=1.0, le=300.0)

    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_test_url: str | None = None
    qdrant_api_key: SecretStr | None = None
    qdrant_collection_prefix: str = "raiha_chunks"
    qdrant_timeout_seconds: float = Field(default=15.0, ge=1.0, le=120.0)
    qdrant_compatibility_ttl_seconds: float = Field(default=60.0, ge=0.0, le=3600.0)

    # RAG Core Retrieval & Context Assembly settings
    rag_default_top_k: int = Field(default=6, ge=1, le=20)
    rag_max_retrieved_chunks: int = Field(default=12, ge=1, le=20)
    rag_max_chunks_per_document: int = Field(default=4, ge=1, le=20)
    rag_max_context_tokens: int = Field(default=4000, ge=256, le=100_000)
    rag_min_similarity_score: float | None = Field(default=None, ge=-1.0, le=1.0)
    rag_context_ordering: Literal["score_desc", "document_grouped"] = "document_grouped"

    # RAG Reranking settings (disabled by default; local cross-encoder optional/lazy)
    rag_reranking_enabled: bool = False
    rag_reranker_provider: Literal["local", "baseline"] = "local"
    rag_reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    rag_rerank_candidate_limit: int = Field(default=12, ge=1, le=20)
    rag_rerank_final_limit: int = Field(default=6, ge=1, le=20)
    rag_rerank_batch_size: int = Field(default=16, ge=1, le=64)
    rag_rerank_min_score: float | None = None

    # GitHub Intelligence — GitHub App User Authorization & Token Vault
    github_app_client_id: str | None = None
    github_app_client_secret: SecretStr | None = None
    github_app_slug: str | None = None
    github_app_callback_url: str = "http://127.0.0.1:8000/api/v1/github/oauth/callback"
    github_frontend_redirect_url: str = "http://localhost:3000/github-analysis"
    github_token_encryption_key: SecretStr | None = None
    github_api_base_url: str = "https://api.github.com"
    github_oauth_base_url: str = "https://github.com"
    github_request_timeout_seconds: float = Field(default=20.0, ge=1.0, le=120.0)
    github_oauth_state_ttl_seconds: int = Field(default=600, ge=60, le=3600)

    # GitHub Intelligence Milestone 2 — Stage 2A Synchronization & Worker
    github_sync_job_max_attempts: int = Field(default=3, ge=1, le=10)
    github_sync_lease_seconds: int = Field(default=120, ge=10, le=3600)
    github_sync_worker_poll_interval_seconds: float = Field(default=2.0, ge=0.1, le=60.0)
    github_sync_embedded_worker_enabled: bool | None = None
    github_sync_max_tree_entries: int = Field(default=10_000, ge=10, le=200_000)
    github_sync_max_tree_requests: int = Field(default=200, ge=1, le=1000)
    github_sync_http_max_retries: int = Field(default=3, ge=0, le=6)
    github_sync_http_retry_base_seconds: float = Field(default=0.4, ge=0.01, le=10.0)
    github_sync_http_retry_max_sleep_seconds: float = Field(default=8.0, ge=0.1, le=60.0)

    # GitHub Intelligence Milestone 2 — Stage 2B Source Retrieval & Secret Redaction
    github_sync_max_file_bytes: int = Field(default=262_144, ge=1024, le=2_097_152)
    github_sync_retrieve_lockfiles: bool = True
    github_sync_max_lockfile_bytes: int = Field(default=1_048_576, ge=4096, le=4_194_304)
    github_sync_retrieve_binary_assets: bool = True
    github_sync_max_binary_bytes: int = Field(default=5_242_880, ge=4096, le=26_214_400)
    github_sync_max_total_binary_bytes: int = Field(
        default=52_428_800, ge=65_536, le=268_435_456
    )
    github_sync_max_total_source_bytes: int = Field(
        default=26_214_400, ge=65_536, le=268_435_456
    )
    github_sync_max_fetch_files: int = Field(default=1000, ge=1, le=5000)
    github_sync_blob_concurrency: int = Field(default=4, ge=1, le=10)
    github_sync_secret_scanner_startup_timeout_seconds: float = Field(
        default=10.0, ge=0.5, le=60.0
    )
    github_sync_secret_scanner_timeout_seconds: float = Field(
        default=2.0, ge=0.2, le=30.0
    )
    github_sync_max_scan_line_length: int = Field(default=16_384, ge=1024, le=262_144)
    github_sync_orphan_grace_seconds: int = Field(default=3600, ge=60, le=86_400)
    github_sync_orphan_sweep_interval_seconds: int = Field(
        default=3600, ge=60, le=86_400
    )

    # GitHub Intelligence Milestone 2 — Stage 2C Source Classification
    github_sync_classifier_version: str = "2c.1.0"
    github_sync_classify_header_bytes: int = Field(default=8192, ge=512, le=65_536)
    github_sync_classify_manifest_max_bytes: int = Field(
        default=131_072, ge=4096, le=1_048_576
    )
    github_sync_classify_batch_size: int = Field(default=200, ge=10, le=1000)

    # GitHub Intelligence Milestone 3 — Stage 3C Dependency Analysis
    github_dep_analyzer_version: str = "3b.1.0"
    github_dep_max_total_dependencies: int = Field(default=10_000, ge=100, le=100_000)
    github_dep_max_total_edges: int = Field(default=30_000, ge=100, le=300_000)
    github_dep_batch_size: int = Field(default=250, ge=10, le=1000)
    github_dep_graph_default_max_nodes: int = Field(default=250, ge=10, le=1000)
    github_dep_graph_max_nodes: int = Field(default=500, ge=10, le=2000)

    # GitHub Intelligence Milestone 3 — Stage 3D OSV Vulnerability Intelligence
    github_vuln_scanner_version: str = "3d.1.0"
    osv_api_base_url: str = "https://api.osv.dev/v1"
    osv_connect_timeout_seconds: float = Field(default=5.0, ge=0.5, le=30.0)
    osv_request_timeout_seconds: float = Field(default=15.0, ge=1.0, le=120.0)
    osv_batch_size: int = Field(default=500, ge=1, le=1000)
    osv_http_max_retries: int = Field(default=3, ge=0, le=6)
    osv_http_retry_base_seconds: float = Field(default=0.5, ge=0.01, le=10.0)
    osv_http_retry_max_sleep_seconds: float = Field(default=10.0, ge=0.1, le=60.0)
    osv_detail_concurrency: int = Field(default=6, ge=1, le=20)
    osv_max_response_bytes: int = Field(default=2_097_152, ge=16_384, le=10_485_760)
    osv_cache_ttl_seconds: int = Field(default=21_600, ge=60, le=604_800)
    osv_advisory_ttl_seconds: int = Field(default=86_400, ge=60, le=2_592_000)
    github_vuln_insert_batch_size: int = Field(default=250, ge=10, le=1000)

    # GitHub Intelligence Milestone 2 — Stage 2D-2 File Content API & Rate Limiting
    github_file_content_max_bytes: int = Field(
        default=262_144, ge=1024, le=1_048_576
    )
    github_content_rate_limit_requests: int = Field(default=60, ge=1, le=10_000)
    github_content_rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)

    # Conversational Agents & Safe External Tooling
    agent_default_timezone: str = "Asia/Kolkata"
    agent_tool_timeout_seconds: float = Field(default=12.0, ge=1.0, le=60.0)
    agent_web_search_enabled: bool = True
    agent_web_search_provider: Literal["auto", "tavily", "duckduckgo", "wikipedia", "disabled"] = "auto"
    tavily_api_key: SecretStr | None = None
    agent_web_search_max_results: int = Field(default=5, ge=1, le=10)

    @field_validator("jwt_secret_key")
    @classmethod
    def reject_placeholder_secret(cls, value: str) -> str:
        if value.startswith("CHANGE_ME"):
            raise ValueError(
                "JWT_SECRET_KEY must be set to a secure random secret, not a placeholder."
            )
        return value

    @field_validator(
        "openai_api_key",
        "gemini_api_key",
        "anthropic_api_key",
        "qdrant_api_key",
        "github_app_client_secret",
        "github_token_encryption_key",
        "tavily_api_key",
        mode="before",
    )
    @classmethod
    def empty_string_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator(
        "ai_default_provider",
        "ai_default_model",
        "qdrant_test_url",
        "rag_min_similarity_score",
        "rag_rerank_min_score",
        "github_app_client_id",
        "github_app_slug",
        mode="before",
    )
    @classmethod
    def normalize_optional_str(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        return value

    @model_validator(mode="after")
    def validate_github_security_settings(self) -> "Settings":
        for label, url in (
            ("GITHUB_API_BASE_URL", self.github_api_base_url),
            ("GITHUB_OAUTH_BASE_URL", self.github_oauth_base_url),
            ("OSV_API_BASE_URL", self.osv_api_base_url),
        ):
            if not url.strip().lower().startswith("https://"):
                raise ValueError(f"{label} must use HTTPS.")

        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(self.agent_default_timezone.strip())
            self.agent_default_timezone = self.agent_default_timezone.strip()
        except ZoneInfoNotFoundError as exc:
            raise ValueError(
                f"AGENT_DEFAULT_TIMEZONE '{self.agent_default_timezone}' is not a valid IANA timezone."
            ) from exc

        if self.github_token_encryption_key is not None:
            import hashlib

            from app.github.vault import parse_encryption_keyring

            raw_vault_key = self.github_token_encryption_key.get_secret_value()
            keyring = parse_encryption_keyring(raw_vault_key)
            jwt_digest = hashlib.sha256(self.jwt_secret_key.encode("utf-8")).digest()
            jwt_bytes = self.jwt_secret_key.encode("utf-8")
            for key_bytes in keyring.values():
                if key_bytes == jwt_digest or key_bytes == jwt_bytes[:32]:
                    raise ValueError(
                        "GITHUB_TOKEN_ENCRYPTION_KEY must be distinct from JWT_SECRET_KEY."
                    )

        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def allowed_extension_set(self) -> set[str]:
        return {
            ext.strip().lower()
            for ext in self.allowed_extensions.split(",")
            if ext.strip()
        }

    @property
    def resolved_storage_path(self) -> Path:
        raw = Path(self.local_storage_dir)
        return raw if raw.is_absolute() else (BACKEND_DIR / raw).resolve()

    @property
    def should_run_embedded_worker(self) -> bool:
        """Auto-run an embedded background worker only in non-pytest development."""
        if self.ingestion_embedded_worker_enabled is not None:
            return bool(self.ingestion_embedded_worker_enabled)
        if self.environment != "development":
            return False
        if os.environ.get("PYTEST_CURRENT_TEST") or "pytest" in sys.modules:
            return False
        return True

    @property
    def should_run_embedded_github_worker(self) -> bool:
        """Auto-run an embedded GitHub sync worker only in non-pytest development."""
        if self.github_sync_embedded_worker_enabled is not None:
            return bool(self.github_sync_embedded_worker_enabled)
        if self.environment != "development":
            return False
        if os.environ.get("PYTEST_CURRENT_TEST") or "pytest" in sys.modules:
            return False
        return True


def get_env_file_signature() -> tuple[int, int] | None:
    """Return (mtime_ns, size) for backend/.env so edits invalidate cached Settings."""
    try:
        stat = ENV_FILE.stat()
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=2)
def _get_cached_settings(_env_signature: tuple[int, int] | None) -> Settings:
    return Settings(_env_file=ENV_FILE)


def get_settings() -> Settings:
    """Return cached Settings synchronized with backend/.env file updates."""
    return _get_cached_settings(get_env_file_signature())


get_settings.cache_clear = _get_cached_settings.cache_clear  # type: ignore[attr-defined]
get_settings.cache_info = _get_cached_settings.cache_info  # type: ignore[attr-defined]
