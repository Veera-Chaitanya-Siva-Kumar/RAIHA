"""Optional local Ollama embedding adapter using HTTPX /api/embed."""

from __future__ import annotations

import time
import uuid
from collections.abc import Sequence

import httpx

from app.ai.core.exceptions import (
    InvalidAIRequestError,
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

_OLLAMA_KNOWN_MODELS: dict[str, EmbeddingModelSpec] = {
    "nomic-embed-text": EmbeddingModelSpec(
        provider="ollama",
        model_id="nomic-embed-text",
        display_name="Ollama nomic-embed-text",
        default_dimensions=768,
        min_dimensions=64,
        max_dimensions=8192,
        supports_custom_dimensions=True,
        max_batch_size=64,
        max_input_chars=32_000,
    ),
    "mxbai-embed-large": EmbeddingModelSpec(
        provider="ollama",
        model_id="mxbai-embed-large",
        display_name="Ollama mxbai-embed-large",
        default_dimensions=1024,
        min_dimensions=64,
        max_dimensions=8192,
        supports_custom_dimensions=True,
        max_batch_size=64,
        max_input_chars=32_000,
    ),
}


class OllamaEmbeddingAdapter(EmbeddingProviderInterface):
    """Optional local Ollama REST embedding adapter (/api/embed)."""

    provider_id = "ollama"
    display_name = "Ollama (Local)"

    def __init__(
        self,
        *,
        enabled: bool,
        base_url: str,
        timeout_seconds: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._enabled = enabled
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._transport = transport

    def is_configured(self) -> bool:
        return bool(self._enabled and self._base_url)

    def list_supported_models(self) -> list[EmbeddingModelSpec]:
        return list(_OLLAMA_KNOWN_MODELS.values())

    def get_model_spec(self, model_id: str) -> EmbeddingModelSpec | None:
        normalized = model_id.strip()
        if not normalized:
            return None
        if normalized in _OLLAMA_KNOWN_MODELS:
            return _OLLAMA_KNOWN_MODELS[normalized]
        # Allow arbitrary locally pulled Ollama embedding models while enforcing runtime dimension validation
        return EmbeddingModelSpec(
            provider=self.provider_id,
            model_id=normalized,
            display_name=f"Ollama ({normalized})",
            default_dimensions=768,
            min_dimensions=64,
            max_dimensions=8192,
            supports_custom_dimensions=True,
            max_batch_size=64,
            max_input_chars=32_000,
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
        del task_type  # Ollama /api/embed does not accept task_type hints
        if not self.is_configured():
            raise EmbeddingProviderNotConfiguredError(
                "Ollama embeddings are disabled or OLLAMA_BASE_URL is unset.",
                provider=self.provider_id,
                model=model_id,
            )

        req_id = request_id or uuid.uuid4().hex
        started = time.perf_counter()

        client_kwargs: dict[str, object] = {"timeout": self._timeout}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        try:
            async with httpx.AsyncClient(**client_kwargs) as client:  # type: ignore[arg-type]
                response = await client.post(
                    f"{self._base_url}/api/embed",
                    json={"model": model_id, "input": list(texts)},
                )
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(
                "Ollama embedding request timed out.",
                provider=self.provider_id,
                model=model_id,
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(
                "Unable to connect to local Ollama embedding endpoint.",
                provider=self.provider_id,
                model=model_id,
            ) from exc

        if response.status_code in (400, 404, 422):
            raise InvalidAIRequestError(
                f"Ollama rejected the embedding request (status {response.status_code}).",
                provider=self.provider_id,
                model=model_id,
            )
        if response.status_code == 429:
            raise ProviderRateLimitError(
                "Ollama embedding rate limit reached.",
                provider=self.provider_id,
                model=model_id,
            )
        if response.status_code >= 500:
            raise ProviderUnavailableError(
                f"Ollama server error (status {response.status_code}).",
                provider=self.provider_id,
                model=model_id,
            )
        if response.status_code >= 400:
            raise InvalidAIRequestError(
                f"Ollama returned error status {response.status_code}.",
                provider=self.provider_id,
                model=model_id,
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise EmbeddingValidationError(
                "Ollama returned malformed JSON payload.",
                provider=self.provider_id,
                model=model_id,
            ) from exc

        raw_vectors = payload.get("embeddings")
        if not isinstance(raw_vectors, list) or not raw_vectors:
            raise EmbeddingValidationError(
                "Ollama response did not contain a valid 'embeddings' list.",
                provider=self.provider_id,
                model=model_id,
            )

        vectors: list[list[float]] = []
        for item in raw_vectors:
            if not isinstance(item, list):
                raise EmbeddingValidationError(
                    "Ollama embedding vector entry must be a list.",
                    provider=self.provider_id,
                    model=model_id,
                )
            vectors.append(item)

        prompt_eval_count = payload.get("prompt_eval_count")
        input_tokens = (
            int(prompt_eval_count)
            if isinstance(prompt_eval_count, int) and not isinstance(prompt_eval_count, bool)
            else None
        )

        latency_ms = (time.perf_counter() - started) * 1000.0
        return EmbeddingBatchResult(
            vectors=vectors,
            provider=self.provider_id,
            model=model_id,
            dimensions=dimensions,
            usage=EmbeddingUsage(
                input_tokens=input_tokens,
                total_tokens=input_tokens,
            ),
            latency_ms=latency_ms,
            request_id=req_id,
        )
