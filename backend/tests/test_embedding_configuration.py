"""Regression tests for embedding configuration loading, precedence, and 503 handling."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import app.core.config as config_module
from app.ai.core.runtime import get_ai_runtime
from app.ai.embeddings import (
    EmbeddingDisabledError,
    EmbeddingProviderNotConfiguredError,
    build_embedding_service,
)
from app.ai.rag import RAGService, build_rag_service
from app.ai.search import build_semantic_search_service
from app.ai.vector_store import QdrantVectorStore
from app.core.config import Settings, get_settings
from tests.conftest import register_and_login

_BASE_JWT = "test_only_jwt_secret_key_that_is_at_least_32_chars"
_BASE_DB = "postgresql+psycopg://raiha:pw@localhost:5432/raiha_db"


def _write_env(path: Path, lines: list[str]) -> None:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_embedding_enabled_true_and_false_loaded_from_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    for var in (
        "EMBEDDING_ENABLED",
        "EMBEDDING_PROVIDER",
        "EMBEDDING_MODEL",
        "EMBEDDING_DIMENSIONS",
    ):
        monkeypatch.delenv(var, raising=False)

    env_path = tmp_path / ".env"
    monkeypatch.setattr(config_module, "ENV_FILE", env_path)
    get_settings.cache_clear()
    get_ai_runtime.cache_clear()

    _write_env(
        env_path,
        [
            f"DATABASE_URL={_BASE_DB}",
            f"JWT_SECRET_KEY={_BASE_JWT}",
            "EMBEDDING_ENABLED=false",
            "EMBEDDING_PROVIDER=gemini",
            "EMBEDDING_MODEL=gemini-embedding-001",
            "EMBEDDING_DIMENSIONS=1536",
        ],
    )
    disabled = get_settings()
    assert disabled.embedding_enabled is False

    # Updating the .env file must invalidate cached Settings automatically
    _write_env(
        env_path,
        [
            f"DATABASE_URL={_BASE_DB}",
            f"JWT_SECRET_KEY={_BASE_JWT}",
            "EMBEDDING_ENABLED=true",
            "EMBEDDING_PROVIDER=gemini",
            "EMBEDDING_MODEL=gemini-embedding-001",
            "EMBEDDING_DIMENSIONS=1536",
        ],
    )
    stat_before = os.stat(env_path)
    os.utime(env_path, ns=(stat_before.st_atime_ns, stat_before.st_mtime_ns + 5_000_000))

    enabled = get_settings()
    assert enabled.embedding_enabled is True
    assert enabled.embedding_provider == "gemini"
    assert enabled.embedding_model == "gemini-embedding-001"
    assert enabled.embedding_dimensions == 1536

    get_settings.cache_clear()
    get_ai_runtime.cache_clear()


def test_environment_variable_overrides_env_file_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    env_path = tmp_path / ".env"
    _write_env(
        env_path,
        [
            f"DATABASE_URL={_BASE_DB}",
            f"JWT_SECRET_KEY={_BASE_JWT}",
            "EMBEDDING_ENABLED=true",
        ],
    )
    monkeypatch.setattr(config_module, "ENV_FILE", env_path)
    monkeypatch.setenv("EMBEDDING_ENABLED", "false")
    get_settings.cache_clear()

    settings = get_settings()
    assert settings.embedding_enabled is False

    monkeypatch.setenv("EMBEDDING_ENABLED", "true")
    get_settings.cache_clear()
    assert get_settings().embedding_enabled is True

    get_settings.cache_clear()


def test_settings_load_independently_of_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    other_cwd = tmp_path / "elsewhere"
    other_cwd.mkdir()
    monkeypatch.delenv("EMBEDDING_ENABLED", raising=False)
    monkeypatch.chdir(other_cwd)
    get_settings.cache_clear()

    settings = get_settings()
    assert config_module.ENV_FILE == config_module.BACKEND_DIR / ".env"
    assert settings.embedding_provider == "gemini"
    assert settings.embedding_dimensions == 1536
    get_settings.cache_clear()


@pytest.mark.anyio
async def test_services_share_effective_settings_for_enabled_and_disabled_states():
    disabled_settings = Settings(
        database_url=_BASE_DB,
        jwt_secret_key=_BASE_JWT,
        embedding_enabled=False,
        _env_file=None,
    )
    disabled_emb = build_embedding_service(disabled_settings)
    disabled_rag = build_rag_service(settings=disabled_settings)
    disabled_search = build_semantic_search_service(settings=disabled_settings)

    assert disabled_emb.enabled is False
    assert disabled_rag.retriever.search_service.embedding_service.enabled is False
    assert disabled_search.embedding_service.enabled is False

    with pytest.raises(EmbeddingDisabledError, match="EMBEDDING_ENABLED=false"):
        await disabled_emb.embed_texts(["test"])

    enabled_settings = Settings(
        database_url=_BASE_DB,
        jwt_secret_key=_BASE_JWT,
        embedding_enabled=True,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimensions=1536,
        gemini_api_key="dummy-non-secret-test-value",
        _env_file=None,
    )
    enabled_emb = build_embedding_service(enabled_settings)
    assert enabled_emb.enabled is True
    assert enabled_emb.provider_id == "gemini"
    assert enabled_emb.model_id == "gemini-embedding-001"
    assert enabled_emb.dimensions == 1536
    assert enabled_emb.registry.get("gemini").is_configured() is True


@pytest.mark.anyio
async def test_enabled_embeddings_without_api_key_raise_safe_provider_error():
    no_key_settings = Settings(
        database_url=_BASE_DB,
        jwt_secret_key=_BASE_JWT,
        embedding_enabled=True,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimensions=1536,
        gemini_api_key=None,
        _env_file=None,
    )
    service = build_embedding_service(no_key_settings)
    with pytest.raises(
        EmbeddingProviderNotConfiguredError,
        match="Embedding provider 'gemini' is not configured.",
    ):
        await service.embed_texts(["test query"])


def test_rag_endpoint_handles_disabled_missing_key_and_qdrant_failure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    auth = register_and_login(
        client, full_name="Config Tester", email="cfg_tester@example.com"
    )
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    base = get_settings()

    # 1. Disabled embeddings -> 503 with explicit message
    disabled_settings = Settings(
        database_url=base.database_url,
        test_database_url=base.test_database_url,
        jwt_secret_key=base.jwt_secret_key,
        embedding_enabled=False,
        _env_file=None,
    )
    monkeypatch.setattr(
        "app.api.v1.rag.build_rag_service",
        lambda runtime=None: build_rag_service(runtime=runtime, settings=disabled_settings),
    )
    r_disabled = client.post(
        "/api/v1/ai/rag/answer",
        json={"question": "What does the policy state?"},
        headers=headers,
    )
    assert r_disabled.status_code == 503
    assert "EMBEDDING_ENABLED=false" in r_disabled.json()["detail"]

    # 2. Enabled embeddings with missing API key -> 503 safe error (no secrets)
    missing_key_settings = Settings(
        database_url=base.database_url,
        test_database_url=base.test_database_url,
        jwt_secret_key=base.jwt_secret_key,
        embedding_enabled=True,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimensions=1536,
        gemini_api_key=None,
        _env_file=None,
    )
    monkeypatch.setattr(
        "app.api.v1.rag.build_rag_service",
        lambda runtime=None: build_rag_service(
            runtime=runtime, settings=missing_key_settings
        ),
    )
    r_nokey = client.post(
        "/api/v1/ai/rag/answer",
        json={"question": "What does the policy state?"},
        headers=headers,
    )
    assert r_nokey.status_code == 503
    assert "Embedding provider 'gemini' is not configured." in r_nokey.json()["detail"]

    # 3. Qdrant connection failure -> 503 safe error without leaking internal URLs
    class _FailingQdrantClient:
        def get_collection(self, **_kwargs):
            raise OSError("connection refused")

        def query_points(self, **_kwargs):
            raise OSError("connection refused")

    enabled_with_fake_embed = Settings(
        database_url=base.database_url,
        test_database_url=base.test_database_url,
        jwt_secret_key=base.jwt_secret_key,
        embedding_enabled=True,
        embedding_provider="gemini",
        embedding_model="gemini-embedding-001",
        embedding_dimensions=1536,
        gemini_api_key="dummy-key",
        _env_file=None,
    )
    failing_store = QdrantVectorStore(
        url="http://127.0.0.1:6335",
        client=_FailingQdrantClient(),  # type: ignore[arg-type]
    )

    class _FakeEmbedService:
        enabled = True
        provider_id = "gemini"
        model_id = "gemini-embedding-001"
        dimensions = 1536

        def _validate_configuration(self):
            return None

        async def embed_texts(self, *_args, **_kwargs):
            return SimpleNamespace(vectors=[[0.1] * 1536])

    from app.ai.rag.retriever import SemanticRetriever
    from app.ai.search import SemanticSearchService

    search_svc = SemanticSearchService(
        embedding_service=_FakeEmbedService(),  # type: ignore[arg-type]
        vector_store=failing_store,
        settings=enabled_with_fake_embed,
    )
    monkeypatch.setattr(
        "app.api.v1.rag.build_rag_service",
        lambda runtime=None: RAGService(
            runtime=runtime,
            settings=enabled_with_fake_embed,
            retriever=SemanticRetriever(
                search_service=search_svc, settings=enabled_with_fake_embed
            ),
        ),
    )
    r_qdrant = client.post(
        "/api/v1/ai/rag/answer",
        json={"question": "What does the policy state?"},
        headers=headers,
    )
    assert r_qdrant.status_code == 503
    detail = r_qdrant.json()["detail"]
    assert "Vector store" in detail or "Qdrant" in detail
    assert "6335" not in detail
    assert "dummy-key" not in detail
