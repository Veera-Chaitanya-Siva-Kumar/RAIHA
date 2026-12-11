"""Provider-independent contracts and data models for RAIHA embeddings."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum


class EmbeddingTaskType(str, Enum):
    """Semantic intent hint passed to providers that support task-tuned embeddings."""

    RETRIEVAL_DOCUMENT = "retrieval_document"
    RETRIEVAL_QUERY = "retrieval_query"
    SEMANTIC_SIMILARITY = "semantic_similarity"


@dataclass(frozen=True)
class EmbeddingModelSpec:
    """Declarative specification for a supported embedding model."""

    provider: str
    model_id: str
    display_name: str
    default_dimensions: int
    min_dimensions: int | None = None
    max_dimensions: int | None = None
    allowed_dimensions: tuple[int, ...] | None = None
    supports_custom_dimensions: bool = False
    max_batch_size: int = 100
    max_input_chars: int = 32_000


@dataclass(frozen=True)
class EmbeddingUsage:
    """Normalized token usage reported by an embedding provider (None when unavailable)."""

    input_tokens: int | None = None
    total_tokens: int | None = None


@dataclass(frozen=True)
class EmbeddingBatchResult:
    """Normalized embedding output returned by an adapter or EmbeddingService."""

    vectors: list[list[float]]
    provider: str
    model: str
    dimensions: int
    usage: EmbeddingUsage
    latency_ms: float
    request_id: str


class EmbeddingProviderInterface(ABC):
    """Common contract implemented by all RAIHA embedding provider adapters."""

    provider_id: str
    display_name: str

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True if credentials or endpoint configuration allow embedding requests."""

    @abstractmethod
    def list_supported_models(self) -> list[EmbeddingModelSpec]:
        """Return model specifications registered by this adapter."""

    def supports_model(self, model_id: str) -> bool:
        return self.get_model_spec(model_id) is not None

    def get_model_spec(self, model_id: str) -> EmbeddingModelSpec | None:
        normalized = model_id.strip()
        for spec in self.list_supported_models():
            if spec.model_id == normalized:
                return spec
        return None

    @abstractmethod
    async def embed_batch(
        self,
        texts: Sequence[str],
        *,
        model_id: str,
        dimensions: int,
        task_type: EmbeddingTaskType = EmbeddingTaskType.RETRIEVAL_DOCUMENT,
        request_id: str | None = None,
    ) -> EmbeddingBatchResult:
        """Generate vector embeddings for an ordered non-empty sequence of texts."""

    async def embed_text(
        self,
        text: str,
        *,
        model_id: str,
        dimensions: int,
        task_type: EmbeddingTaskType = EmbeddingTaskType.RETRIEVAL_DOCUMENT,
        request_id: str | None = None,
    ) -> list[float]:
        """Convenience wrapper to embed a single text string."""
        result = await self.embed_batch(
            [text],
            model_id=model_id,
            dimensions=dimensions,
            task_type=task_type,
            request_id=request_id,
        )
        return result.vectors[0]
