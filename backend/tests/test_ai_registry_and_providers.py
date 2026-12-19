import types as py_types
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.ai.core.capabilities import AICapability, TaskProfile
from app.ai.core.exceptions import (
    InvalidAIRequestError,
    ModelDisabledError,
    ModelNotFoundError,
    ProviderNotConfiguredError,
    UnsupportedCapabilityError,
)
from app.ai.core.model_policy import DEFAULT_GEMINI_MODEL
from app.ai.core.registry import (
    ModelDefinition,
    ModelRegistry,
    ProviderRegistry,
    build_default_models,
)
from app.ai.core.runtime import build_ai_runtime
from app.ai.prompts.manager import PromptManager
from app.ai.providers.anthropic_provider import AnthropicProvider
from app.ai.providers.gemini_provider import GeminiProvider
from app.ai.providers.ollama_provider import OllamaProvider
from app.ai.providers.openai_provider import OpenAIProvider
from app.ai.schemas.requests import (
    AIGenerateRequest,
    AIMessage,
    AIStructuredOutputConfig,
    AIToolDefinition,
)
from app.core.config import Settings


def test_provider_registry_lookup_and_unknown_error():
    registry = ProviderRegistry()
    openai_p = OpenAIProvider(api_key=None)
    registry.register(openai_p)

    assert registry.has("openai")
    assert registry.get("OpenAI") is openai_p

    with pytest.raises(InvalidAIRequestError):
        registry.get("nonexistent-provider")


@pytest.mark.anyio
async def test_unconfigured_providers_raise_not_configured():
    request = AIGenerateRequest(messages=[AIMessage(role="user", content="Ping")])

    for provider, model_id in (
        (OpenAIProvider(api_key=None), "gpt-4o-mini"),
        (GeminiProvider(api_key=None), "gemini-2.5-flash"),
        (AnthropicProvider(api_key=None), "claude-3-5-haiku-20241022"),
        (OllamaProvider(enabled=False, base_url="http://127.0.0.1:11434"), "llama3.2"),
    ):
        assert provider.is_configured() is False
        with pytest.raises(ProviderNotConfiguredError):
            await provider.generate(
                request, provider_model_id=model_id, request_id="req-unconfigured"
            )


@pytest.mark.anyio
async def test_unsupported_capability_raises_typed_error():
    anthropic_p = AnthropicProvider(api_key="sk-ant-test-dummy-key")
    ollama_p = OllamaProvider(enabled=True, base_url="http://127.0.0.1:11434")

    req_struct = AIGenerateRequest(
        messages=[AIMessage(role="user", content="Extract JSON")],
        structured_output=AIStructuredOutputConfig(
            schema_name="Summary",
            json_schema={"type": "object", "properties": {"title": {"type": "string"}}},
        ),
    )

    with pytest.raises(UnsupportedCapabilityError):
        await anthropic_p.generate_structured(
            req_struct,
            provider_model_id="claude-sonnet-4-20250514",
            request_id="req-cap-1",
        )

    with pytest.raises(UnsupportedCapabilityError):
        await ollama_p.generate_with_tools(
            req_struct,
            provider_model_id="llama3.2",
            request_id="req-cap-2",
        )


def test_model_registry_lookup_disabled_and_capability_matching():
    models = build_default_models()
    models.append(
        ModelDefinition(
            logical_id="disabled-legacy-model",
            provider="openai",
            provider_model_id="gpt-legacy",
            display_name="Legacy",
            capabilities=frozenset({AICapability.TEXT_GENERATION}),
            context_window=4096,
            enabled=False,
        )
    )
    registry = ModelRegistry(models)

    assert registry.get("openai-gpt-4o").provider_model_id == "gpt-4o"
    assert registry.get("gemini-2.5-flash").provider_model_id == "gemini-2.5-flash"
    assert registry.get("gemini-2.5-pro").provider_model_id == "gemini-2.5-pro"

    flash35 = registry.get("gemini-3.5-flash-lite")
    assert flash35.provider == "gemini"
    assert flash35.provider_model_id == "gemini-3.5-flash-lite"
    assert flash35.metadata.get("default_for_provider") is True

    flash38 = registry.get("gemini-3.8-flash")
    assert flash38.provider == "gemini"
    assert flash38.provider_model_id == "gemini-3.8-flash"
    assert flash38.context_window == 1_048_576
    assert DEFAULT_GEMINI_MODEL == "gemini-3.5-flash-lite"
    assert flash38.metadata.get("supports_temperature") is True
    assert TaskProfile.DEFAULT_CHAT in flash38.suitable_tasks

    hydrogen = registry.get("gemini-4-hydrogen")
    assert hydrogen.provider == "gemini"
    assert hydrogen.provider_model_id == "gemini-4-hydrogen"
    assert hydrogen.context_window == 1_048_576
    assert {
        AICapability.TEXT_GENERATION,
        AICapability.STREAMING,
        AICapability.STRUCTURED_OUTPUT,
        AICapability.TOOL_CALLING,
        AICapability.SYSTEM_INSTRUCTIONS,
        AICapability.USAGE_REPORTING,
    }.issubset(hydrogen.capabilities)
    assert TaskProfile.DEFAULT_CHAT in hydrogen.suitable_tasks

    with pytest.raises(ModelNotFoundError):
        registry.get("missing-model")

    with pytest.raises(ModelDisabledError):
        registry.get("disabled-legacy-model", require_enabled=True)

    with pytest.raises(InvalidAIRequestError):
        registry.register(
            ModelDefinition(
                logical_id="",
                provider="openai",
                provider_model_id="gpt-4o",
                display_name="Invalid",
                capabilities=frozenset({AICapability.TEXT_GENERATION}),
                context_window=4096,
            )
        )

    structured_models = registry.find(
        required_capabilities={AICapability.STRUCTURED_OUTPUT}
    )
    assert all(AICapability.STRUCTURED_OUTPUT in m.capabilities for m in structured_models)
    assert all(m.provider in {"openai", "gemini"} for m in structured_models)


def test_prompt_manager_merges_task_profile_and_custom_instructions():
    pm = PromptManager()
    resolved = pm.resolve_system_instruction(
        task_type=TaskProfile.CODING,
        explicit_system_instruction="Focus on PostgreSQL indexing.",
    )
    assert "principal software engineering" in resolved.lower()
    assert "Focus on PostgreSQL indexing." in resolved


def test_ai_default_model_env_resolves_gemini_3_8_flash():
    settings = Settings(
        database_url="postgresql+psycopg://raiha:pw@localhost:5432/raiha_db",
        jwt_secret_key="x" * 40,
        gemini_api_key="dummy-gemini-key",
        ai_default_model="gemini-3.8-flash",
    )
    runtime = build_ai_runtime(settings)
    resolved = runtime.model_registry.get(settings.ai_default_model)
    assert resolved.logical_id == "gemini-3.8-flash"
    assert resolved.provider_model_id == "gemini-3.8-flash"

    candidates, allow_fallback = runtime.router.resolve_candidates(
        AIGenerateRequest(
            messages=[AIMessage(role="user", content="Hello")],
            task_type=TaskProfile.DEFAULT_CHAT,
        ),
        streaming=False,
    )
    assert candidates[0].logical_id == "gemini-3.8-flash"
    assert allow_fallback is True

    # Verify explicit gemini-4-hydrogen selection still works and omits temperature
    h_candidates, h_fallback = runtime.router.resolve_candidates(
        AIGenerateRequest(
            messages=[AIMessage(role="user", content="Hello")],
            model="gemini-4-hydrogen",
        ),
        streaming=False,
    )
    assert h_candidates[0].logical_id == "gemini-4-hydrogen"
    assert h_fallback is False


@pytest.mark.anyio
async def test_gemini_adapter_supports_gemini_4_hydrogen_generate_and_stream():
    provider = GeminiProvider(api_key="dummy-gemini-key")

    usage_meta = py_types.SimpleNamespace(
        prompt_token_count=10, candidates_token_count=6, total_token_count=16
    )
    fake_response = py_types.SimpleNamespace(
        text="Hello from Hydrogen",
        usage_metadata=usage_meta,
        candidates=[py_types.SimpleNamespace(finish_reason="STOP")],
    )

    async def fake_stream_iter():
        yield py_types.SimpleNamespace(text="Hello ", usage_metadata=None, candidates=[])
        yield py_types.SimpleNamespace(
            text="Hydrogen",
            usage_metadata=usage_meta,
            candidates=[py_types.SimpleNamespace(finish_reason="STOP")],
        )

    mock_models = MagicMock()
    mock_models.generate_content = AsyncMock(return_value=fake_response)
    mock_models.generate_content_stream = AsyncMock(return_value=fake_stream_iter())
    provider._client = py_types.SimpleNamespace(
        aio=py_types.SimpleNamespace(models=mock_models)
    )

    req = AIGenerateRequest(
        messages=[AIMessage(role="user", content="Ping")],
        model="gemini-4-hydrogen",
        temperature=0.7,
    )
    res = await provider.generate(
        req, provider_model_id="gemini-4-hydrogen", request_id="req-h-1"
    )
    assert res.model == "gemini-4-hydrogen"
    assert res.content == "Hello from Hydrogen"
    assert res.usage.total_tokens == 16
    # Verify custom temperature is omitted for gemini-4-hydrogen
    sent_config = mock_models.generate_content.call_args.kwargs["config"]
    assert sent_config.temperature is None

    events = [
        ev
        async for ev in provider.stream(
            req, provider_model_id="gemini-4-hydrogen", request_id="req-h-2"
        )
    ]
    assert [e.event for e in events] == [
        "message_start",
        "content_delta",
        "content_delta",
        "usage",
        "message_end",
    ]
    assert "".join(e.delta or "" for e in events if e.event == "content_delta") == "Hello Hydrogen"

    # Structured output & tool calling support on gemini-4-hydrogen
    struct_req = AIGenerateRequest(
        messages=[AIMessage(role="user", content="Return JSON")],
        structured_output=AIStructuredOutputConfig(
            schema_name="Ping",
            json_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
        ),
    )
    mock_models.generate_content.return_value = py_types.SimpleNamespace(
        text='{"ok": true}',
        usage_metadata=usage_meta,
        candidates=[py_types.SimpleNamespace(finish_reason="STOP")],
    )
    struct_res = await provider.generate_structured(
        struct_req, provider_model_id="gemini-4-hydrogen", request_id="req-h-3"
    )
    assert struct_res.structured_data == {"ok": True}

    tool_req = AIGenerateRequest(
        messages=[AIMessage(role="user", content="Call tool")],
        tools=[AIToolDefinition(name="get_status", description="Get status")],
    )
    mock_models.generate_content.return_value = py_types.SimpleNamespace(
        text="",
        usage_metadata=usage_meta,
        function_calls=[py_types.SimpleNamespace(id="fc-1", name="get_status", args={"ok": True})],
    )
    tool_res = await provider.generate_with_tools(
        tool_req, provider_model_id="gemini-4-hydrogen", request_id="req-h-4"
    )
    assert len(tool_res.tool_calls) == 1
    assert tool_res.tool_calls[0].name == "get_status"
