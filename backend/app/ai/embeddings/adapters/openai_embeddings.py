"""OpenAI embedding adapter using the official AsyncOpenAI SDK."""

from __future__ import annotations

import time
import uuid
from collections.abc import Sequence

import openai
from openai import AsyncOpenAI

from app.ai.core.exceptions import (
    InvalidAIRequestError,
    ProviderAuthenticationError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.ai.embeddings.exceptions import (
    EmbeddingProviderNotConfiguredError,
    EmbeddingValidationError,
)
from app.ai.embeddings.interfaces import (
    EmbeddingBatchResult,
    EmbeddingModelSpec,
    EmbeddingProviderInterface,
    EmbeddingTaskType,
    EmbeddingUsage,
)

_OPENAI_EMBEDDING_MODELS: tuple[EmbeddingModelSpec, ...] = (
    EmbeddingModelSpec(
        provider="openai",
        model_id="text-embedding-3-small",
        display_name="OpenAI Text Embedding 3 Small",
        default_dimensions=1536,
        min_dimensions=128,
        max_dimensions=1536,
        supports_custom_dimensions=True,
        max_batch_size=2048,
        max_input_chars=32_000,
    ),
    EmbeddingModelSpec(
        provider="openai",
        model_id="text-embedding-3-large",
        display_name="OpenAI Text Embedding 3 Large",
        default_dimensions=3072,
        min_dimensions=256,
        max_dimensions=3072,
        supports_custom_dimensions=True,
        max_batch_size=2048,
        max_input_chars=32_000,
    ),
)


class OpenAIEmbeddingAdapter(EmbeddingProviderInterface):
    """Official OpenAI SDK embedding adapter."""

    provider_id = "openai"
    display_name = "OpenAI"

    def __init__(
        self,
        *,
        api_key: str | None,
        timeout_seconds: float = 60.0,
        client: AsyncOpenAI | None = None,
    ) -> None:
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._client = (
            client
            if client is not None
            else (
                AsyncOpenAI(api_key=api_key, timeout=timeout_seconds, max_retries=0)
                if api_key
                else None
            )
        )

    def is_configured(self) -> bool:
        return bool(self._client is not None and (self._api_key or self._client))

    def list_supported_models(self) -> list[EmbeddingModelSpec]:
        return list(_OPENAI_EMBEDDING_MODELS)

    def _get_client(self) -> AsyncOpenAI:
        if not self.is_configured() or self._client is None:
            raise EmbeddingProviderNotConfiguredError(
                "Embedding provider 'openai' requires OPENAI_API_KEY.",
                provider=self.provider_id,
            )
        return self._client

    def _translate_error(self, exc: Exception, model_id: str) -> Exception:
        if isinstance(exc, openai.AuthenticationError):
            return ProviderAuthenticationError(
                "OpenAI authentication failed. Verify server credentials.",
                provider=self.provider_id,
                model=model_id,
            )
        if isinstance(exc, openai.RateLimitError):
            return ProviderRateLimitError(
                "OpenAI embedding rate limit reached.",
                provider=self.provider_id,
                model=model_id,
            )
        if isinstance(exc, openai.APITimeoutError):
            return ProviderTimeoutError(
                "OpenAI embedding request timed out.",
                provider=self.provider_id,
                model=model_id,
            )
        if isinstance(
            exc,
            (openai.BadRequestError, openai.NotFoundError, openai.UnprocessableEntityError),
        ):
            return InvalidAIRequestError(
                f"OpenAI rejected the embedding request (status {getattr(exc, 'status_code', 400)}).",
                provider=self.provider_id,
                model=model_id,
            )
        if isinstance(exc, (openai.APIConnectionError, openai.APIStatusError, OSError)):
            return ProviderUnavailableError(
                "OpenAI embedding service is temporarily unavailable.",
                provider=self.provider_id,
                model=model_id,
            )
        return ProviderUnavailableError(
            "Unexpected OpenAI embedding provider failure.",
            provider=self.provider_id,
            model=model_id,
        )

    async def embed_batch(
        self,
        texts: Sequence[str],
        *,
        model_id: str,
        dimensions: int,
        task_type: EmbeddingTaskType = EmbeddingTaskType.RETRIEVAL_DOCUMENT,
        request_id: str | None = None,
    ) -> EmbeddingBatchResult:
        del task_type  # OpenAI embeddings API does not take a task_type parameter
        client = self._get_client()
        req_id = request_id or uuid.uuid4().hex
        started = time.perf_counter()

        try:
            response = await client.embeddings.create(
                model=model_id,
                input=list(texts),
                dimensions=dimensions,
            )
        except Exception as exc:
            raise self._translate_error(exc, model_id) from exc

        data = getattr(response, "data", None)
        if not data:
            raise EmbeddingValidationError(
                "OpenAI returned an empty embeddings response.",
                provider=self.provider_id,
                model=model_id,
            )

        ordered = sorted(data, key=lambda item: item.index)
        vectors = [list(item.embedding) for item in ordered]

        usage_obj = getattr(response, "usage", None)
        prompt_tokens = getattr(usage_obj, "prompt_tokens", None)
        total_tokens = getattr(usage_obj, "total_tokens", None)

        latency_ms = (time.perf_counter() - started) * 1000.0
        return EmbeddingBatchResult(
            vectors=vectors,
            provider=self.provider_id,
            model=model_id,
            dimensions=dimensions,
            usage=EmbeddingUsage(
                input_tokens=int(prompt_tokens) if prompt_tokens is not None else None,
                total_tokens=int(total_tokens) if total_tokens is not None else None,
            ),
            latency_ms=latency_ms,
            request_id=req_id,
        )
