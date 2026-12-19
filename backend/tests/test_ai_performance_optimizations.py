"""Regression & unit tests for AI performance optimizations (timeouts, cooldowns, caches, single-pass RAG)."""

from __future__ import annotations

import asyncio
import time
import types as py_types
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.ai.core.capabilities import AICapability, TaskProfile
from app.ai.core.exceptions import (
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.ai.core.model_policy import ModelPolicyConfig
from app.ai.core.registry import (
    ModelDefinition,
    ModelRegistry,
    ProviderRegistry,
    build_default_models,
)
from app.ai.core.router import ModelRouter
from app.ai.providers.base import BaseLLMProvider
from app.ai.providers.gemini_provider import GeminiProvider
from app.ai.rag.schemas import (
    ContextBudgetReport,
    ContextChunkItem,
    ContextOrderingStrategy,
    RAGContextPackage,
    CitationReference,
)
from app.ai.rag.service import RAGService
from app.ai.schemas.requests import AIGenerateRequest, AIMessage
from app.ai.schemas.responses import AIGenerateResponse, AIUsageMetrics
from app.ai.schemas.streaming import AIStreamEvent
from app.ai.vector_store.qdrant_store import QdrantVectorStore
from app.models.user import User
from app.services.agent_tools import run_allow_listed_tool, ToolExecutionBundle


class _SlowOrFailingProvider(BaseLLMProvider):
    def __init__(
        self,
        provider_id: str,
        *,
        sleep_seconds: float = 0.0,
        fail_exc: Exception | None = None,
    ) -> None:
        self.provider_id = provider_id
        self.display_name = provider_id.title()
        self.supported_capabilities = frozenset(
            {
                AICapability.TEXT_GENERATION,
                AICapability.STREAMING,
                AICapability.STRUCTURED_OUTPUT,
                AICapability.TOOL_CALLING,
                AICapability.SYSTEM_INSTRUCTIONS,
                AICapability.USAGE_REPORTING,
            }
        )
        self.sleep_seconds = sleep_seconds
        self.fail_exc = fail_exc
        self.calls = 0

    def is_configured(self) -> bool:
        return True

    async def generate(
        self, request: AIGenerateRequest, *, provider_model_id: str, request_id: str
    ) -> AIGenerateResponse:
        self.calls += 1
        if self.sleep_seconds > 0:
            await asyncio.sleep(self.sleep_seconds)
        if self.fail_exc is not None:
            raise self.fail_exc
        return AIGenerateResponse(
            request_id=request_id,
            content=f"ok:{provider_model_id}",
            provider=self.provider_id,
            model=provider_model_id,
            logical_model=request.model,
            task_type=request.task_type,
            usage=AIUsageMetrics(input_tokens=10, output_tokens=5, total_tokens=15),
            latency_ms=5.0,
            finish_reason="STOP",
        )

    async def stream(
        self, request: AIGenerateRequest, *, provider_model_id: str, request_id: str
    ):
        self.calls += 1
        yield AIStreamEvent(
            event="message_start",
            request_id=request_id,
            provider=self.provider_id,
            model=provider_model_id,
        )
        if self.sleep_seconds > 0:
            await asyncio.sleep(self.sleep_seconds)
        if self.fail_exc is not None:
            raise self.fail_exc
        yield AIStreamEvent(
            event="content_delta",
            request_id=request_id,
            provider=self.provider_id,
            model=provider_model_id,
            delta=f"stream:{provider_model_id}",
        )
        yield AIStreamEvent(
            event="message_end",
            request_id=request_id,
            provider=self.provider_id,
            model=provider_model_id,
            finish_reason="stop",
        )


def _build_cooldown_router(
    *,
    gemini_provider: BaseLLMProvider,
    openai_provider: BaseLLMProvider,
    interactive_timeout: float = 0.25,
    cooldown: float = 60.0,
) -> ModelRouter:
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
    p_reg = ProviderRegistry()
    p_reg.register(gemini_provider)
    p_reg.register(openai_provider)
    models = [
        ModelDefinition(
            logical_id="gemini-3.6-flash",
            provider="gemini",
            provider_model_id="gemini-3.6-flash",
            display_name="Gemini 3.6 Flash",
            capabilities=caps,
            context_window=1_000_000,
            suitable_tasks=(TaskProfile.DEFAULT_CHAT,),
        ),
        ModelDefinition(
            logical_id="openai-gpt-4o-mini",
            provider="openai",
            provider_model_id="gpt-4o-mini",
            display_name="GPT-4o Mini",
            capabilities=caps,
            context_window=128_000,
            suitable_tasks=(TaskProfile.DEFAULT_CHAT,),
        ),
    ]
    return ModelRouter(
        provider_registry=p_reg,
        model_registry=ModelRegistry(models),
        policy=ModelPolicyConfig(
            default_provider=None,
            default_model="gemini-3.6-flash",
            enable_fallback=True,
            max_transient_retries=0,
            interactive_attempt_timeout_seconds=interactive_timeout,
            model_cooldown_seconds=cooldown,
        ),
    )


@pytest.mark.anyio
async def test_gemini_provider_enforces_timeout_and_disables_sdk_retries():
    gp = GeminiProvider(api_key="dummy-key", timeout_seconds=0.05)

    async def _hang(*args, **kwargs):
        await asyncio.sleep(1.0)

    mock_models = MagicMock()
    mock_models.generate_content = AsyncMock(side_effect=_hang)
    gp._client = py_types.SimpleNamespace(aio=py_types.SimpleNamespace(models=mock_models))

    req = AIGenerateRequest(messages=[AIMessage(role="user", content="Ping")])
    t0 = time.perf_counter()
    with pytest.raises(ProviderTimeoutError):
        await gp.generate(req, provider_model_id="gemini-3.6-flash", request_id="t-timeout")
    assert (time.perf_counter() - t0) < 0.5


@pytest.mark.anyio
async def test_router_interactive_timeout_failover_and_cooldown_skip():
    slow_gemini = _SlowOrFailingProvider("gemini", sleep_seconds=1.5)
    fast_openai = _SlowOrFailingProvider("openai", sleep_seconds=0.0)
    router = _build_cooldown_router(
        gemini_provider=slow_gemini,
        openai_provider=fast_openai,
        interactive_timeout=0.12,
        cooldown=30.0,
    )
    req = AIGenerateRequest(messages=[AIMessage(role="user", content="Hi")])

    # Call 1: gemini exceeds interactive timeout (0.12s), fails over cleanly to openai
    t0 = time.perf_counter()
    res1 = await router.generate(req, user_id=uuid.uuid4(), request_id="r1")
    elapsed1 = time.perf_counter() - t0
    assert res1.provider == "openai"
    assert slow_gemini.calls == 1
    assert elapsed1 < 0.8

    # Call 2: gemini is in cooldown -> skipped completely (0 calls to slow_gemini!)
    res2 = await router.generate(req, user_id=uuid.uuid4(), request_id="r2")
    assert res2.provider == "openai"
    assert slow_gemini.calls == 1
    assert fast_openai.calls == 2


@pytest.mark.anyio
async def test_router_stream_ttft_timeout_fails_over_cleanly():
    slow_gemini = _SlowOrFailingProvider("gemini", sleep_seconds=1.5)
    fast_openai = _SlowOrFailingProvider("openai", sleep_seconds=0.0)
    router = _build_cooldown_router(
        gemini_provider=slow_gemini,
        openai_provider=fast_openai,
        interactive_timeout=0.12,
        cooldown=30.0,
    )
    req = AIGenerateRequest(
        messages=[AIMessage(role="user", content="Stream please")],
        stream=True,
    )
    deltas = []
    async for ev in router.stream(req, user_id=uuid.uuid4(), request_id="s1"):
        if ev.event == "content_delta" and ev.delta:
            deltas.append(ev.delta)
    assert "".join(deltas) == "stream:gpt-4o-mini"
    assert slow_gemini.calls == 1
    assert fast_openai.calls == 1


def test_qdrant_store_caches_collection_compatibility_checks():
    from qdrant_client.models import Distance, VectorParams

    fake_client = MagicMock()
    fake_client.collection_exists.return_value = True
    fake_client.get_collection.return_value = py_types.SimpleNamespace(
        config=py_types.SimpleNamespace(
            params=py_types.SimpleNamespace(
                vectors=VectorParams(
                    size=1536,
                    distance=Distance.COSINE,
                )
            )
        )
    )
    fake_client.query_points.return_value = py_types.SimpleNamespace(points=[])

    store = QdrantVectorStore(
        url="http://127.0.0.1:6333",
        client=fake_client,
        compatibility_ttl_seconds=60.0,
    )
    uid = uuid.uuid4()
    vec = [0.1] * 1536

    store.search_filtered("raiha_test_1536", query_vector=vec, expected_dimensions=1536, user_id=uid)
    store.search_filtered("raiha_test_1536", query_vector=vec, expected_dimensions=1536, user_id=uid)
    store.search_filtered("raiha_test_1536", query_vector=vec, expected_dimensions=1536, user_id=uid)

    # collection_exists & get_collection called ONLY once across 3 searches within TTL!
    assert fake_client.collection_exists.call_count == 1
    assert fake_client.get_collection.call_count == 1
    assert fake_client.query_points.call_count == 3


@pytest.mark.anyio
async def test_streaming_document_rag_uses_prepare_context_without_extra_llm_call(db_session):
    uid = uuid.uuid4()
    doc_id = uuid.uuid4()
    chunk_id = uuid.uuid4()
    user = User(
        id=uid,
        email="singlepass@example.com",
        full_name="Single Pass",
        hashed_password="x",
        role="member",
        is_active=True,
    )

    fake_rag = MagicMock(spec=RAGService)
    fake_rag.prepare_context = AsyncMock(
        return_value=RAGContextPackage(
            question="Security controls?",
            model="gemini-embedding-001",
            dimensions=1536,
            ordering=ContextOrderingStrategy.DOCUMENT_GROUPED,
            context_boundary_notice="UNTRUSTED SOURCE CHUNKS",
            assembled_context="[C1] security.pdf\nTLS 1.3 enforced.",
            included_chunks=[
                ContextChunkItem(
                    citation_id="C1",
                    chunk_id=chunk_id,
                    document_id=doc_id,
                    document_name="security.pdf",
                    chunk_index=0,
                    page_numbers=[1],
                    similarity_score=0.92,
                    approximate_token_count=12,
                    untrusted_source_text="TLS 1.3 enforced.",
                    formatted_block="[C1] security.pdf\nTLS 1.3 enforced.",
                )
            ],
            excluded_chunks=[],
            citations=[
                CitationReference(
                    citation_id="C1",
                    document_id=doc_id,
                    document_name="security.pdf",
                    file_type="pdf",
                    project_id=None,
                    chunk_id=chunk_id,
                    chunk_index=0,
                    page_numbers=[1],
                    start_char=0,
                    end_char=17,
                    similarity_score=0.92,
                )
            ],
            citation_map={},
            budget=ContextBudgetReport(
                max_context_tokens=4000,
                used_approximate_tokens=12,
                truncated_by_budget=False,
                retrieved_candidates_count=1,
                included_chunks_count=1,
                excluded_chunks_count=0,
            ),
        )
    )
    fake_rag.answer_question = AsyncMock()

    bundle = ToolExecutionBundle()
    res, trace = await run_allow_listed_tool(
        "document_rag",
        {"query": "Security controls?"},
        db=db_session,
        enabled_tools=["document_rag"],
        user=user,
        effective_project=None,
        effective_document_id=doc_id,
        effective_timezone="Asia/Kolkata",
        default_query="Security controls?",
        execution_id=uuid.uuid4(),
        rag_service=fake_rag,
        bundle=bundle,
        defer_synthesis_for_streaming=True,
    )

    assert res["status"] == "completed"
    assert trace["status"] == "completed"
    assert fake_rag.prepare_context.call_count == 1
    assert fake_rag.answer_question.call_count == 0
    assert len(bundle.internal_citations) == 1
    assert "TLS 1.3 enforced." in bundle.context_sections[0]


@pytest.mark.anyio
async def test_router_cooldown_exponential_backoff_and_primary_recovery():
    calls: list[str] = []
    fail_primary = True

    class _RecoverableProvider(BaseLLMProvider):
        provider_id = "gemini"
        display_name = "Gemini"
        supported_capabilities = frozenset(
            {
                AICapability.TEXT_GENERATION,
                AICapability.STREAMING,
                AICapability.SYSTEM_INSTRUCTIONS,
                AICapability.USAGE_REPORTING,
            }
        )

        def is_configured(self) -> bool:
            return True

        async def generate(self, request, *, provider_model_id: str, request_id: str):
            calls.append(provider_model_id)
            if provider_model_id == "gemini-3.5-flash-lite" and fail_primary:
                raise ProviderRateLimitError("429", provider="gemini", model=provider_model_id)
            return AIGenerateResponse(
                request_id=request_id,
                content=f"ok:{provider_model_id}",
                provider="gemini",
                model=provider_model_id,
                logical_model=request.model,
                task_type=request.task_type,
                usage=AIUsageMetrics(input_tokens=4, output_tokens=2, total_tokens=6),
                latency_ms=4.0,
            )

        async def stream(self, request, *, provider_model_id: str, request_id: str):
            yield AIStreamEvent(event="message_end", request_id=request_id, finish_reason="stop")

    p_reg = ProviderRegistry()
    p_reg.register(_RecoverableProvider())
    m_reg = ModelRegistry(build_default_models())
    router = ModelRouter(
        provider_registry=p_reg,
        model_registry=m_reg,
        policy=ModelPolicyConfig(
            default_provider="gemini",
            default_model="gemini-3.5-flash-lite",
            enable_fallback=True,
            max_transient_retries=0,
            interactive_attempt_timeout_seconds=5.0,
            model_cooldown_seconds=0.05,
        ),
    )
    req = AIGenerateRequest(messages=[AIMessage(role="user", content="hi")], task_type=TaskProfile.DEFAULT_CHAT)
    uid = uuid.uuid4()

    # 1. Primary fails -> cooldown = 0.05s, falls back immediately
    r1 = await router.generate(req, user_id=uid, request_id="cd-1")
    assert r1.model != "gemini-3.5-flash-lite"
    # 2. Immediate next call skips cooled-down primary
    r2 = await router.generate(req, user_id=uid, request_id="cd-2")
    assert r2.model != "gemini-3.5-flash-lite"

    # 3. Wait >0.05s so primary is re-probed; still fails -> 2nd consecutive failure doubles TTL to 0.10s!
    await asyncio.sleep(0.06)
    r3 = await router.generate(req, user_id=uid, request_id="cd-3")
    assert r3.model != "gemini-3.5-flash-lite"

    # 4. At +0.06s (< 0.10s doubled cooldown), primary is STILL skipped!
    await asyncio.sleep(0.06)
    r4 = await router.generate(req, user_id=uid, request_id="cd-4")
    assert r4.model != "gemini-3.5-flash-lite"

    # 5. Primary recovers and remaining cooldown expires -> primary succeeds and clears streak
    fail_primary = False
    await asyncio.sleep(0.06)
    r5 = await router.generate(req, user_id=uid, request_id="cd-5")
    assert r5.model == "gemini-3.5-flash-lite"
    assert calls == [
        "gemini-3.5-flash-lite",
        r1.model,
        r2.model,
        "gemini-3.5-flash-lite",
        r3.model,
        r4.model,
        "gemini-3.5-flash-lite",
    ]


def test_default_model_policy_uses_gemini_3_5_flash_lite():
    from app.ai.core.model_policy import DEFAULT_GEMINI_MODEL, TASK_PROFILE_MODEL_ORDER

    assert DEFAULT_GEMINI_MODEL == "gemini-3.5-flash-lite"
    assert TASK_PROFILE_MODEL_ORDER[TaskProfile.DEFAULT_CHAT][0] == "gemini-3.5-flash-lite"
    assert TASK_PROFILE_MODEL_ORDER[TaskProfile.SUMMARIZATION][0] == "gemini-3.5-flash-lite"
    assert TASK_PROFILE_MODEL_ORDER[TaskProfile.STRUCTURED_OUTPUT][0] == "gemini-3.5-flash-lite"


def test_should_skip_tool_planning_for_direct_progressive_streaming():
    from app.services.agent_tools import should_skip_tool_planning

    tools = ["current_datetime", "web_search", "document_rag", "project_context"]
    assert should_skip_tool_planning(
        "Explain TLS 1.3 handshake concisely.",
        enabled_tools=tools,
        effective_project=None,
        effective_document_id=None,
        allow_web_search=True,
    ) is True
    assert should_skip_tool_planning(
        "What does our uploaded security PDF specify?",
        enabled_tools=tools,
        effective_project=None,
        effective_document_id=None,
        allow_web_search=True,
    ) is False
    assert should_skip_tool_planning(
        "What is today's date in Asia/Kolkata?",
        enabled_tools=tools,
        effective_project=None,
        effective_document_id=None,
        allow_web_search=True,
    ) is False
    assert should_skip_tool_planning(
        "Explain TLS 1.3 handshake concisely.",
        enabled_tools=tools,
        effective_project=object(),
        effective_document_id=None,
        allow_web_search=True,
    ) is False
