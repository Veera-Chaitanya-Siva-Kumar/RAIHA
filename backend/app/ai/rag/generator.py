"""Grounded answer generator orchestrating AIRuntime calls & post-generation citation validation."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.orm import Session

from app.ai.core.capabilities import TaskProfile
from app.ai.core.exceptions import UnsupportedCapabilityError
from app.ai.core.runtime import AIRuntime, get_ai_runtime
from app.ai.rag.answer_validator import AnswerCitationValidator, ValidatedAnswerResult
from app.ai.rag.exceptions import RAGMalformedOutputError
from app.ai.rag.prompts import (
    GROUNDED_RESPONSE_JSON_SCHEMA,
    GROUNDED_SYSTEM_PROMPT,
    build_grounded_user_prompt,
)
from app.ai.rag.schemas import (
    CitationValidationReport,
    CitationValidationStatus,
    GroundingStatus,
    RAGAnswerResponse,
    RAGContextPackage,
    RAGGenerationMetadata,
)
from app.ai.schemas.requests import (
    AIGenerateRequest,
    AIMessage,
    AIStructuredOutputConfig,
)
from app.ai.schemas.responses import AIGenerateResponse

logger = logging.getLogger("raiha.ai.rag.generator")


class GroundedAnswerGenerator:
    """Generates strictly source-grounded answers through existing AIRuntime."""

    def __init__(
        self,
        *,
        runtime: AIRuntime | None = None,
        validator: AnswerCitationValidator | None = None,
        retry_on_citation_issues: bool = True,
    ) -> None:
        self.runtime = runtime or get_ai_runtime()
        self.validator = validator or AnswerCitationValidator()
        self.retry_on_citation_issues = retry_on_citation_issues

    @staticmethod
    def _build_insufficient_evidence_response(
        context_package: RAGContextPackage,
    ) -> RAGAnswerResponse:
        reasons: list[str] = []
        if context_package.budget.truncated_by_budget and context_package.budget.included_chunks_count == 0:
            reasons.append("Retrieved chunks exceeded the configured context token budget.")
        elif (
            context_package.reranking is not None
            and context_package.reranking.filtered_out_count > 0
            and context_package.budget.included_chunks_count == 0
        ):
            reasons.append("Retrieved chunks fell below relevance threshold filters.")
        else:
            reasons.append("No matching authorized document chunks were retrieved.")

        return RAGAnswerResponse(
            question=context_package.question,
            answer=(
                "I do not have enough verified information in your authorized documents "
                "to answer this question."
            ),
            insufficient_evidence=True,
            grounding_status=GroundingStatus.INSUFFICIENT_EVIDENCE,
            model_self_reported_confidence=None,
            claims=[],
            verified_citations=[],
            validation=CitationValidationReport(
                status=CitationValidationStatus.INSUFFICIENT_EVIDENCE,
                has_issues=False,
                verified_citation_ids=[],
                rejected_citation_ids=[],
                unsupported_claims_count=0,
                total_claims_count=0,
                warnings=reasons,
                retry_attempted=False,
            ),
            generation=None,
            budget=context_package.budget,
            reranking=context_package.reranking,
        )

    def _supports_structured_output(
        self,
        *,
        provider: str | None,
        model: str | None,
    ) -> bool:
        probe = AIGenerateRequest(
            messages=[AIMessage(role="user", content="probe")],
            provider=provider,
            model=model,
            task_type=TaskProfile.STRUCTURED_OUTPUT,
            structured_output=AIStructuredOutputConfig(
                schema_name="GroundedRAGAnswer",
                json_schema=GROUNDED_RESPONSE_JSON_SCHEMA,
            ),
        )
        try:
            self.runtime.router.resolve_candidates(probe, streaming=False)
            return True
        except UnsupportedCapabilityError:
            return False

    def _build_ai_request(
        self,
        *,
        context_package: RAGContextPackage,
        use_structured_output: bool,
        strict_retry: bool,
        retry_reason: str | None = None,
        provider: str | None,
        model: str | None,
        temperature: float | None,
        max_output_tokens: int | None,
    ) -> AIGenerateRequest:
        user_prompt = build_grounded_user_prompt(
            question=context_package.question,
            context_package=context_package,
            include_json_schema_instructions=not use_structured_output,
            strict_retry=strict_retry,
            retry_reason=retry_reason,
        )
        effective_temp = 0.0 if temperature is None else temperature
        effective_max_tokens = 2500 if max_output_tokens is None else max_output_tokens

        return AIGenerateRequest(
            messages=[AIMessage(role="user", content=user_prompt)],
            system_instruction=GROUNDED_SYSTEM_PROMPT,
            provider=provider,
            model=model,
            task_type=(
                TaskProfile.STRUCTURED_OUTPUT
                if use_structured_output
                else TaskProfile.DEFAULT_CHAT
            ),
            temperature=effective_temp,
            max_output_tokens=effective_max_tokens,
            structured_output=(
                AIStructuredOutputConfig(
                    schema_name="GroundedRAGAnswer",
                    json_schema=GROUNDED_RESPONSE_JSON_SCHEMA,
                    strict=True,
                )
                if use_structured_output
                else None
            ),
        )

    @staticmethod
    def _generation_metadata(response: AIGenerateResponse) -> RAGGenerationMetadata:
        return RAGGenerationMetadata(
            provider=response.provider,
            model=response.model,
            logical_model=response.logical_model,
            request_id=response.request_id,
            latency_ms=response.latency_ms,
            finish_reason=response.finish_reason,
            usage=response.usage,
        )

    async def generate(
        self,
        db: Session | None,
        *,
        context_package: RAGContextPackage,
        user_id: uuid.UUID,
        provider: str | None = None,
        model: str | None = None,
        temperature: float | None = None,
        max_output_tokens: int | None = None,
        request_id: str | None = None,
    ) -> RAGAnswerResponse:
        """Generate grounded answer via AIRuntime and validate all citations against context."""
        if not context_package.included_chunks:
            logger.debug(
                "RAG generation skipped due to empty context (user_id=%s)", user_id
            )
            return self._build_insufficient_evidence_response(context_package)

        use_structured = self._supports_structured_output(
            provider=provider, model=model
        )
        base_id = (request_id or uuid.uuid4().hex)[:54]

        first_req = self._build_ai_request(
            context_package=context_package,
            use_structured_output=use_structured,
            strict_retry=False,
            provider=provider,
            model=model,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )
        first_ai_res = await self.runtime.router.generate(
            first_req,
            user_id=user_id,
            db=db,
            request_id=f"{base_id}-gen",
        )

        needs_retry = False
        retry_reason: str | None = None
        first_result: ValidatedAnswerResult | None = None
        last_ai_res = first_ai_res

        try:
            parsed = self.validator.parse_model_response(first_ai_res)
            first_result = self.validator.validate(
                parsed, context_package=context_package, retry_attempted=False
            )
            if (
                first_result.validation.rejected_citation_ids
                or (
                    not first_result.insufficient_evidence
                    and len(first_result.verified_citations) == 0
                )
            ):
                needs_retry = True
                retry_reason = "invalid_citations"
        except RAGMalformedOutputError:
            if not self.retry_on_citation_issues:
                raise
            needs_retry = True
            retry_reason = "malformed_json"

        final_result: ValidatedAnswerResult
        if needs_retry and self.retry_on_citation_issues:
            retry_req = self._build_ai_request(
                context_package=context_package,
                use_structured_output=use_structured,
                strict_retry=True,
                retry_reason=retry_reason,
                provider=provider,
                model=model,
                temperature=temperature,
                max_output_tokens=max_output_tokens,
            )
            retry_ai_res = await self.runtime.router.generate(
                retry_req,
                user_id=user_id,
                db=db,
                request_id=f"{base_id}-rt",
            )
            last_ai_res = retry_ai_res
            retry_parsed = self.validator.parse_model_response(retry_ai_res)
            final_result = self.validator.validate(
                retry_parsed,
                context_package=context_package,
                retry_attempted=True,
            )
        else:
            assert first_result is not None
            final_result = first_result

        logger.debug(
            "RAG answer validated (user_id=%s, provider=%s, model=%s, grounding=%s, verified=%d, rejected=%d)",
            user_id,
            last_ai_res.provider,
            last_ai_res.model,
            final_result.grounding_status.value,
            len(final_result.verified_citations),
            len(final_result.validation.rejected_citation_ids),
        )

        return RAGAnswerResponse(
            question=context_package.question,
            answer=final_result.answer,
            insufficient_evidence=final_result.insufficient_evidence,
            grounding_status=final_result.grounding_status,
            model_self_reported_confidence=final_result.model_self_reported_confidence,
            claims=final_result.claims,
            verified_citations=final_result.verified_citations,
            validation=final_result.validation,
            generation=self._generation_metadata(last_ai_res),
            budget=context_package.budget,
            reranking=context_package.reranking,
        )
