from abc import ABC, abstractmethod
from collections.abc import AsyncIterator

from app.ai.core.capabilities import AICapability
from app.ai.schemas.requests import AIGenerateRequest
from app.ai.schemas.responses import AIGenerateResponse, ProviderHealthItem
from app.ai.schemas.streaming import AIStreamEvent


class LLMProviderInterface(ABC):
    """Unified provider-independent contract for all RAIHA LLM adapters."""

    provider_id: str
    display_name: str
    supported_capabilities: frozenset[AICapability]

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True if credentials or local endpoint config allow execution."""

    def supports(self, capability: AICapability) -> bool:
        return capability in self.supported_capabilities

    @abstractmethod
    async def generate(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AIGenerateResponse:
        """Execute standard non-streaming generation."""

    @abstractmethod
    async def stream(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AsyncIterator[AIStreamEvent]:
        """Yield normalized SSE stream events incrementally."""

    @abstractmethod
    async def generate_structured(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AIGenerateResponse:
        """Execute structured JSON schema output where supported."""

    @abstractmethod
    async def generate_with_tools(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AIGenerateResponse:
        """Execute tool/function calling where supported."""

    @abstractmethod
    async def health_check(self) -> ProviderHealthItem:
        """Verify configuration and connectivity without leaking secrets."""
