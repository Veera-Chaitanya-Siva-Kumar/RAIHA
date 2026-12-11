"""Google Gemini embedding adapter using the official google-genai SDK."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Sequence

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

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

_TASK_TYPE_MAP: dict[EmbeddingTaskType, str] = {
    EmbeddingTaskType.RETRIEVAL_DOCUMENT: "RETRIEVAL_DOCUMENT",
    EmbeddingTaskType.RETRIEVAL_QUERY: "RETRIEVAL_QUERY",
    EmbeddingTaskType.SEMANTIC_SIMILARITY: "SEMANTIC_SIMILARITY",
}

_GEMINI_EMBEDDING_MODELS: tuple[EmbeddingModelSpec, ...] = (
    EmbeddingModelSpec(
        provider="gemini",
        model_id="gemini-embedding-001",
        display_name="Gemini Embedding 001",
        default_dimensions=1536,
        min_dimensions=128,
        max_dimensions=3072,
        supports_custom_dimensions=True,
        max_batch_size=100,
        max_input_chars=32_000,
    ),
)


class GeminiEmbeddingAdapter(EmbeddingProviderInterface):
    """Google Gemini Developer API embedding adapter (default: gemini-embedding-001)."""

    provider_id = "gemini"
    display_name = "Google Gemini"

    def __init__(
        self,
        *,
        api_key: str | None,
        timeout_seconds: float = 60.0,
        client: genai.Client | None = None,
    ) -> None:
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._client = (
            client
            if client is not None
            else (genai.Client(api_key=api_key) if api_key else None)
        )

    def is_configured(self) -> bool:
        return bool(self._client is not None and (self._api_key or self._client))

    def list_supported_models(self) -> list[EmbeddingModelSpec]:
        return list(_GEMINI_EMBEDDING_MODELS)

    def _get_client(self) -> genai.Client:
        if not self.is_configured() or self._client is None:
            raise EmbeddingProviderNotConfiguredError(
                "Embedding provider 'gemini' requires GEMINI_API_KEY.",
                provider=self.provider_id,
            )
        return self._client

    def _translate_error(self, exc: Exception, model_id: str) -> Exception:
        if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
            return ProviderTimeoutError(
                "Gemini embedding request timed out.",
                provider=self.provider_id,
                model=model_id,
            )
        if isinstance(exc, genai_errors.APIError):
            code = getattr(exc, "code", None)
            if code in (401, 403):
                return ProviderAuthenticationError(
                    "Gemini authentication failed. Verify server credentials.",
                    provider=self.provider_id,
                    model=model_id,
                )
            if code == 429:
                return ProviderRateLimitError(
                    "Gemini embedding rate limit reached.",
                    provider=self.provider_id,
                    model=model_id,
                )
            if code in (400, 404, 422):
                return InvalidAIRequestError(
                    f"Gemini rejected the embedding request (status {code}).",
                    provider=self.provider_id,
                    model=model_id,
                )
            return ProviderUnavailableError(
                f"Gemini embedding service unavailable (status {code or 'unknown'}).",
                provider=self.provider_id,
                model=model_id,
            )
        if isinstance(exc, OSError):
            return ProviderUnavailableError(
                "Network error communicating with Gemini embedding service.",
                provider=self.provider_id,
                model=model_id,
            )
        return ProviderUnavailableError(
            "Unexpected Gemini embedding provider failure.",
            provider=self.provider_id,
            model=model_id,
        )

    @staticmethod
    def _extract_usage(response: types.EmbedContentResponse) -> EmbeddingUsage:
        usage_meta = getattr(response, "usage_metadata", None)
        prompt_tokens = getattr(usage_meta, "prompt_token_count", None)
        total_tokens = getattr(usage_meta, "total_token_count", None)

        if prompt_tokens is None:
            stats_tokens: list[int] = []
            for item in getattr(response, "embeddings", None) or []:
                stats = getattr(item, "statistics", None)
                tok = getattr(stats, "token_count", None)
                if isinstance(tok, (int, float)) and tok >= 0:
                    stats_tokens.append(int(tok))
            if stats_tokens:
                prompt_tokens = sum(stats_tokens)
                if total_tokens is None:
                    total_tokens = prompt_tokens

        return EmbeddingUsage(
            input_tokens=int(prompt_tokens) if prompt_tokens is not None else None,
            total_tokens=int(total_tokens) if total_tokens is not None else None,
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
        client = self._get_client()
        req_id = request_id or uuid.uuid4().hex
        started = time.perf_counter()

        config = types.EmbedContentConfig(
            output_dimensionality=dimensions,
            task_type=_TASK_TYPE_MAP.get(task_type, "RETRIEVAL_DOCUMENT"),
            http_options=types.HttpOptions(timeout=max(1000, int(self._timeout * 1000))),
        )

        try:
            response = await asyncio.wait_for(
                client.aio.models.embed_content(
                    model=model_id,
                    contents=list(texts),
                    config=config,
                ),
                timeout=self._timeout,
            )
        except Exception as exc:
            raise self._translate_error(exc, model_id) from exc

        raw_embeddings = getattr(response, "embeddings", None)
        if not raw_embeddings:
            raise EmbeddingValidationError(
                "Gemini returned an empty embeddings response.",
                provider=self.provider_id,
                model=model_id,
            )

        vectors: list[list[float]] = []
        for item in raw_embeddings:
            values = getattr(item, "values", None)
            if values is None:
                raise EmbeddingValidationError(
                    "Gemini embedding item is missing vector values.",
                    provider=self.provider_id,
                    model=model_id,
                )
            vectors.append(list(values))

        latency_ms = (time.perf_counter() - started) * 1000.0
        return EmbeddingBatchResult(
            vectors=vectors,
            provider=self.provider_id,
            model=model_id,
            dimensions=dimensions,
            usage=self._extract_usage(response),
            latency_ms=latency_ms,
            request_id=req_id,
        )
