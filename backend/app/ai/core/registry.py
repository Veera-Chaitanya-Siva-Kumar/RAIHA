from dataclasses import dataclass, field
from typing import Any

from app.ai.core.capabilities import AICapability, TaskProfile
from app.ai.core.exceptions import (
    InvalidAIRequestError,
    ModelDisabledError,
    ModelNotFoundError,
)
from app.ai.core.interfaces import LLMProviderInterface
from app.ai.schemas.responses import ModelSummary, ProviderSummary


@dataclass(frozen=True)
class ModelDefinition:
    logical_id: str
    provider: str
    provider_model_id: str
    display_name: str
    capabilities: frozenset[AICapability]
    context_window: int | None
    enabled: bool = True
    suitable_tasks: tuple[TaskProfile, ...] = (TaskProfile.DEFAULT_CHAT,)
    metadata: dict[str, Any] = field(default_factory=dict)


class ProviderRegistry:
    """Central registry for active LLM provider adapters."""

    def __init__(self) -> None:
        self._providers: dict[str, LLMProviderInterface] = {}

    def register(self, provider: LLMProviderInterface) -> None:
        self._providers[provider.provider_id.lower()] = provider

    def get(self, provider_id: str) -> LLMProviderInterface:
        key = provider_id.strip().lower()
        provider = self._providers.get(key)
        if provider is None:
            raise InvalidAIRequestError(
                f"Unknown AI provider '{provider_id}'.",
                provider=provider_id,
            )
        return provider

    def has(self, provider_id: str) -> bool:
        return provider_id.strip().lower() in self._providers

    def all(self) -> list[LLMProviderInterface]:
        return list(self._providers.values())

    def list_summaries(self) -> list[ProviderSummary]:
        summaries: list[ProviderSummary] = []
        for provider in self._providers.values():
            configured = provider.is_configured()
            summaries.append(
                ProviderSummary(
                    id=provider.provider_id,
                    display_name=provider.display_name,
                    configured=configured,
                    available=configured,
                    supported_capabilities=sorted(
                        provider.supported_capabilities, key=lambda c: c.value
                    ),
                    notes=getattr(provider, "notes", None),
                )
            )
        return summaries


class ModelRegistry:
    """Registry mapping logical RAIHA model IDs to provider-specific models and capabilities."""

    def __init__(self, models: list[ModelDefinition] | None = None) -> None:
        self._models: dict[str, ModelDefinition] = {}
        for entry in models or []:
            self.register(entry)

    def register(self, model: ModelDefinition) -> None:
        if not model.logical_id.strip() or not model.provider_model_id.strip():
            raise InvalidAIRequestError("Model logical_id and provider_model_id are required.")
        self._models[model.logical_id] = model

    def get(self, logical_id: str, *, require_enabled: bool = True) -> ModelDefinition:
        entry = self._models.get(logical_id)
        if entry is None:
            raise ModelNotFoundError(
                f"Model '{logical_id}' is not registered.",
                model=logical_id,
            )
        if require_enabled and not entry.enabled:
            raise ModelDisabledError(
                f"Model '{logical_id}' is currently disabled.",
                provider=entry.provider,
                model=logical_id,
            )
        return entry

    def find(
        self,
        *,
        provider: str | None = None,
        task_type: TaskProfile | None = None,
        required_capabilities: set[AICapability] | None = None,
        enabled_only: bool = True,
    ) -> list[ModelDefinition]:
        results: list[ModelDefinition] = []
        for entry in self._models.values():
            if enabled_only and not entry.enabled:
                continue
            if provider and entry.provider.lower() != provider.strip().lower():
                continue
            if task_type and task_type not in entry.suitable_tasks:
                continue
            if required_capabilities and not required_capabilities.issubset(entry.capabilities):
                continue
            results.append(entry)
        return results

    def list_summaries(
        self,
        provider_registry: ProviderRegistry,
        *,
        provider: str | None = None,
        task_type: TaskProfile | None = None,
        include_disabled: bool = False,
    ) -> list[ModelSummary]:
        items: list[ModelSummary] = []
        for entry in self._models.values():
            if not include_disabled and not entry.enabled:
                continue
            if provider and entry.provider.lower() != provider.strip().lower():
                continue
            if task_type and task_type not in entry.suitable_tasks:
                continue

            configured = (
                provider_registry.get(entry.provider).is_configured()
                if provider_registry.has(entry.provider)
                else False
            )
            items.append(
                ModelSummary(
                    logical_id=entry.logical_id,
                    provider=entry.provider,
                    provider_model_id=entry.provider_model_id,
                    display_name=entry.display_name,
                    capabilities=sorted(entry.capabilities, key=lambda c: c.value),
                    context_window=entry.context_window,
                    enabled=entry.enabled,
                    suitable_tasks=list(entry.suitable_tasks),
                    configured=configured,
                    metadata=dict(entry.metadata),
                )
            )
        return items


def build_default_models() -> list[ModelDefinition]:
    """Official model catalog for OpenAI, Google Gemini, Anthropic Claude, and Ollama."""
    full_caps = frozenset(
        {
            AICapability.TEXT_GENERATION,
            AICapability.STREAMING,
            AICapability.STRUCTURED_OUTPUT,
            AICapability.TOOL_CALLING,
            AICapability.SYSTEM_INSTRUCTIONS,
            AICapability.USAGE_REPORTING,
        }
    )
    reasoning_caps = frozenset(
        {
            AICapability.TEXT_GENERATION,
            AICapability.STREAMING,
            AICapability.STRUCTURED_OUTPUT,
            AICapability.SYSTEM_INSTRUCTIONS,
            AICapability.USAGE_REPORTING,
        }
    )
    anthropic_caps = frozenset(
        {
            AICapability.TEXT_GENERATION,
            AICapability.STREAMING,
            AICapability.TOOL_CALLING,
            AICapability.SYSTEM_INSTRUCTIONS,
            AICapability.USAGE_REPORTING,
        }
    )
    ollama_caps = frozenset(
        {
            AICapability.TEXT_GENERATION,
            AICapability.STREAMING,
            AICapability.SYSTEM_INSTRUCTIONS,
            AICapability.USAGE_REPORTING,
        }
    )

    return [
        ModelDefinition(
            logical_id="openai-gpt-4o-mini",
            provider="openai",
            provider_model_id="gpt-4o-mini",
            display_name="GPT-4o Mini",
            capabilities=full_caps,
            context_window=128_000,
            suitable_tasks=(
                TaskProfile.DEFAULT_CHAT,
                TaskProfile.SUMMARIZATION,
                TaskProfile.STRUCTURED_OUTPUT,
                TaskProfile.CODING,
            ),
            metadata={"tier": "fast"},
        ),
        ModelDefinition(
            logical_id="openai-gpt-4o",
            provider="openai",
            provider_model_id="gpt-4o",
            display_name="GPT-4o",
            capabilities=full_caps,
            context_window=128_000,
            suitable_tasks=(
                TaskProfile.DEFAULT_CHAT,
                TaskProfile.REASONING,
                TaskProfile.CODING,
                TaskProfile.SUMMARIZATION,
                TaskProfile.STRUCTURED_OUTPUT,
            ),
            metadata={"tier": "flagship"},
        ),
        ModelDefinition(
            logical_id="openai-o3-mini",
            provider="openai",
            provider_model_id="o3-mini",
            display_name="OpenAI o3-mini",
            capabilities=reasoning_caps,
            context_window=200_000,
            suitable_tasks=(TaskProfile.REASONING, TaskProfile.CODING),
            metadata={"tier": "reasoning"},
        ),
        ModelDefinition(
            logical_id="gemini-3.6-flash",
            provider="gemini",
            provider_model_id="gemini-3.6-flash",
            display_name="Gemini 3.6 Flash",
            capabilities=full_caps,
            context_window=1_048_576,
            suitable_tasks=(
                TaskProfile.DEFAULT_CHAT,
                TaskProfile.SUMMARIZATION,
                TaskProfile.STRUCTURED_OUTPUT,
                TaskProfile.CODING,
                TaskProfile.REASONING,
            ),
            metadata={
                "tier": "fast",
                "family": "gemini-3",
                "max_output_tokens": 65_536,
                "supports_temperature": True,
            },
        ),
        ModelDefinition(
            logical_id="gemini-4-hydrogen",
            provider="gemini",
            provider_model_id="gemini-4-hydrogen",
            display_name="Gemini 4 Hydrogen",
            capabilities=full_caps,
            context_window=1_048_576,
            suitable_tasks=(
                TaskProfile.DEFAULT_CHAT,
                TaskProfile.SUMMARIZATION,
                TaskProfile.STRUCTURED_OUTPUT,
                TaskProfile.CODING,
                TaskProfile.REASONING,
            ),
            metadata={
                "tier": "fast",
                "family": "gemini-4",
                "max_output_tokens": 65_536,
                "supports_temperature": False,
            },
        ),
        ModelDefinition(
            logical_id="gemini-3.5-flash-lite",
            provider="gemini",
            provider_model_id="gemini-3.5-flash-lite",
            display_name="Gemini 3.5 Flash Lite",
            capabilities=full_caps,
            context_window=1_048_576,
            suitable_tasks=(
                TaskProfile.DEFAULT_CHAT,
                TaskProfile.SUMMARIZATION,
                TaskProfile.STRUCTURED_OUTPUT,
                TaskProfile.CODING,
            ),
            metadata={
                "tier": "lite",
                "family": "gemini-3",
                "supports_temperature": True,
                "default_for_provider": True,
            },
        ),
        ModelDefinition(
            logical_id="gemini-3.1-flash-lite",
            provider="gemini",
            provider_model_id="gemini-3.1-flash-lite",
            display_name="Gemini 3.1 Flash Lite",
            capabilities=full_caps,
            context_window=1_048_576,
            suitable_tasks=(
                TaskProfile.DEFAULT_CHAT,
                TaskProfile.SUMMARIZATION,
                TaskProfile.STRUCTURED_OUTPUT,
                TaskProfile.CODING,
            ),
            metadata={
                "tier": "lite",
                "family": "gemini-3",
                "supports_temperature": True,
            },
        ),
        ModelDefinition(
            logical_id="gemini-3.8-flash",
            provider="gemini",
            provider_model_id="gemini-3.8-flash",
            display_name="Gemini 3.8 Flash",
            capabilities=full_caps,
            context_window=1_048_576,
            suitable_tasks=(
                TaskProfile.DEFAULT_CHAT,
                TaskProfile.SUMMARIZATION,
                TaskProfile.STRUCTURED_OUTPUT,
                TaskProfile.CODING,
                TaskProfile.REASONING,
            ),
            metadata={
                "tier": "fast",
                "family": "gemini-3",
                "max_output_tokens": 65_536,
                "supports_temperature": True,
            },
        ),
        ModelDefinition(
            logical_id="gemini-2.5-flash",
            provider="gemini",
            provider_model_id="gemini-2.5-flash",
            display_name="Gemini 2.5 Flash",
            capabilities=full_caps,
            context_window=1_048_576,
            suitable_tasks=(
                TaskProfile.DEFAULT_CHAT,
                TaskProfile.SUMMARIZATION,
                TaskProfile.STRUCTURED_OUTPUT,
                TaskProfile.CODING,
            ),
            metadata={"tier": "fast", "deprecated": True},
        ),
        ModelDefinition(
            logical_id="gemini-2.5-pro",
            provider="gemini",
            provider_model_id="gemini-2.5-pro",
            display_name="Gemini 2.5 Pro",
            capabilities=full_caps,
            context_window=1_048_576,
            suitable_tasks=(
                TaskProfile.REASONING,
                TaskProfile.CODING,
                TaskProfile.STRUCTURED_OUTPUT,
                TaskProfile.DEFAULT_CHAT,
            ),
            metadata={"tier": "flagship", "deprecated": True},
        ),
        ModelDefinition(
            logical_id="claude-sonnet-4",
            provider="anthropic",
            provider_model_id="claude-sonnet-4-20250514",
            display_name="Claude Sonnet 4",
            capabilities=anthropic_caps,
            context_window=200_000,
            suitable_tasks=(
                TaskProfile.DEFAULT_CHAT,
                TaskProfile.REASONING,
                TaskProfile.CODING,
                TaskProfile.SUMMARIZATION,
            ),
            metadata={"tier": "flagship"},
        ),
        ModelDefinition(
            logical_id="claude-3-5-haiku",
            provider="anthropic",
            provider_model_id="claude-3-5-haiku-20241022",
            display_name="Claude 3.5 Haiku",
            capabilities=anthropic_caps,
            context_window=200_000,
            suitable_tasks=(
                TaskProfile.DEFAULT_CHAT,
                TaskProfile.SUMMARIZATION,
            ),
            metadata={"tier": "fast"},
        ),
        ModelDefinition(
            logical_id="ollama-llama3.2",
            provider="ollama",
            provider_model_id="llama3.2",
            display_name="Llama 3.2 (Local Ollama)",
            capabilities=ollama_caps,
            context_window=131_072,
            suitable_tasks=(
                TaskProfile.DEFAULT_CHAT,
                TaskProfile.SUMMARIZATION,
            ),
            metadata={"deployment": "local"},
        ),
        ModelDefinition(
            logical_id="ollama-qwen2.5-coder",
            provider="ollama",
            provider_model_id="qwen2.5-coder",
            display_name="Qwen 2.5 Coder (Local Ollama)",
            capabilities=ollama_caps,
            context_window=32_768,
            suitable_tasks=(
                TaskProfile.CODING,
                TaskProfile.REASONING,
            ),
            metadata={"deployment": "local"},
        ),
    ]
