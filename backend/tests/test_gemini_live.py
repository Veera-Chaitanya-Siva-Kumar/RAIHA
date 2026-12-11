"""Optional live integration tests against Google Gemini Developer API.

Executed when RUN_LIVE_AI_TESTS=1 and GEMINI_API_KEY is configured locally.
Never logs or prints API credentials.
"""

import os
import uuid

import pytest

from app.ai.core.capabilities import TaskProfile
from app.ai.core.exceptions import ProviderUnavailableError
from app.ai.core.runtime import build_ai_runtime
from app.ai.embeddings import (
    EmbeddingService,
    EmbeddingTaskType,
    build_embedding_provider_registry,
)
from app.ai.schemas.requests import (
    AIGenerateRequest,
    AIMessage,
    AIStructuredOutputConfig,
    AIToolDefinition,
)
from app.core.config import get_settings


def _should_run_live_gemini() -> bool:
    if os.getenv("RUN_LIVE_AI_TESTS") != "1":
        return False
    settings = get_settings()
    return bool(settings.gemini_api_key and settings.gemini_api_key.get_secret_value())


pytestmark = pytest.mark.skipif(
    not _should_run_live_gemini(),
    reason="Set RUN_LIVE_AI_TESTS=1 with a configured GEMINI_API_KEY to run live API tests.",
)


@pytest.mark.anyio
async def test_live_gemini_router_and_adapter_capabilities():
    settings = get_settings()
    runtime = build_ai_runtime(settings)
    user_id = uuid.uuid4()

    # 1. Default chat routing starts with gemini-3.8-flash and falls back on transient 503 if needed
    gen_res = await runtime.router.generate(
        AIGenerateRequest(
            messages=[AIMessage(role="user", content="Reply with exact word: PONG")],
            task_type=TaskProfile.DEFAULT_CHAT,
            temperature=0.0,
            max_output_tokens=512,
        ),
        user_id=user_id,
    )
    assert gen_res.provider == "gemini"
    assert gen_res.model in {"gemini-3.8-flash", "gemini-4-hydrogen", "gemini-3.6-flash"}
    assert "pong" in gen_res.content.lower()
    assert gen_res.usage.total_tokens is not None and gen_res.usage.total_tokens > 0

    live_model = gen_res.model

    # 2. Streaming generation against live Gemini API
    events = [
        ev
        async for ev in runtime.router.stream(
            AIGenerateRequest(
                messages=[AIMessage(role="user", content="Count 1, 2, 3 briefly.")],
                model=live_model,
                stream=True,
                max_output_tokens=512,
            ),
            user_id=user_id,
        )
    ]
    event_types = [e.event for e in events]
    assert event_types[0] == "message_start"
    assert "content_delta" in event_types
    assert event_types[-1] == "message_end"

    # 3. Structured output JSON schema against live Gemini API
    struct_res = await runtime.router.generate(
        AIGenerateRequest(
            messages=[AIMessage(role="user", content="Return status ok=true and code=200.")],
            model=live_model,
            task_type=TaskProfile.STRUCTURED_OUTPUT,
            structured_output=AIStructuredOutputConfig(
                schema_name="HealthPing",
                json_schema={
                    "type": "object",
                    "properties": {
                        "ok": {"type": "boolean"},
                        "code": {"type": "integer"},
                    },
                    "required": ["ok", "code"],
                },
            ),
            max_output_tokens=512,
        ),
        user_id=user_id,
    )
    assert isinstance(struct_res.structured_data, dict)
    assert struct_res.structured_data.get("ok") is True
    assert struct_res.structured_data.get("code") == 200

    # 4. Function / tool calling against live Gemini API
    tool_res = await runtime.router.generate(
        AIGenerateRequest(
            messages=[
                AIMessage(
                    role="user",
                    content="Call the check_health tool for service 'postgres'.",
                )
            ],
            model=live_model,
            tools=[
                AIToolDefinition(
                    name="check_health",
                    description="Check health of a named backend service.",
                    parameters={
                        "type": "object",
                        "properties": {"service": {"type": "string"}},
                        "required": ["service"],
                    },
                )
            ],
            max_output_tokens=512,
        ),
        user_id=user_id,
    )
    assert len(tool_res.tool_calls) >= 1
    assert tool_res.tool_calls[0].name == "check_health"

    # 5. Explicitly verify gemini-3.8-flash either succeeds or normalizes 503 cleanly
    try:
        explicit_res = await runtime.router.generate(
            AIGenerateRequest(
                messages=[AIMessage(role="user", content="Say OK")],
                model="gemini-3.8-flash",
                max_output_tokens=512,
            ),
            user_id=user_id,
        )
        assert explicit_res.model == "gemini-3.8-flash"
    except ProviderUnavailableError:
        pass


@pytest.mark.anyio
async def test_live_gemini_embedding_smoke():
    settings = get_settings()
    registry = build_embedding_provider_registry(settings)
    service = EmbeddingService(
        registry=registry,
        provider_id="gemini",
        model_id="gemini-embedding-001",
        dimensions=1536,
        enabled=True,
    )
    res = await service.embed_texts(
        ["RAIHA Arcane Intelligence Core enterprise search test."],
        task_type=EmbeddingTaskType.RETRIEVAL_DOCUMENT,
    )
    assert len(res.vectors) == 1
    assert len(res.vectors[0]) == 1536
