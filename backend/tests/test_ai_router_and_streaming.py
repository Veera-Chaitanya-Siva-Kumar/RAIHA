import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import select

from app.ai.core.capabilities import AICapability, TaskProfile
from app.ai.core.exceptions import (
    InvalidAIRequestError,
    ProviderAuthenticationError,
    ProviderUnavailableError,
)
from app.ai.core.model_policy import ModelPolicyConfig
from app.ai.core.registry import (
    ModelDefinition,
    ModelRegistry,
    ProviderRegistry,
)
from app.ai.core.router import ModelRouter
from app.ai.providers.base import BaseLLMProvider
from app.ai.schemas.requests import AIGenerateRequest, AIMessage
from app.ai.schemas.responses import AIGenerateResponse, AIUsageMetrics
from app.ai.schemas.streaming import AIStreamEvent
from app.models.ai_usage import AIUsageLog
from tests.conftest import register_and_login


class FakeMockProvider(BaseLLMProvider):
    def __init__(
        self,
        provider_id: str,
        *,
        configured: bool = True,
        capabilities: frozenset[AICapability] | None = None,
        behavior: str = "ok",
        fail_times: int = 0,
        omit_usage: bool = False,
    ) -> None:
        self.provider_id = provider_id
        self.display_name = provider_id.title()
        self.supported_capabilities = capabilities or frozenset(
            {
                AICapability.TEXT_GENERATION,
                AICapability.STREAMING,
                AICapability.STRUCTURED_OUTPUT,
                AICapability.TOOL_CALLING,
                AICapability.SYSTEM_INSTRUCTIONS,
                AICapability.USAGE_REPORTING,
            }
        )
        self._configured = configured
        self.behavior = behavior
        self.fail_times = fail_times
        self.omit_usage = omit_usage
        self.calls = 0
        self.stream_closed = False

    def is_configured(self) -> bool:
        return self._configured

    async def generate(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AIGenerateResponse:
        self.calls += 1
        if self.behavior == "auth_error":
            raise ProviderAuthenticationError(
                "Invalid credential", provider=self.provider_id, model=provider_model_id
            )
        if self.behavior == "bad_request":
            raise InvalidAIRequestError(
                "Bad payload", provider=self.provider_id, model=provider_model_id
            )
        if self.behavior == "transient" or self.calls <= self.fail_times:
            raise ProviderUnavailableError(
                "Upstream transient outage",
                provider=self.provider_id,
                model=provider_model_id,
            )

        usage = (
            AIUsageMetrics()
            if self.omit_usage
            else AIUsageMetrics(input_tokens=12, output_tokens=8, total_tokens=20)
        )
        return AIGenerateResponse(
            request_id=request_id,
            content=f"Response from {self.provider_id}:{provider_model_id}",
            provider=self.provider_id,
            model=provider_model_id,
            logical_model=request.model,
            task_type=request.task_type,
            usage=usage,
            latency_ms=14.5,
            finish_reason="stop",
        )

    async def stream(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AsyncIterator[AIStreamEvent]:
        self.calls += 1
        try:
            yield AIStreamEvent(
                event="message_start",
                request_id=request_id,
                provider=self.provider_id,
                model=provider_model_id,
            )
            if self.behavior == "stream_fail_midway":
                yield AIStreamEvent(
                    event="content_delta",
                    request_id=request_id,
                    provider=self.provider_id,
                    model=provider_model_id,
                    delta="partial ",
                )
                raise ProviderUnavailableError(
                    "Stream connection dropped",
                    provider=self.provider_id,
                    model=provider_model_id,
                )

            for chunk in ("Hello ", "from ", "RAIHA"):
                yield AIStreamEvent(
                    event="content_delta",
                    request_id=request_id,
                    provider=self.provider_id,
                    model=provider_model_id,
                    delta=chunk,
                )
            yield AIStreamEvent(
                event="usage",
                request_id=request_id,
                provider=self.provider_id,
                model=provider_model_id,
                usage=AIUsageMetrics(input_tokens=5, output_tokens=3, total_tokens=8),
            )
            yield AIStreamEvent(
                event="message_end",
                request_id=request_id,
                provider=self.provider_id,
                model=provider_model_id,
                finish_reason="stop",
            )
        finally:
            self.stream_closed = True


def _build_test_router(
    providers: list[FakeMockProvider],
    *,
    enable_fallback: bool = True,
    max_retries: int = 1,
) -> ModelRouter:
    p_reg = ProviderRegistry()
    models: list[ModelDefinition] = []
    caps = frozenset(
        {
            AICapability.TEXT_GENERATION,
            AICapability.STREAMING,
            AICapability.STRUCTURED_OUTPUT,
            AICapability.TOOL_CALLING,
            AICapability.SYSTEM_INSTRUCTIONS,
            AICapability.USAGE_REPORTING,
        }
    )
    model_map = {
        "openai": ("openai-gpt-4o-mini", "gpt-4o-mini"),
        "gemini": ("gemini-3.8-flash", "gemini-3.8-flash"),
        "anthropic": ("claude-sonnet-4", "claude-sonnet-4-20250514"),
    }
    for p in providers:
        p_reg.register(p)
        logical_id, real_id = model_map[p.provider_id]
        models.append(
            ModelDefinition(
                logical_id=logical_id,
                provider=p.provider_id,
                provider_model_id=real_id,
                display_name=logical_id,
                capabilities=caps,
                context_window=128_000,
                suitable_tasks=(
                    TaskProfile.DEFAULT_CHAT,
                    TaskProfile.CODING,
                    TaskProfile.SUMMARIZATION,
                ),
            )
        )

    return ModelRouter(
        provider_registry=p_reg,
        model_registry=ModelRegistry(models),
        policy=ModelPolicyConfig(
            default_model=None,
            enable_fallback=enable_fallback,
            max_transient_retries=max_retries,
        ),
    )


@pytest.mark.anyio
async def test_router_task_routing_and_usage_persistence(client, db_session):
    auth = register_and_login(client, full_name="Router User", email="router@raiha.ai")
    user_id = uuid.UUID(auth["user"]["id"])

    openai_p = FakeMockProvider("openai", omit_usage=True)
    gemini_p = FakeMockProvider("gemini")
    anthropic_p = FakeMockProvider("anthropic")
    router = _build_test_router([openai_p, gemini_p, anthropic_p])

    # Coding task profile prefers claude-sonnet-4 first
    res = await router.generate(
        AIGenerateRequest(
            messages=[AIMessage(role="user", content="Secret prompt never logged")],
            task_type=TaskProfile.CODING,
        ),
        user_id=user_id,
        db=db_session,
        request_id="req-coding-1",
    )
    assert res.provider == "anthropic"
    assert res.usage.total_tokens == 20

    # Explicit provider selection respected even when missing usage metadata
    res2 = await router.generate(
        AIGenerateRequest(
            messages=[AIMessage(role="user", content="Hi")],
            provider="openai",
        ),
        user_id=user_id,
        db=db_session,
        request_id="req-openai-2",
    )
    assert res2.provider == "openai"
    assert res2.usage.input_tokens is None
    assert res2.finish_reason == "stop"

    logs = list(db_session.scalars(select(AIUsageLog)).all())
    assert len(logs) == 2
    assert {log.provider for log in logs} == {"anthropic", "openai"}


@pytest.mark.anyio
async def test_router_fallback_on_transient_and_no_fallback_on_permanent():
    uid = uuid.uuid4()

    # Transient failure on primary (gemini-4-hydrogen) falls back to secondary (openai-gpt-4o-mini)
    gemini_fail = FakeMockProvider("gemini", behavior="transient")
    openai_ok = FakeMockProvider("openai")
    router = _build_test_router([gemini_fail, openai_ok], enable_fallback=True, max_retries=1)

    res = await router.generate(
        AIGenerateRequest(
            messages=[AIMessage(role="user", content="Hello")],
            task_type=TaskProfile.DEFAULT_CHAT,
        ),
        user_id=uid,
    )
    assert gemini_fail.calls == 2  # initial + 1 transient retry
    assert res.provider == "openai"

    # Permanent auth failure must NOT retry or fallback
    gemini_auth_fail = FakeMockProvider("gemini", behavior="auth_error")
    openai_backup = FakeMockProvider("openai")
    router_auth = _build_test_router(
        [gemini_auth_fail, openai_backup], enable_fallback=True, max_retries=2
    )
    with pytest.raises(ProviderAuthenticationError):
        await router_auth.generate(
            AIGenerateRequest(
                messages=[AIMessage(role="user", content="Hello")],
                task_type=TaskProfile.DEFAULT_CHAT,
            ),
            user_id=uid,
        )
    assert gemini_auth_fail.calls == 1
    assert openai_backup.calls == 0

    # Explicit provider must NOT silently switch to another provider on transient failure
    openai_explicit_fail = FakeMockProvider("openai", behavior="transient")
    gemini_unused = FakeMockProvider("gemini")
    router_explicit = _build_test_router(
        [openai_explicit_fail, gemini_unused], enable_fallback=True, max_retries=0
    )
    with pytest.raises(ProviderUnavailableError):
        await router_explicit.generate(
            AIGenerateRequest(
                messages=[AIMessage(role="user", content="Hello")],
                provider="openai",
            ),
            user_id=uid,
        )
    assert gemini_unused.calls == 0


@pytest.mark.anyio
async def test_router_streaming_events_and_client_cancellation():
    uid = uuid.uuid4()
    gemini_ok = FakeMockProvider("gemini")
    router = _build_test_router([gemini_ok])

    events: list[AIStreamEvent] = []
    async for ev in router.stream(
        AIGenerateRequest(
            messages=[AIMessage(role="user", content="Stream test")],
            provider="gemini",
            stream=True,
        ),
        user_id=uid,
        request_id="req-stream-ok",
    ):
        events.append(ev)

    assert [e.event for e in events] == [
        "message_start",
        "content_delta",
        "content_delta",
        "content_delta",
        "usage",
        "message_end",
    ]
    assert "".join(e.delta or "" for e in events if e.event == "content_delta") == "Hello from RAIHA"

    # Client cancellation mid-stream closes underlying stream generator
    gemini_cancel = FakeMockProvider("gemini")
    router_cancel = _build_test_router([gemini_cancel])
    stream_gen = router_cancel.stream(
        AIGenerateRequest(
            messages=[AIMessage(role="user", content="Cancel test")],
            provider="gemini",
            stream=True,
        ),
        user_id=uid,
        request_id="req-stream-cancel",
    )
    first_ev = await anext(stream_gen)
    assert first_ev.event == "message_start"
    await stream_gen.aclose()
    assert gemini_cancel.stream_closed is True
