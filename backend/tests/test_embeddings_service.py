"""Comprehensive mocked tests for RAIHA embedding service, adapters, and usage tracking."""

from __future__ import annotations

import json
import math
import uuid
from types import SimpleNamespace

import httpx
import openai
import pytest
from google.genai import errors as genai_errors
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.core.exceptions import (
    InvalidAIRequestError,
    ProviderAuthenticationError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.ai.embeddings import (
    EMBEDDING_USAGE_TASK_TYPE,
    EmbeddingBatchResult,
    EmbeddingConfigurationError,
    EmbeddingDisabledError,
    EmbeddingModelSpec,
    EmbeddingProviderInterface,
    EmbeddingProviderNotConfiguredError,
    EmbeddingProviderRegistry,
    EmbeddingService,
    EmbeddingTaskType,
    EmbeddingUsage,
    EmbeddingValidationError,
    build_embedding_service,
)
from app.ai.embeddings.adapters import (
    GeminiEmbeddingAdapter,
    OllamaEmbeddingAdapter,
    OpenAIEmbeddingAdapter,
)
from app.core.config import Settings
from app.core.security import hash_password
from app.models.ai_usage import AIUsageLog
from app.models.user import User


class _ScriptedFakeEmbeddingProvider(EmbeddingProviderInterface):
    provider_id = "fake"
    display_name = "Fake Embedding Provider"

    def __init__(self, handler, *, configured: bool = True) -> None:
        self._handler = handler
        self._configured = configured
        self.calls: list[list[str]] = []

    def is_configured(self) -> bool:
        return self._configured

    def list_supported_models(self) -> list[EmbeddingModelSpec]:
        return [
            EmbeddingModelSpec(
                provider="fake",
                model_id="fake-embed-1536",
                display_name="Fake Embed 1536",
                default_dimensions=1536,
                min_dimensions=4,
                max_dimensions=3072,
                supports_custom_dimensions=True,
                max_batch_size=10,
                max_input_chars=500,
            ),
            EmbeddingModelSpec(
                provider="fake",
                model_id="fake-fixed-8",
                display_name="Fake Fixed 8",
                default_dimensions=8,
                supports_custom_dimensions=False,
                max_batch_size=10,
                max_input_chars=500,
            ),
        ]

    async def embed_batch(
        self,
        texts,
        *,
        model_id: str,
        dimensions: int,
        task_type: EmbeddingTaskType = EmbeddingTaskType.RETRIEVAL_DOCUMENT,
        request_id: str | None = None,
    ) -> EmbeddingBatchResult:
        text_list = list(texts)
        self.calls.append(text_list)
        return await self._handler(
            text_list,
            model_id=model_id,
            dimensions=dimensions,
            task_type=task_type,
            request_id=request_id or uuid.uuid4().hex,
        )


def _create_user(db_session: Session) -> User:
    user = User(
        full_name="Embedding Tester",
        email=f"embed-{uuid.uuid4().hex[:8]}@raiha.ai",
        hashed_password=hash_password("RaihaSecure123"),
        role="developer",
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.mark.anyio
async def test_provider_registry_selection_and_default_disabled_guard():
    registry = EmbeddingProviderRegistry()
    provider = _ScriptedFakeEmbeddingProvider(handler=None)
    registry.register(provider)

    assert registry.has("FAKE") is True
    assert registry.get("fake") is provider
    assert registry.resolve_model_spec("fake", "fake-embed-1536").default_dimensions == 1536

    with pytest.raises(EmbeddingConfigurationError):
        registry.get("nonexistent")

    with pytest.raises(EmbeddingConfigurationError):
        registry.resolve_model_spec("fake", "unknown-model")

    # Default Settings keep EMBEDDING_ENABLED=false
    default_settings = Settings(
        database_url="postgresql+psycopg://raiha:pw@localhost:5432/raiha_db",
        jwt_secret_key="x" * 40,
        _env_file=None,
    )
    assert default_settings.embedding_enabled is False
    disabled_service = build_embedding_service(default_settings)
    with pytest.raises(EmbeddingDisabledError):
        await disabled_service.embed_texts(["Hello RAIHA"])


@pytest.mark.anyio
async def test_gemini_adapter_request_config_response_and_errors():
    captured_calls: list[dict] = []

    class _FakeAsyncModels:
        async def embed_content(self, *, model, contents, config):
            captured_calls.append({"model": model, "contents": contents, "config": config})
            return SimpleNamespace(
                embeddings=[
                    SimpleNamespace(
                        values=[0.1] * 1536,
                        statistics=SimpleNamespace(token_count=4),
                    ),
                    SimpleNamespace(
                        values=[0.2] * 1536,
                        statistics=SimpleNamespace(token_count=6),
                    ),
                ],
                usage_metadata=None,
            )

    fake_client = SimpleNamespace(aio=SimpleNamespace(models=_FakeAsyncModels()))
    adapter = GeminiEmbeddingAdapter(api_key="test-key", client=fake_client)
    registry = EmbeddingProviderRegistry()
    registry.register(adapter)

    service = EmbeddingService(
        registry=registry,
        provider_id="gemini",
        model_id="gemini-embedding-001",
        dimensions=1536,
        enabled=True,
    )
    result = await service.embed_texts(
        ["doc chunk one", "doc chunk two"],
        task_type=EmbeddingTaskType.RETRIEVAL_QUERY,
    )

    assert len(result.vectors) == 2
    assert len(result.vectors[0]) == 1536
    assert result.provider == "gemini"
    assert result.model == "gemini-embedding-001"
    assert result.usage.input_tokens == 10
    assert result.usage.total_tokens == 10
    assert len(captured_calls) == 1
    assert captured_calls[0]["config"].output_dimensionality == 1536
    assert captured_calls[0]["config"].task_type == "RETRIEVAL_QUERY"

    # API error translation: 401 -> ProviderAuthenticationError (permanent)
    class _AuthFailModels:
        async def embed_content(self, *, model, contents, config):
            raise genai_errors.APIError(401, {"error": {"message": "bad key"}}, None)

    auth_adapter = GeminiEmbeddingAdapter(
        api_key="bad",
        client=SimpleNamespace(aio=SimpleNamespace(models=_AuthFailModels())),
    )
    with pytest.raises(ProviderAuthenticationError):
        await auth_adapter.embed_batch(
            ["hello"], model_id="gemini-embedding-001", dimensions=1536
        )


@pytest.mark.anyio
async def test_openai_adapter_small_large_sorting_and_errors():
    captured_requests: list[dict] = []

    class _FakeEmbeddingsResource:
        async def create(self, *, model, input, dimensions):
            captured_requests.append(
                {"model": model, "input": input, "dimensions": dimensions}
            )
            # Return out-of-order indices to confirm index sorting
            return SimpleNamespace(
                data=[
                    SimpleNamespace(index=1, embedding=[0.9] * dimensions),
                    SimpleNamespace(index=0, embedding=[0.1] * dimensions),
                ],
                usage=SimpleNamespace(prompt_tokens=12, total_tokens=12),
            )

    fake_client = SimpleNamespace(embeddings=_FakeEmbeddingsResource())
    adapter = OpenAIEmbeddingAdapter(api_key="test-key", client=fake_client)
    registry = EmbeddingProviderRegistry()
    registry.register(adapter)

    small_service = EmbeddingService(
        registry=registry,
        provider_id="openai",
        model_id="text-embedding-3-small",
        dimensions=1536,
        enabled=True,
    )
    small_res = await small_service.embed_texts(["first", "second"])
    assert small_res.vectors[0][0] == pytest.approx(0.1)
    assert small_res.vectors[1][0] == pytest.approx(0.9)
    assert len(small_res.vectors[0]) == 1536
    assert small_res.usage.input_tokens == 12

    large_service = EmbeddingService(
        registry=registry,
        provider_id="openai",
        model_id="text-embedding-3-large",
        dimensions=3072,
        enabled=True,
    )
    large_res = await large_service.embed_texts(["alpha", "beta"])
    assert len(large_res.vectors[0]) == 3072
    assert captured_requests[-1]["dimensions"] == 3072

    # Rate limit error translation -> transient ProviderRateLimitError
    class _RateFailEmbeddings:
        async def create(self, *, model, input, dimensions):
            req = httpx.Request("POST", "https://api.openai.com/v1/embeddings")
            resp = httpx.Response(429, request=req)
            raise openai.RateLimitError("slow down", response=resp, body=None)

    rate_adapter = OpenAIEmbeddingAdapter(
        api_key="test-key",
        client=SimpleNamespace(embeddings=_RateFailEmbeddings()),
    )
    with pytest.raises(ProviderRateLimitError):
        await rate_adapter.embed_batch(
            ["hello"], model_id="text-embedding-3-small", dimensions=1536
        )


@pytest.mark.anyio
async def test_ollama_adapter_response_dimension_check_and_errors():
    def _mock_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/embed"
        body = json.loads(request.content.decode("utf-8"))
        if body["model"] == "missing-model":
            return httpx.Response(404, json={"error": "model not found"})
        return httpx.Response(
            200,
            json={
                "model": body["model"],
                "embeddings": [[0.25] * 768 for _ in body["input"]],
                "prompt_eval_count": 7,
            },
        )

    transport = httpx.MockTransport(_mock_handler)
    adapter = OllamaEmbeddingAdapter(
        enabled=True,
        base_url="http://127.0.0.1:11434",
        transport=transport,
    )
    registry = EmbeddingProviderRegistry()
    registry.register(adapter)

    service = EmbeddingService(
        registry=registry,
        provider_id="ollama",
        model_id="nomic-embed-text",
        dimensions=768,
        enabled=True,
    )
    res = await service.embed_texts(["local embedding text"])
    assert len(res.vectors) == 1
    assert len(res.vectors[0]) == 768
    assert res.usage.input_tokens == 7

    # Configured dimensions 1536 vs actual returned 768 fails loudly without assuming
    mismatch_service = EmbeddingService(
        registry=registry,
        provider_id="ollama",
        model_id="nomic-embed-text",
        dimensions=1536,
        enabled=True,
    )
    with pytest.raises(EmbeddingValidationError):
        await mismatch_service.embed_texts(["dimension mismatch"])

    # Missing model -> permanent InvalidAIRequestError
    with pytest.raises(InvalidAIRequestError):
        await adapter.embed_batch(
            ["text"], model_id="missing-model", dimensions=768
        )


@pytest.mark.anyio
async def test_batch_splitting_and_input_validation():
    async def _handler(texts, *, model_id, dimensions, task_type, request_id):
        return EmbeddingBatchResult(
            vectors=[[0.5] * dimensions for _ in texts],
            provider="fake",
            model=model_id,
            dimensions=dimensions,
            usage=EmbeddingUsage(input_tokens=len(texts) * 3, total_tokens=len(texts) * 3),
            latency_ms=1.0,
            request_id=request_id,
        )

    provider = _ScriptedFakeEmbeddingProvider(_handler)
    registry = EmbeddingProviderRegistry()
    registry.register(provider)

    service = EmbeddingService(
        registry=registry,
        provider_id="fake",
        model_id="fake-embed-1536",
        dimensions=1536,
        batch_size=2,
        enabled=True,
    )
    res = await service.embed_texts(["c1", "c2", "c3", "c4", "c5"])
    assert provider.calls == [["c1", "c2"], ["c3", "c4"], ["c5"]]
    assert len(res.vectors) == 5
    assert res.usage.total_tokens == 15

    # Reject empty list, empty string, whitespace-only, oversized string
    for bad in ([], [""], ["   \n\t  "], ["a" * 501]):
        with pytest.raises(EmbeddingValidationError):
            await service.embed_texts(bad)
    assert len(provider.calls) == 3  # no extra provider calls made for invalid inputs


@pytest.mark.anyio
async def test_output_count_dimension_and_non_finite_validation():
    registry = EmbeddingProviderRegistry()

    async def _wrong_count(texts, *, model_id, dimensions, task_type, request_id):
        return EmbeddingBatchResult(
            vectors=[[0.1] * dimensions],  # 1 vector for 2 inputs
            provider="fake",
            model=model_id,
            dimensions=dimensions,
            usage=EmbeddingUsage(),
            latency_ms=1.0,
            request_id=request_id,
        )

    registry.register(_ScriptedFakeEmbeddingProvider(_wrong_count))
    svc = EmbeddingService(
        registry=registry,
        provider_id="fake",
        model_id="fake-embed-1536",
        dimensions=1536,
        max_retries=2,
        backoff_base_seconds=0.0,
        enabled=True,
    )
    with pytest.raises(EmbeddingValidationError):
        await svc.embed_texts(["one", "two"])

    async def _wrong_dims(texts, *, model_id, dimensions, task_type, request_id):
        return EmbeddingBatchResult(
            vectors=[[0.1] * 768 for _ in texts],
            provider="fake",
            model=model_id,
            dimensions=dimensions,
            usage=EmbeddingUsage(),
            latency_ms=1.0,
            request_id=request_id,
        )

    registry.register(_ScriptedFakeEmbeddingProvider(_wrong_dims))
    with pytest.raises(EmbeddingValidationError):
        await svc.embed_texts(["one"])

    for bad_val in (math.nan, math.inf, -math.inf, True):
        async def _non_finite(
            texts, *, model_id, dimensions, task_type, request_id, val=bad_val
        ):
            vec = [0.0] * dimensions
            vec[0] = val
            return EmbeddingBatchResult(
                vectors=[vec for _ in texts],
                provider="fake",
                model=model_id,
                dimensions=dimensions,
                usage=EmbeddingUsage(),
                latency_ms=1.0,
                request_id=request_id,
            )

        registry.register(_ScriptedFakeEmbeddingProvider(_non_finite))
        with pytest.raises(EmbeddingValidationError):
            await svc.embed_texts(["one"])


@pytest.mark.anyio
async def test_transient_retry_and_permanent_no_retry():
    attempts = 0

    async def _flaky_handler(texts, *, model_id, dimensions, task_type, request_id):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ProviderRateLimitError("429 retry", provider="fake", model=model_id)
        if attempts == 2:
            raise ProviderTimeoutError("timeout retry", provider="fake", model=model_id)
        return EmbeddingBatchResult(
            vectors=[[0.3] * dimensions for _ in texts],
            provider="fake",
            model=model_id,
            dimensions=dimensions,
            usage=EmbeddingUsage(),  # Unavailable usage stays None
            latency_ms=2.0,
            request_id=request_id,
        )

    flaky_provider = _ScriptedFakeEmbeddingProvider(_flaky_handler)
    registry = EmbeddingProviderRegistry()
    registry.register(flaky_provider)
    service = EmbeddingService(
        registry=registry,
        provider_id="fake",
        model_id="fake-embed-1536",
        dimensions=1536,
        max_retries=2,
        backoff_base_seconds=0.0,
        enabled=True,
    )
    res = await service.embed_texts(["retry me"])
    assert attempts == 3
    assert len(res.vectors) == 1
    assert res.usage.input_tokens is None
    assert res.usage.total_tokens is None

    # Permanent authentication failure must NOT be retried
    perm_attempts = 0

    async def _perm_handler(texts, *, model_id, dimensions, task_type, request_id):
        nonlocal perm_attempts
        perm_attempts += 1
        raise ProviderAuthenticationError("bad key", provider="fake", model=model_id)

    registry.register(_ScriptedFakeEmbeddingProvider(_perm_handler))
    with pytest.raises(ProviderAuthenticationError):
        await service.embed_texts(["do not retry"])
    assert perm_attempts == 1


@pytest.mark.anyio
async def test_missing_keys_and_configuration_validation():
    registry = EmbeddingProviderRegistry()
    registry.register(GeminiEmbeddingAdapter(api_key=None))
    registry.register(OpenAIEmbeddingAdapter(api_key=None))
    registry.register(OllamaEmbeddingAdapter(enabled=False, base_url="http://127.0.0.1:11434"))
    registry.register(_ScriptedFakeEmbeddingProvider(handler=None, configured=True))

    for provider_id, model_id, dims in (
        ("gemini", "gemini-embedding-001", 1536),
        ("openai", "text-embedding-3-small", 1536),
        ("ollama", "nomic-embed-text", 768),
    ):
        svc = EmbeddingService(
            registry=registry,
            provider_id=provider_id,
            model_id=model_id,
            dimensions=dims,
            max_retries=2,
            backoff_base_seconds=0.0,
            enabled=True,
        )
        with pytest.raises(EmbeddingProviderNotConfiguredError):
            await svc.embed_texts(["missing creds"])

    # Invalid custom dimensions on fixed model or out-of-range dimensions rejected before call
    bad_fixed = EmbeddingService(
        registry=registry,
        provider_id="fake",
        model_id="fake-fixed-8",
        dimensions=16,
        enabled=True,
    )
    with pytest.raises(EmbeddingConfigurationError):
        await bad_fixed.embed_texts(["wrong dim"])

    out_of_range = EmbeddingService(
        registry=registry,
        provider_id="fake",
        model_id="fake-embed-1536",
        dimensions=9999,
        enabled=True,
    )
    with pytest.raises(EmbeddingConfigurationError):
        await out_of_range.embed_texts(["too large"])


@pytest.mark.anyio
async def test_usage_tracking_and_partial_batch_failure(db_session: Session):
    user = _create_user(db_session)
    secret_chunk = "TOP_SECRET_DOCUMENT_CONTENT_MUST_NOT_BE_LOGGED"

    async def _success_handler(texts, *, model_id, dimensions, task_type, request_id):
        return EmbeddingBatchResult(
            vectors=[[0.4] * dimensions for _ in texts],
            provider="fake",
            model=model_id,
            dimensions=dimensions,
            usage=EmbeddingUsage(input_tokens=9, total_tokens=9),
            latency_ms=3.5,
            request_id=request_id,
        )

    registry = EmbeddingProviderRegistry()
    registry.register(_ScriptedFakeEmbeddingProvider(_success_handler))
    service = EmbeddingService(
        registry=registry,
        provider_id="fake",
        model_id="fake-embed-1536",
        dimensions=1536,
        batch_size=2,
        max_retries=1,
        backoff_base_seconds=0.0,
        enabled=True,
    )
    vec = await service.embed_text(secret_chunk, db=db_session, user_id=user.id)
    assert len(vec) == 1536

    logs = list(
        db_session.scalars(
            select(AIUsageLog).where(AIUsageLog.user_id == user.id)
        ).all()
    )
    assert len(logs) == 1
    assert logs[0].task_type == EMBEDDING_USAGE_TASK_TYPE
    assert logs[0].provider == "fake"
    assert logs[0].model == "fake-embed-1536"
    assert logs[0].input_tokens == 9
    assert logs[0].output_tokens is None
    assert logs[0].total_tokens == 9
    assert logs[0].status == "success"

    # Multi-batch partial failure: batch 1 succeeds, batch 2 fails transiently after retries
    batch_calls = 0

    async def _partial_fail(texts, *, model_id, dimensions, task_type, request_id):
        nonlocal batch_calls
        batch_calls += 1
        if batch_calls == 1:
            return EmbeddingBatchResult(
                vectors=[[0.2] * dimensions for _ in texts],
                provider="fake",
                model=model_id,
                dimensions=dimensions,
                usage=EmbeddingUsage(input_tokens=5, total_tokens=5),
                latency_ms=1.5,
                request_id=request_id,
            )
        raise ProviderUnavailableError("transient outage", provider="fake", model=model_id)

    registry.register(_ScriptedFakeEmbeddingProvider(_partial_fail))
    with pytest.raises(ProviderUnavailableError):
        await service.embed_texts(
            ["b1-item1", "b1-item2", "b2-item1"],
            db=db_session,
            user_id=user.id,
        )
    # 1 initial call for batch 1 + 1 initial call + 1 retry for batch 2 = 3 calls
    assert batch_calls == 3

    all_logs = list(
        db_session.scalars(
            select(AIUsageLog)
            .where(AIUsageLog.user_id == user.id)
            .order_by(AIUsageLog.created_at.asc())
        ).all()
    )
    assert len(all_logs) == 2
    assert all_logs[1].status == "failed"
    assert all_logs[1].error_code == "PROVIDER_UNAVAILABLE"
    assert all_logs[1].input_tokens == 5
