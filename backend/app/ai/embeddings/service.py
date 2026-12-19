"""Central EmbeddingService enforcing validation, batching, retries, and usage tracking."""

from __future__ import annotations

import asyncio
import math
import time
import uuid
from collections.abc import Sequence
from functools import lru_cache

from sqlalchemy.orm import Session

from app.ai.core.exceptions import AICoreError
from app.ai.embeddings.adapters.gemini_embeddings import GeminiEmbeddingAdapter
from app.ai.embeddings.adapters.ollama_embeddings import OllamaEmbeddingAdapter
from app.ai.embeddings.adapters.openai_embeddings import OpenAIEmbeddingAdapter
from app.ai.embeddings.exceptions import (
    EmbeddingConfigurationError,
    EmbeddingDisabledError,
    EmbeddingProviderNotConfiguredError,
    EmbeddingValidationError,
    is_transient_embedding_error,
)
from app.ai.embeddings.interfaces import (
    EmbeddingBatchResult,
    EmbeddingModelSpec,
    EmbeddingTaskType,
    EmbeddingUsage,
)
from app.ai.embeddings.registry import EmbeddingProviderRegistry
from app.ai.usage.tracker import AIUsageTracker
from app.core.config import Settings, get_env_file_signature, get_settings

EMBEDDING_USAGE_TASK_TYPE = "embedding"


class EmbeddingService:
    """Provider-independent orchestrator for batch embedding generation and validation."""

    def __init__(
        self,
        *,
        registry: EmbeddingProviderRegistry,
        provider_id: str,
        model_id: str,
        dimensions: int,
        batch_size: int = 32,
        max_retries: int = 2,
        max_input_chars: int | None = None,
        enabled: bool = True,
        backoff_base_seconds: float = 0.5,
        usage_tracker: AIUsageTracker | None = None,
    ) -> None:
        self.registry = registry
        self.provider_id = provider_id.strip().lower()
        self.model_id = model_id.strip()
        self.dimensions = dimensions
        self.batch_size = batch_size
        self.max_retries = max_retries
        self.max_input_chars = max_input_chars
        self.enabled = enabled
        self.backoff_base_seconds = backoff_base_seconds
        self.usage_tracker = usage_tracker or AIUsageTracker()

    def _validate_configuration(self) -> EmbeddingModelSpec:
        if not self.enabled:
            raise EmbeddingDisabledError(
                "Embeddings are disabled (EMBEDDING_ENABLED=false).",
                provider=self.provider_id,
                model=self.model_id,
            )
        if not self.provider_id:
            raise EmbeddingConfigurationError("EMBEDDING_PROVIDER cannot be empty.")
        if not self.model_id:
            raise EmbeddingConfigurationError(
                "EMBEDDING_MODEL cannot be empty.",
                provider=self.provider_id,
            )
        if isinstance(self.dimensions, bool) or self.dimensions <= 0:
            raise EmbeddingConfigurationError(
                "EMBEDDING_DIMENSIONS must be a positive integer.",
                provider=self.provider_id,
                model=self.model_id,
            )
        if self.batch_size <= 0:
            raise EmbeddingConfigurationError(
                "EMBEDDING_BATCH_SIZE must be a positive integer.",
                provider=self.provider_id,
                model=self.model_id,
            )

        provider = self.registry.get(self.provider_id)
        if not provider.is_configured():
            raise EmbeddingProviderNotConfiguredError(
                f"Embedding provider '{self.provider_id}' is not configured.",
                provider=self.provider_id,
                model=self.model_id,
            )

        spec = self.registry.resolve_model_spec(self.provider_id, self.model_id)
        if (
            spec.allowed_dimensions is not None
            and self.dimensions not in spec.allowed_dimensions
        ):
            raise EmbeddingConfigurationError(
                f"Model '{self.model_id}' does not support {self.dimensions} dimensions.",
                provider=self.provider_id,
                model=self.model_id,
            )
        if not spec.supports_custom_dimensions and self.dimensions != spec.default_dimensions:
            raise EmbeddingConfigurationError(
                f"Model '{self.model_id}' requires fixed dimensions={spec.default_dimensions}, "
                f"got {self.dimensions}.",
                provider=self.provider_id,
                model=self.model_id,
            )
        if spec.min_dimensions is not None and self.dimensions < spec.min_dimensions:
            raise EmbeddingConfigurationError(
                f"Dimensions {self.dimensions} below minimum {spec.min_dimensions} for '{self.model_id}'.",
                provider=self.provider_id,
                model=self.model_id,
            )
        if spec.max_dimensions is not None and self.dimensions > spec.max_dimensions:
            raise EmbeddingConfigurationError(
                f"Dimensions {self.dimensions} exceed maximum {spec.max_dimensions} for '{self.model_id}'.",
                provider=self.provider_id,
                model=self.model_id,
            )
        return spec

    def _validate_inputs(
        self, texts: Sequence[str], *, max_chars: int
    ) -> list[str]:
        if isinstance(texts, (str, bytes)) or not isinstance(texts, Sequence):
            raise EmbeddingValidationError(
                "Embedding input must be a sequence of strings.",
                provider=self.provider_id,
                model=self.model_id,
            )
        if len(texts) == 0:
            raise EmbeddingValidationError(
                "At least one non-empty text string is required for embedding.",
                provider=self.provider_id,
                model=self.model_id,
            )

        validated: list[str] = []
        for idx, item in enumerate(texts):
            if not isinstance(item, str):
                raise EmbeddingValidationError(
                    f"Embedding input at index {idx} must be a string.",
                    provider=self.provider_id,
                    model=self.model_id,
                )
            if not item.strip():
                raise EmbeddingValidationError(
                    f"Embedding input at index {idx} cannot be empty or whitespace-only.",
                    provider=self.provider_id,
                    model=self.model_id,
                )
            if len(item) > max_chars:
                raise EmbeddingValidationError(
                    f"Embedding input at index {idx} exceeds max character limit ({max_chars}).",
                    provider=self.provider_id,
                    model=self.model_id,
                )
            validated.append(item)
        return validated

    def _validate_batch_vectors(
        self,
        vectors: Sequence[Sequence[float]],
        *,
        expected_count: int,
    ) -> list[list[float]]:
        if len(vectors) != expected_count:
            raise EmbeddingValidationError(
                f"Provider returned {len(vectors)} vectors for batch size {expected_count}.",
                provider=self.provider_id,
                model=self.model_id,
            )

        clean_vectors: list[list[float]] = []
        for idx, vec in enumerate(vectors):
            if len(vec) != self.dimensions:
                raise EmbeddingValidationError(
                    f"Vector at index {idx} has dimensionality {len(vec)}, "
                    f"expected {self.dimensions}.",
                    provider=self.provider_id,
                    model=self.model_id,
                )
            clean_vec: list[float] = []
            for v in vec:
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    raise EmbeddingValidationError(
                        f"Vector at index {idx} contains non-numeric entry.",
                        provider=self.provider_id,
                        model=self.model_id,
                    )
                fval = float(v)
                if not math.isfinite(fval):
                    raise EmbeddingValidationError(
                        f"Vector at index {idx} contains non-finite value.",
                        provider=self.provider_id,
                        model=self.model_id,
                    )
                clean_vec.append(fval)
            clean_vectors.append(clean_vec)
        return clean_vectors

    async def _embed_single_batch_with_retries(
        self,
        batch_texts: list[str],
        *,
        task_type: EmbeddingTaskType,
        batch_request_id: str,
    ) -> EmbeddingBatchResult:
        provider = self.registry.get(self.provider_id)
        for attempt in range(self.max_retries + 1):
            try:
                raw_result = await provider.embed_batch(
                    batch_texts,
                    model_id=self.model_id,
                    dimensions=self.dimensions,
                    task_type=task_type,
                    request_id=batch_request_id,
                )
                validated_vectors = self._validate_batch_vectors(
                    raw_result.vectors, expected_count=len(batch_texts)
                )
                return EmbeddingBatchResult(
                    vectors=validated_vectors,
                    provider=self.provider_id,
                    model=self.model_id,
                    dimensions=self.dimensions,
                    usage=raw_result.usage,
                    latency_ms=raw_result.latency_ms,
                    request_id=raw_result.request_id,
                )
            except Exception as exc:
                if is_transient_embedding_error(exc) and attempt < self.max_retries:
                    delay = self.backoff_base_seconds * (2**attempt)
                    if delay > 0:
                        await asyncio.sleep(delay)
                    continue
                raise

        raise RuntimeError("Unreachable embedding retry loop state.")  # pragma: no cover

    async def embed_texts(
        self,
        texts: Sequence[str],
        *,
        task_type: EmbeddingTaskType = EmbeddingTaskType.RETRIEVAL_DOCUMENT,
        db: Session | None = None,
        user_id: uuid.UUID | None = None,
        request_id: str | None = None,
    ) -> EmbeddingBatchResult:
        """Validate, batch-split, embed, verify vectors, and record usage telemetry."""
        spec = self._validate_configuration()
        effective_max_chars = (
            min(self.max_input_chars, spec.max_input_chars)
            if self.max_input_chars is not None
            else spec.max_input_chars
        )
        clean_texts = self._validate_inputs(texts, max_chars=effective_max_chars)

        effective_batch_size = min(self.batch_size, spec.max_batch_size)
        call_request_id = request_id or uuid.uuid4().hex
        started = time.perf_counter()

        all_vectors: list[list[float]] = []
        input_token_sum = 0
        total_token_sum = 0
        has_input_tokens = False
        has_total_tokens = False

        try:
            for batch_idx, offset in enumerate(
                range(0, len(clean_texts), effective_batch_size)
            ):
                chunk = clean_texts[offset : offset + effective_batch_size]
                batch_req_id = f"{call_request_id[:48]}-b{batch_idx}"
                batch_res = await self._embed_single_batch_with_retries(
                    chunk,
                    task_type=task_type,
                    batch_request_id=batch_req_id,
                )
                all_vectors.extend(batch_res.vectors)
                if batch_res.usage.input_tokens is not None:
                    has_input_tokens = True
                    input_token_sum += batch_res.usage.input_tokens
                if batch_res.usage.total_tokens is not None:
                    has_total_tokens = True
                    total_token_sum += batch_res.usage.total_tokens

            latency_ms = (time.perf_counter() - started) * 1000.0
            usage = EmbeddingUsage(
                input_tokens=input_token_sum if has_input_tokens else None,
                total_tokens=total_token_sum if has_total_tokens else None,
            )

            if db is not None and user_id is not None:
                self.usage_tracker.record(
                    db,
                    user_id=user_id,
                    request_id=call_request_id[:64],
                    provider=self.provider_id,
                    model=self.model_id,
                    task_type=EMBEDDING_USAGE_TASK_TYPE,
                    input_tokens=usage.input_tokens,
                    output_tokens=None,
                    total_tokens=usage.total_tokens,
                    latency_ms=latency_ms,
                    status="success",
                )

            return EmbeddingBatchResult(
                vectors=all_vectors,
                provider=self.provider_id,
                model=self.model_id,
                dimensions=self.dimensions,
                usage=usage,
                latency_ms=latency_ms,
                request_id=call_request_id,
            )

        except Exception as exc:
            latency_ms = (time.perf_counter() - started) * 1000.0
            error_code = (
                exc.error_code if isinstance(exc, AICoreError) else type(exc).__name__
            )
            if db is not None and user_id is not None:
                self.usage_tracker.record(
                    db,
                    user_id=user_id,
                    request_id=call_request_id[:64],
                    provider=self.provider_id,
                    model=self.model_id,
                    task_type=EMBEDDING_USAGE_TASK_TYPE,
                    input_tokens=input_token_sum if has_input_tokens else None,
                    output_tokens=None,
                    total_tokens=total_token_sum if has_total_tokens else None,
                    latency_ms=latency_ms,
                    status="failed",
                    error_code=error_code[:64],
                )
            raise

    async def embed_text(
        self,
        text: str,
        *,
        task_type: EmbeddingTaskType = EmbeddingTaskType.RETRIEVAL_DOCUMENT,
        db: Session | None = None,
        user_id: uuid.UUID | None = None,
        request_id: str | None = None,
    ) -> list[float]:
        result = await self.embed_texts(
            [text],
            task_type=task_type,
            db=db,
            user_id=user_id,
            request_id=request_id,
        )
        return result.vectors[0]


def build_embedding_provider_registry(settings: Settings) -> EmbeddingProviderRegistry:
    """Register Gemini, OpenAI, and optional Ollama embedding adapters."""
    registry = EmbeddingProviderRegistry()
    registry.register(
        GeminiEmbeddingAdapter(
            api_key=settings.gemini_api_key.get_secret_value()
            if settings.gemini_api_key
            else None,
            timeout_seconds=settings.embedding_request_timeout_seconds,
        )
    )
    registry.register(
        OpenAIEmbeddingAdapter(
            api_key=settings.openai_api_key.get_secret_value()
            if settings.openai_api_key
            else None,
            timeout_seconds=settings.embedding_request_timeout_seconds,
        )
    )
    registry.register(
        OllamaEmbeddingAdapter(
            enabled=settings.ollama_enabled,
            base_url=settings.ollama_base_url,
            timeout_seconds=settings.embedding_request_timeout_seconds,
        )
    )
    return registry


@lru_cache(maxsize=2)
def _get_cached_embedding_service(
    _env_signature: tuple[int, int] | None,
) -> EmbeddingService:
    active_settings = get_settings()
    active_registry = build_embedding_provider_registry(active_settings)
    return EmbeddingService(
        registry=active_registry,
        provider_id=active_settings.embedding_provider,
        model_id=active_settings.embedding_model,
        dimensions=active_settings.embedding_dimensions,
        batch_size=active_settings.embedding_batch_size,
        max_retries=active_settings.embedding_max_retries,
        enabled=active_settings.embedding_enabled,
    )


def build_embedding_service(
    settings: Settings | None = None,
    *,
    registry: EmbeddingProviderRegistry | None = None,
    usage_tracker: AIUsageTracker | None = None,
) -> EmbeddingService:
    """Construct or return cached EmbeddingService preserving EMBEDDING_ENABLED guard."""
    if settings is None and registry is None and usage_tracker is None:
        return _get_cached_embedding_service(get_env_file_signature())
    active_settings = settings or get_settings()
    active_registry = registry or build_embedding_provider_registry(active_settings)
    return EmbeddingService(
        registry=active_registry,
        provider_id=active_settings.embedding_provider,
        model_id=active_settings.embedding_model,
        dimensions=active_settings.embedding_dimensions,
        batch_size=active_settings.embedding_batch_size,
        max_retries=active_settings.embedding_max_retries,
        enabled=active_settings.embedding_enabled,
        usage_tracker=usage_tracker,
    )
