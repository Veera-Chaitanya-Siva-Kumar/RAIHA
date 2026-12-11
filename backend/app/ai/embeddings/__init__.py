"""Provider-independent embedding interfaces, registry, adapters, and service."""

from app.ai.embeddings.exceptions import (
    EmbeddingConfigurationError,
    EmbeddingDisabledError,
    EmbeddingError,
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
from app.ai.embeddings.registry import EmbeddingProviderRegistry
from app.ai.embeddings.service import (
    EMBEDDING_USAGE_TASK_TYPE,
    EmbeddingService,
    build_embedding_provider_registry,
    build_embedding_service,
)

__all__ = [
    "EMBEDDING_USAGE_TASK_TYPE",
    "EmbeddingBatchResult",
    "EmbeddingConfigurationError",
    "EmbeddingDisabledError",
    "EmbeddingError",
    "EmbeddingModelSpec",
    "EmbeddingProviderInterface",
    "EmbeddingProviderNotConfiguredError",
    "EmbeddingProviderRegistry",
    "EmbeddingService",
    "EmbeddingTaskType",
    "EmbeddingUsage",
    "EmbeddingValidationError",
    "build_embedding_provider_registry",
    "build_embedding_service",
]
