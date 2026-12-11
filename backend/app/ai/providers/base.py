from collections.abc import AsyncIterator

from app.ai.core.capabilities import AICapability
from app.ai.core.exceptions import (
    ProviderNotConfiguredError,
    UnsupportedCapabilityError,
)
from app.ai.core.interfaces import LLMProviderInterface
from app.ai.schemas.requests import AIGenerateRequest
from app.ai.schemas.responses import AIGenerateResponse, ProviderHealthItem
from app.ai.schemas.streaming import AIStreamEvent


class BaseLLMProvider(LLMProviderInterface):
    """Shared base adapter implementing capability guards and safe defaults."""

    notes: str | None = None

    def ensure_configured(self) -> None:
        if not self.is_configured():
            raise ProviderNotConfiguredError(
                f"Provider '{self.provider_id}' is not configured.",
                provider=self.provider_id,
            )

    def ensure_capability(self, capability: AICapability) -> None:
        if not self.supports(capability):
            raise UnsupportedCapabilityError(
                f"Provider '{self.provider_id}' does not support '{capability.value}'.",
                provider=self.provider_id,
            )

    async def generate(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AIGenerateResponse:
        self.ensure_capability(AICapability.TEXT_GENERATION)
        raise UnsupportedCapabilityError(
            f"Provider '{self.provider_id}' has not implemented text generation.",
            provider=self.provider_id,
            model=provider_model_id,
        )

    async def stream(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AsyncIterator[AIStreamEvent]:
        self.ensure_capability(AICapability.STREAMING)
        raise UnsupportedCapabilityError(
            f"Provider '{self.provider_id}' has not implemented streaming.",
            provider=self.provider_id,
            model=provider_model_id,
        )
        yield  # pragma: no cover

    async def generate_structured(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AIGenerateResponse:
        self.ensure_capability(AICapability.STRUCTURED_OUTPUT)
        raise UnsupportedCapabilityError(
            f"Provider '{self.provider_id}' does not support structured output.",
            provider=self.provider_id,
            model=provider_model_id,
        )

    async def generate_with_tools(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AIGenerateResponse:
        self.ensure_capability(AICapability.TOOL_CALLING)
        raise UnsupportedCapabilityError(
            f"Provider '{self.provider_id}' does not support tool calling.",
            provider=self.provider_id,
            model=provider_model_id,
        )

    async def health_check(self) -> ProviderHealthItem:
        if not self.is_configured():
            return ProviderHealthItem(
                provider=self.provider_id,
                configured=False,
                status="unconfigured",
                detail="Credentials or endpoint not configured.",
            )
        return ProviderHealthItem(
            provider=self.provider_id,
            configured=True,
            status="healthy",
            detail="Configured and ready.",
        )

    @staticmethod
    def build_messages_with_system(request: AIGenerateRequest) -> list[dict[str, str]]:
        """Combine optional top-level system_instruction and message history cleanly."""
        items: list[dict[str, str]] = []
        if request.system_instruction:
            items.append({"role": "system", "content": request.system_instruction})
        for msg in request.messages:
            items.append({"role": msg.role, "content": msg.content})
        return items
