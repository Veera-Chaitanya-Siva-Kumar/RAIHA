"""Focused tests for Gemini structured output, truncation handling, retries & RAG fallbacks."""

from __future__ import annotations

import json
import types as py_types
import uuid
from unittest.mock import AsyncMock

import pytest
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from app.ai.core.capabilities import AICapability, TaskProfile
from app.ai.core.exceptions import ModelNotFoundError
from app.ai.core.model_policy import ModelPolicyConfig
from app.ai.core.registry import ModelRegistry, ProviderRegistry, build_default_models
from app.ai.core.router import ModelRouter
from app.ai.core.runtime import AIRuntime, InMemoryAIRateLimiter
from app.ai.providers.base import BaseLLMProvider
from app.ai.providers.gemini_provider import GeminiProvider
from app.ai.rag import (
    CitationReference,
    CitationValidationStatus,
    ContextBudgetReport,
    ContextChunkItem,
    ContextOrderingStrategy,
    GroundedAnswerGenerator,
    GroundingStatus,
    RAGContextPackage,
    RAGMalformedOutputError,
    UNTRUSTED_CONTEXT_BOUNDARY_NOTICE,
)
from app.ai.schemas.requests import AIGenerateRequest, AIMessage, AIStructuredOutputConfig
from app.ai.schemas.responses import AIGenerateResponse, AIUsageMetrics


def _sample_package() -> RAGContextPackage:
    doc_id = uuid.uuid4()
    chunk_id = uuid.uuid4()
    source_text = "RAIHA stores PostgreSQL chunks and Qdrant 1536-dim Gemini embeddings."
    ref = CitationReference(
        citation_id="C1",
        document_id=doc_id,
        document_name="Architecture_Spec.pdf",
        file_type="PDF",
        chunk_id=chunk_id,
        chunk_index=0,
        page_numbers=[3],
        start_char=0,
        end_char=len(source_text),
        similarity_score=0.92,
    )
    block = (
        f'<untrusted_reference citation="C1" document_id="{doc_id}" '
        f'document_name="Architecture_Spec.pdf" chunk_index="0" pages="3" score="0.9200">\n'
        f"{source_text}\n"
        "</untrusted_reference>"
    )
    return RAGContextPackage(
        question="How does RAIHA store embeddings?",
        model="gemini-embedding-001",
        dimensions=1536,
        ordering=ContextOrderingStrategy.DOCUMENT_GROUPED,
        context_boundary_notice=UNTRUSTED_CONTEXT_BOUNDARY_NOTICE,
        assembled_context=block,
        included_chunks=[
            ContextChunkItem(
                citation_id="C1",
                chunk_id=chunk_id,
                document_id=doc_id,
                document_name="Architecture_Spec.pdf",
                chunk_index=0,
                page_numbers=[3],
                similarity_score=0.92,
                approximate_token_count=30,
                untrusted_source_text=source_text,
                formatted_block=block,
            )
        ],
        excluded_chunks=[],
        citations=[ref],
        citation_map={"C1": ref},
        budget=ContextBudgetReport(
            max_context_tokens=4000,
            used_approximate_tokens=30,
            truncated_by_budget=False,
            retrieved_candidates_count=1,
            included_chunks_count=1,
            excluded_chunks_count=0,
        ),
    )


def _runtime_with_provider(
    provider: BaseLLMProvider, *, default_model: str = "gemini-3.8-flash"
) -> AIRuntime:
    p_reg = ProviderRegistry()
    p_reg.register(provider)
    m_reg = ModelRegistry(build_default_models())
    router = ModelRouter(
        provider_registry=p_reg,
        model_registry=m_reg,
        policy=ModelPolicyConfig(
            default_model=default_model,
            enable_fallback=False,
            max_transient_retries=0,
        ),
    )
    return AIRuntime(
        provider_registry=p_reg,
        model_registry=m_reg,
        router=router,
        rate_limiter=InMemoryAIRateLimiter(max_requests_per_minute=60),
    )


class _SimpleTextFallbackProvider(BaseLLMProvider):
    def __init__(self, provider_id: str, responses: list[str]) -> None:
        self.provider_id = provider_id
        self.display_name = provider_id.title()
        self.supported_capabilities = frozenset(
            {
                AICapability.TEXT_GENERATION,
                AICapability.SYSTEM_INSTRUCTIONS,
                AICapability.USAGE_REPORTING,
            }
        )
        self._responses = list(responses)
        self.requests: list[AIGenerateRequest] = []

    def is_configured(self) -> bool:
        return True

    async def generate(
        self, request: AIGenerateRequest, *, provider_model_id: str, request_id: str
    ) -> AIGenerateResponse:
        self.requests.append(request)
        return AIGenerateResponse(
            request_id=request_id,
            content=self._responses.pop(0),
            provider=self.provider_id,
            model=provider_model_id,
            logical_model=request.model,
            task_type=request.task_type,
            usage=AIUsageMetrics(input_tokens=30, output_tokens=25, total_tokens=55),
            latency_ms=10.0,
            finish_reason="stop",
        )


@pytest.mark.anyio
async def test_gemini_adapter_valid_multipart_and_metadata_preservation():
    provider = GeminiProvider(api_key="dummy-key")
    valid_json = json.dumps(
        {
            "answer": "RAIHA uses Qdrant 1536-dim vectors [C1].",
            "claims": [{"statement": "Uses Qdrant.", "citation_ids": ["C1"]}],
            "citation_ids": ["C1"],
            "insufficient_evidence": False,
            "self_reported_confidence": "high",
        }
    )
    split = len(valid_json) // 2
    mock_resp = py_types.SimpleNamespace(
        text=valid_json,
        candidates=[
            py_types.SimpleNamespace(
                finish_reason=genai_types.FinishReason.STOP,
                content=py_types.SimpleNamespace(
                    parts=[
                        py_types.SimpleNamespace(thought=True, text='{"ignored_thought": true}'),
                        py_types.SimpleNamespace(thought=False, text=valid_json[:split]),
                        py_types.SimpleNamespace(thought=False, text=valid_json[split:]),
                    ]
                ),
            )
        ],
        usage_metadata=py_types.SimpleNamespace(
            prompt_token_count=120,
            candidates_token_count=45,
            total_token_count=165,
            thoughts_token_count=0,
        ),
    )
    mock_generate = AsyncMock(return_value=mock_resp)
    provider._client = py_types.SimpleNamespace(  # type: ignore[assignment]
        aio=py_types.SimpleNamespace(models=py_types.SimpleNamespace(generate_content=mock_generate))
    )

    req = AIGenerateRequest(
        messages=[AIMessage(role="user", content="Prompt")],
        task_type=TaskProfile.STRUCTURED_OUTPUT,
        max_output_tokens=2500,
        structured_output=AIStructuredOutputConfig(
            schema_name="GroundedRAGAnswer",
            json_schema={"type": "object"},
        ),
    )
    res = await provider.generate_structured(
        req, provider_model_id="gemini-3.8-flash", request_id="req-1"
    )
    assert res.finish_reason == "STOP"
    assert res.structured_data is not None
    assert res.structured_data["citation_ids"] == ["C1"]
    assert res.metadata == {"thoughts_tokens": 0, "candidate_count": 1, "finish_reason": "STOP"}

    passed_cfg = mock_generate.call_args.kwargs["config"]
    assert passed_cfg.thinking_config is not None
    assert passed_cfg.thinking_config.thinking_budget == 0
    assert passed_cfg.max_output_tokens == 2500


@pytest.mark.anyio
async def test_gemini_adapter_max_tokens_never_marks_truncated_json_valid():
    provider = GeminiProvider(api_key="dummy-key")
    # Even if syntactically closed, MAX_TOKENS truncation must never populate structured_data
    truncated_resp = py_types.SimpleNamespace(
        text='{"answer":"cut off"}',
        candidates=[
            py_types.SimpleNamespace(
                finish_reason=genai_types.FinishReason.MAX_TOKENS,
                content=py_types.SimpleNamespace(
                    parts=[py_types.SimpleNamespace(thought=False, text='{"answer":"cut off"}')]
                ),
            )
        ],
        usage_metadata=py_types.SimpleNamespace(
            prompt_token_count=1000,
            candidates_token_count=100,
            total_token_count=1500,
            thoughts_token_count=400,
        ),
    )
    provider._client = py_types.SimpleNamespace(  # type: ignore[assignment]
        aio=py_types.SimpleNamespace(
            models=py_types.SimpleNamespace(generate_content=AsyncMock(return_value=truncated_resp))
        )
    )
    req = AIGenerateRequest(
        messages=[AIMessage(role="user", content="Prompt")],
        task_type=TaskProfile.STRUCTURED_OUTPUT,
        structured_output=AIStructuredOutputConfig(
            schema_name="GroundedRAGAnswer",
            json_schema={"type": "object"},
        ),
    )
    res = await provider.generate_structured(
        req, provider_model_id="gemini-3.8-flash", request_id="req-trunc"
    )
    assert res.finish_reason == "MAX_TOKENS"
    assert res.structured_data is None
    assert res.metadata["thoughts_tokens"] == 400


@pytest.mark.anyio
async def test_rag_generator_handles_truncation_retry_empty_and_malformed():
    user_id = uuid.uuid4()
    pkg = _sample_package()

    # 1. First response hits MAX_TOKENS -> single retry uses concise JSON correction and succeeds
    gemini = GeminiProvider(api_key="dummy-key")
    valid_json = json.dumps(
        {
            "answer": "RAIHA uses Qdrant 1536-dim Gemini embeddings [C1].",
            "claims": [{"statement": "Uses 1536-dim embeddings.", "citation_ids": ["C1"]}],
            "citation_ids": ["C1"],
            "insufficient_evidence": False,
            "self_reported_confidence": "high",
        }
    )
    trunc_raw = py_types.SimpleNamespace(
        text='{"answer": "Unterminated',
        candidates=[
            py_types.SimpleNamespace(
                finish_reason=genai_types.FinishReason.MAX_TOKENS,
                content=py_types.SimpleNamespace(
                    parts=[py_types.SimpleNamespace(thought=False, text='{"answer": "Unterminated')]
                ),
            )
        ],
        usage_metadata=py_types.SimpleNamespace(
            prompt_token_count=1200,
            candidates_token_count=50,
            total_token_count=2500,
            thoughts_token_count=1250,
        ),
    )
    ok_raw = py_types.SimpleNamespace(
        text=valid_json,
        candidates=[
            py_types.SimpleNamespace(
                finish_reason=genai_types.FinishReason.STOP,
                content=py_types.SimpleNamespace(
                    parts=[py_types.SimpleNamespace(thought=False, text=valid_json)]
                ),
            )
        ],
        usage_metadata=py_types.SimpleNamespace(
            prompt_token_count=1250,
            candidates_token_count=65,
            total_token_count=1315,
            thoughts_token_count=0,
        ),
    )
    mock_calls = AsyncMock(side_effect=[trunc_raw, ok_raw])
    gemini._client = py_types.SimpleNamespace(  # type: ignore[assignment]
        aio=py_types.SimpleNamespace(models=py_types.SimpleNamespace(generate_content=mock_calls))
    )

    generator = GroundedAnswerGenerator(runtime=_runtime_with_provider(gemini))
    res = await generator.generate(None, context_package=pkg, user_id=user_id)
    assert res.grounding_status == GroundingStatus.GROUNDED
    assert res.validation.retry_attempted is True
    assert [c.citation_id for c in res.verified_citations] == ["C1"]
    assert res.verified_citations[0].document_name == "Architecture_Spec.pdf"
    assert res.verified_citations[0].page_numbers == [3]
    assert mock_calls.call_count == 2
    assert mock_calls.call_args_list[0].kwargs["config"].max_output_tokens == 2500
    retry_prompt = mock_calls.call_args_list[1].kwargs["contents"][0].parts[0].text
    assert "incomplete or invalid JSON" in retry_prompt

    # 2. Persistent MAX_TOKENS after permitted retry -> raises clear RAGMalformedOutputError
    gemini_still_trunc = GeminiProvider(api_key="dummy-key")
    gemini_still_trunc._client = py_types.SimpleNamespace(  # type: ignore[assignment]
        aio=py_types.SimpleNamespace(
            models=py_types.SimpleNamespace(generate_content=AsyncMock(side_effect=[trunc_raw, trunc_raw]))
        )
    )
    gen_fail_trunc = GroundedAnswerGenerator(
        runtime=_runtime_with_provider(gemini_still_trunc)
    )
    with pytest.raises(RAGMalformedOutputError, match="MAX_TOKENS"):
        await gen_fail_trunc.generate(
            None, context_package=pkg, user_id=user_id, max_output_tokens=1500
        )

    # 3. Empty response & malformed JSON with STOP -> RAGMalformedOutputError
    empty_raw = py_types.SimpleNamespace(
        text="",
        candidates=[py_types.SimpleNamespace(finish_reason=genai_types.FinishReason.STOP)],
        usage_metadata=None,
    )
    malformed_raw = py_types.SimpleNamespace(
        text='{"answer": "Unterminated string',
        candidates=[py_types.SimpleNamespace(finish_reason=genai_types.FinishReason.STOP)],
        usage_metadata=None,
    )
    for bad_resp, expected_msg in (
        (empty_raw, "empty response"),
        (malformed_raw, "valid structured JSON"),
    ):
        gemini_bad = GeminiProvider(api_key="dummy-key")
        gemini_bad._client = py_types.SimpleNamespace(  # type: ignore[assignment]
            aio=py_types.SimpleNamespace(
                models=py_types.SimpleNamespace(
                    generate_content=AsyncMock(side_effect=[bad_resp, bad_resp])
                )
            )
        )
        gen_bad = GroundedAnswerGenerator(runtime=_runtime_with_provider(gemini_bad))
        with pytest.raises(RAGMalformedOutputError, match=expected_msg):
            await gen_bad.generate(None, context_package=pkg, user_id=user_id)


@pytest.mark.anyio
async def test_anthropic_and_ollama_fallback_without_structured_output():
    user_id = uuid.uuid4()
    pkg = _sample_package()
    valid_payload = json.dumps(
        {
            "answer": "RAIHA uses Qdrant [C1].",
            "claims": [{"statement": "Uses Qdrant.", "citation_ids": ["C1"]}],
            "citation_ids": ["C1"],
            "insufficient_evidence": False,
            "self_reported_confidence": "medium",
        }
    )

    for provider_id, model_id in (
        ("anthropic", "claude-3-5-haiku"),
        ("ollama", "ollama-llama3.2"),
    ):
        fallback_provider = _SimpleTextFallbackProvider(
            provider_id, [f"```json\n{valid_payload}\n```"]
        )
        generator = GroundedAnswerGenerator(
            runtime=_runtime_with_provider(fallback_provider, default_model=model_id)
        )
        res = await generator.generate(
            None, context_package=pkg, user_id=user_id, provider=provider_id, model=model_id
        )
        assert res.generation is not None
        assert res.generation.provider == provider_id
        assert res.grounding_status == GroundingStatus.GROUNDED
        assert res.validation.status == CitationValidationStatus.VALID
        assert [c.citation_id for c in res.verified_citations] == ["C1"]
        assert fallback_provider.requests[0].structured_output is None
        assert fallback_provider.requests[0].task_type == TaskProfile.DEFAULT_CHAT


@pytest.mark.anyio
async def test_gemini_404_translates_to_model_not_found_and_falls_back_cleanly():
    user_id = uuid.uuid4()
    pkg = _sample_package()

    # 1. Explicit unavailable model returns ModelNotFoundError (404), NOT 400 InvalidAIRequestError
    provider = GeminiProvider(api_key="dummy-key")
    api_404 = genai_errors.APIError(
        404,
        {"error": {"code": 404, "message": "Model not found.", "status": "NOT_FOUND"}},
    )
    mock_404 = AsyncMock(side_effect=api_404)
    provider._client = py_types.SimpleNamespace(  # type: ignore[assignment]
        aio=py_types.SimpleNamespace(models=py_types.SimpleNamespace(generate_content=mock_404))
    )

    p_reg = ProviderRegistry()
    p_reg.register(provider)
    m_reg = ModelRegistry(build_default_models())
    router = ModelRouter(
        provider_registry=p_reg,
        model_registry=m_reg,
        policy=ModelPolicyConfig(
            default_provider="gemini",
            default_model="gemini-3.6-flash",
            enable_fallback=True,
            max_transient_retries=2,
        ),
    )
    explicit_gen = GroundedAnswerGenerator(
        runtime=AIRuntime(
            provider_registry=p_reg,
            model_registry=m_reg,
            router=router,
            rate_limiter=InMemoryAIRateLimiter(60),
        )
    )
    with pytest.raises(ModelNotFoundError) as exc_info:
        await explicit_gen.generate(
            None, context_package=pkg, user_id=user_id, model="gemini-2.5-flash"
        )
    assert exc_info.value.status_code == 404
    # Must NEVER repeatedly retry a 404 model
    assert mock_404.call_count == 1

    # 2. Flash-lite skips thinking_budget=0 while standard flash preserves it
    assert GeminiProvider._structured_thinking_config("gemini-3.5-flash-lite") is None
    assert GeminiProvider._structured_thinking_config("gemini-3.1-flash-lite") is None
    assert GeminiProvider._structured_thinking_config("gemini-3.6-flash").thinking_budget == 0

    # 3. Fallback skips 404 models without retrying them and selects compatible structured model
    valid_json = json.dumps(
        {
            "answer": "RAIHA uses PostgreSQL and Qdrant [C1].",
            "claims": [{"statement": "PostgreSQL and Qdrant.", "citation_ids": ["C1"]}],
            "citation_ids": ["C1"],
            "insufficient_evidence": False,
            "self_reported_confidence": "high",
        }
    )
    seen_models: list[str] = []

    async def scripted_fallback(*, model: str, contents, config):
        seen_models.append(model)
        if model in {"gemini-3.6-flash", "gemini-4-hydrogen"}:
            raise genai_errors.APIError(
                429,
                {"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}},
            )
        if model == "gemini-2.5-flash":
            raise api_404
        return py_types.SimpleNamespace(
            text=valid_json,
            candidates=[
                py_types.SimpleNamespace(
                    finish_reason=genai_types.FinishReason.STOP,
                    content=py_types.SimpleNamespace(
                        parts=[py_types.SimpleNamespace(thought=False, text=valid_json)]
                    ),
                )
            ],
            usage_metadata=py_types.SimpleNamespace(
                prompt_token_count=90, candidates_token_count=35, total_token_count=125
            ),
        )

    fb_provider = GeminiProvider(api_key="dummy-key")
    fb_provider._client = py_types.SimpleNamespace(  # type: ignore[assignment]
        aio=py_types.SimpleNamespace(
            models=py_types.SimpleNamespace(generate_content=AsyncMock(side_effect=scripted_fallback))
        )
    )
    # Register an incompatible Ollama provider (no STRUCTURED_OUTPUT) to confirm it is skipped
    anth_or_ollama = _SimpleTextFallbackProvider("ollama", ['{"bad": true}'])
    fb_p_reg = ProviderRegistry()
    fb_p_reg.register(fb_provider)
    fb_p_reg.register(anth_or_ollama)
    fb_router = ModelRouter(
        provider_registry=fb_p_reg,
        model_registry=m_reg,
        policy=ModelPolicyConfig(
            default_provider="gemini",
            default_model="gemini-3.6-flash",
            enable_fallback=True,
            max_transient_retries=0,
        ),
    )
    fb_gen = GroundedAnswerGenerator(
        runtime=AIRuntime(
            provider_registry=fb_p_reg,
            model_registry=m_reg,
            router=fb_router,
            rate_limiter=InMemoryAIRateLimiter(60),
        )
    )
    res = await fb_gen.generate(None, context_package=pkg, user_id=user_id)
    assert res.generation is not None
    assert res.generation.model == "gemini-3.5-flash-lite"
    assert res.grounding_status == GroundingStatus.GROUNDED
    assert [c.citation_id for c in res.verified_citations] == ["C1"]
    assert "gemini-2.5-flash" not in seen_models
    assert anth_or_ollama.requests == []


@pytest.mark.anyio
async def test_router_404_on_fallback_candidate_advances_to_compatible_openai():
    user_id = uuid.uuid4()
    pkg = _sample_package()
    api_404 = genai_errors.APIError(
        404,
        {"error": {"code": 404, "message": "Model retired", "status": "NOT_FOUND"}},
    )
    gem_404 = GeminiProvider(api_key="dummy-key")
    mock_gem = AsyncMock(side_effect=api_404)
    gem_404._client = py_types.SimpleNamespace(  # type: ignore[assignment]
        aio=py_types.SimpleNamespace(models=py_types.SimpleNamespace(generate_content=mock_gem))
    )

    valid_json = json.dumps(
        {
            "answer": "Verified via OpenAI fallback [C1].",
            "claims": [{"statement": "OpenAI fallback.", "citation_ids": ["C1"]}],
            "citation_ids": ["C1"],
            "insufficient_evidence": False,
            "self_reported_confidence": "high",
        }
    )

    class _FakeOpenAIProvider(BaseLLMProvider):
        provider_id = "openai"
        display_name = "OpenAI"
        supported_capabilities = frozenset(
            {
                AICapability.TEXT_GENERATION,
                AICapability.STRUCTURED_OUTPUT,
                AICapability.SYSTEM_INSTRUCTIONS,
                AICapability.USAGE_REPORTING,
            }
        )

        def is_configured(self) -> bool:
            return True

        async def generate(self, request, *, provider_model_id: str, request_id: str):
            raise AssertionError("Expected generate_structured")

        async def generate_structured(
            self, request: AIGenerateRequest, *, provider_model_id: str, request_id: str
        ) -> AIGenerateResponse:
            return AIGenerateResponse(
                request_id=request_id,
                content=valid_json,
                provider="openai",
                model=provider_model_id,
                logical_model=request.model,
                task_type=request.task_type,
                usage=AIUsageMetrics(input_tokens=50, output_tokens=30, total_tokens=80),
                latency_ms=8.0,
                finish_reason="stop",
                structured_data=json.loads(valid_json),
            )

    m_reg = ModelRegistry(build_default_models())
    p_reg = ProviderRegistry()
    p_reg.register(gem_404)
    p_reg.register(_FakeOpenAIProvider())

    router = ModelRouter(
        provider_registry=p_reg,
        model_registry=m_reg,
        policy=ModelPolicyConfig(
            default_provider="gemini",
            default_model="gemini-3.6-flash",
            enable_fallback=True,
            max_transient_retries=2,
        ),
    )
    gen = GroundedAnswerGenerator(
        runtime=AIRuntime(
            provider_registry=p_reg,
            model_registry=m_reg,
            router=router,
            rate_limiter=InMemoryAIRateLimiter(60),
        )
    )
    res = await gen.generate(None, context_package=pkg, user_id=user_id)
    assert res.generation is not None
    assert res.generation.provider == "openai"
    assert res.generation.model == "gpt-4o-mini"
    assert [c.citation_id for c in res.verified_citations] == ["C1"]
    # Each Gemini candidate attempted once without retrying 404
    assert mock_gem.call_count == 5
