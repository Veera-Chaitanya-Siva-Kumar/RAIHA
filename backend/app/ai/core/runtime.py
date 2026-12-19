import time
from collections import defaultdict, deque
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock

from app.ai.core.exceptions import AIRateLimitExceededError
from app.ai.core.model_policy import ModelPolicyConfig
from app.ai.core.registry import (
    ModelRegistry,
    ProviderRegistry,
    build_default_models,
)
from app.ai.core.router import ModelRouter
from app.ai.prompts.manager import PromptManager
from app.ai.providers.anthropic_provider import AnthropicProvider
from app.ai.providers.gemini_provider import GeminiProvider
from app.ai.providers.ollama_provider import OllamaProvider
from app.ai.providers.openai_provider import OpenAIProvider
from app.ai.usage.tracker import AIUsageTracker
from app.core.config import Settings, get_env_file_signature, get_settings


class InMemoryAIRateLimiter:
    """Sliding-window per-user rate limiter (swap for Redis in multi-worker prod)."""

    def __init__(self, max_requests_per_minute: int) -> None:
        self.max_requests = max_requests_per_minute
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def check(self, user_key: str) -> None:
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            bucket = self._buckets[user_key]
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                raise AIRateLimitExceededError(
                    "AI request rate limit exceeded. Please retry shortly."
                )
            bucket.append(now)


@dataclass
class AIRuntime:
    provider_registry: ProviderRegistry
    model_registry: ModelRegistry
    router: ModelRouter
    rate_limiter: InMemoryAIRateLimiter


def build_ai_runtime(settings: Settings) -> AIRuntime:
    provider_registry = ProviderRegistry()
    provider_registry.register(
        OpenAIProvider(
            api_key=settings.openai_api_key.get_secret_value()
            if settings.openai_api_key
            else None,
            timeout_seconds=settings.ai_request_timeout_seconds,
        )
    )
    provider_registry.register(
        GeminiProvider(
            api_key=settings.gemini_api_key.get_secret_value()
            if settings.gemini_api_key
            else None,
            timeout_seconds=settings.ai_request_timeout_seconds,
        )
    )
    provider_registry.register(
        AnthropicProvider(
            api_key=settings.anthropic_api_key.get_secret_value()
            if settings.anthropic_api_key
            else None,
            timeout_seconds=settings.ai_request_timeout_seconds,
        )
    )
    provider_registry.register(
        OllamaProvider(
            enabled=settings.ollama_enabled,
            base_url=settings.ollama_base_url,
            timeout_seconds=settings.ai_request_timeout_seconds,
        )
    )

    model_registry = ModelRegistry(build_default_models())
    policy = ModelPolicyConfig(
        default_provider=settings.ai_default_provider,
        default_model=settings.ai_default_model,
        enable_fallback=settings.ai_enable_fallback,
        max_transient_retries=settings.ai_max_transient_retries,
        interactive_attempt_timeout_seconds=settings.ai_interactive_attempt_timeout_seconds,
        model_cooldown_seconds=settings.ai_model_cooldown_seconds,
    )
    router = ModelRouter(
        provider_registry=provider_registry,
        model_registry=model_registry,
        policy=policy,
        prompt_manager=PromptManager(),
        usage_tracker=AIUsageTracker(),
    )
    rate_limiter = InMemoryAIRateLimiter(
        max_requests_per_minute=settings.ai_rate_limit_requests_per_minute
    )

    return AIRuntime(
        provider_registry=provider_registry,
        model_registry=model_registry,
        router=router,
        rate_limiter=rate_limiter,
    )


@lru_cache(maxsize=2)
def _get_cached_ai_runtime(_env_signature: tuple[int, int] | None) -> AIRuntime:
    return build_ai_runtime(get_settings())


def get_ai_runtime() -> AIRuntime:
    """Return cached AIRuntime synchronized with backend/.env updates."""
    return _get_cached_ai_runtime(get_env_file_signature())


get_ai_runtime.cache_clear = _get_cached_ai_runtime.cache_clear  # type: ignore[attr-defined]
get_ai_runtime.cache_info = _get_cached_ai_runtime.cache_info  # type: ignore[attr-defined]
