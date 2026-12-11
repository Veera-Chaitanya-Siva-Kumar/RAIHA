"""Registry for configured RAIHA embedding provider adapters."""

from __future__ import annotations

from app.ai.embeddings.exceptions import EmbeddingConfigurationError
from app.ai.embeddings.interfaces import (
    EmbeddingModelSpec,
    EmbeddingProviderInterface,
)


class EmbeddingProviderRegistry:
    """Manages available embedding providers independent of chat LLM routing."""

    def __init__(self) -> None:
        self._providers: dict[str, EmbeddingProviderInterface] = {}

    def register(self, provider: EmbeddingProviderInterface) -> None:
        key = provider.provider_id.strip().lower()
        if not key:
            raise EmbeddingConfigurationError("Embedding provider_id cannot be empty.")
        self._providers[key] = provider

    def get(self, provider_id: str) -> EmbeddingProviderInterface:
        key = provider_id.strip().lower()
        provider = self._providers.get(key)
        if provider is None:
            raise EmbeddingConfigurationError(
                f"Unknown embedding provider '{provider_id}'.",
                provider=provider_id,
            )
        return provider

    def has(self, provider_id: str) -> bool:
        return provider_id.strip().lower() in self._providers

    def all(self) -> list[EmbeddingProviderInterface]:
        return list(self._providers.values())

    def resolve_model_spec(
        self, provider_id: str, model_id: str
    ) -> EmbeddingModelSpec:
        provider = self.get(provider_id)
        spec = provider.get_model_spec(model_id)
        if spec is None:
            raise EmbeddingConfigurationError(
                f"Embedding model '{model_id}' is not supported by provider '{provider.provider_id}'.",
                provider=provider.provider_id,
                model=model_id,
            )
        return spec
