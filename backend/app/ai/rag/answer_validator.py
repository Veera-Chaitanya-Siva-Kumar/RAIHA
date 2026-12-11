"""Strict post-generation citation validation and malformed-output parsing."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from pydantic import BaseModel, Field, ValidationError

from app.ai.rag.exceptions import RAGMalformedOutputError
from app.ai.rag.schemas import (
    CitationReference,
    CitationValidationReport,
    CitationValidationStatus,
    GroundingStatus,
    RAGContextPackage,
    ValidatedClaim,
)
from app.ai.schemas.responses import AIGenerateResponse

_JSON_FENCE_RE = re.compile(
    r"^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$",
    re.DOTALL | re.IGNORECASE,
)
_INLINE_CITATION_BRACKET_RE = re.compile(
    r"\[(C\d+(?:\s*,\s*C\d+)*)\]", re.IGNORECASE
)


class _ModelClaim(BaseModel):
    statement: str
    citation_ids: list[str] = Field(default_factory=list)


class _ModelGroundedPayload(BaseModel):
    answer: str
    claims: list[_ModelClaim] = Field(default_factory=list)
    citation_ids: list[str] = Field(default_factory=list)
    insufficient_evidence: bool = False
    self_reported_confidence: str | None = None


@dataclass(frozen=True)
class ValidatedAnswerResult:
    answer: str
    insufficient_evidence: bool
    grounding_status: GroundingStatus
    model_self_reported_confidence: str | None
    claims: list[ValidatedClaim]
    verified_citations: list[CitationReference]
    validation: CitationValidationReport


_TRUNCATED_FINISH_REASONS = frozenset({"MAX_TOKENS", "LENGTH"})
_BLOCKED_FINISH_REASONS = frozenset(
    {
        "SAFETY",
        "RECITATION",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
        "MALFORMED_RESPONSE",
        "MODEL_ARMOR",
    }
)


class AnswerCitationValidator:
    """Validates model-emitted structured output strictly against RAGContextPackage."""

    @staticmethod
    def _normalize_finish_reason(finish_reason: str | None) -> str:
        if not finish_reason:
            return ""
        normalized = finish_reason.strip().upper()
        if normalized.startswith("FINISHREASON."):
            return normalized.split(".", 1)[1]
        if normalized.startswith("FINISH_REASON."):
            return normalized.split(".", 1)[1]
        return normalized

    @classmethod
    def parse_model_response(cls, response: AIGenerateResponse) -> _ModelGroundedPayload:
        norm_reason = cls._normalize_finish_reason(response.finish_reason)
        if norm_reason in _TRUNCATED_FINISH_REASONS:
            raise RAGMalformedOutputError(
                "Model output was truncated before completing valid structured JSON "
                f"(finish_reason={norm_reason}).",
                provider=response.provider,
                model=response.model,
            )
        if norm_reason in _BLOCKED_FINISH_REASONS:
            raise RAGMalformedOutputError(
                "Model terminated generation before completing grounded structured output "
                f"(finish_reason={norm_reason}).",
                provider=response.provider,
                model=response.model,
            )

        payload_data: object = response.structured_data
        if payload_data is None:
            raw_text = (response.content or "").strip()
            if not raw_text:
                raise RAGMalformedOutputError(
                    "Model returned an empty response for grounded answer generation.",
                    provider=response.provider,
                    model=response.model,
                )
            fenced = _JSON_FENCE_RE.match(raw_text)
            candidate_json = fenced.group(1).strip() if fenced else raw_text
            if not candidate_json.startswith("{"):
                # Attempt clean slice of outermost JSON object if surrounded by prose
                start = candidate_json.find("{")
                end = candidate_json.rfind("}")
                if start != -1 and end > start:
                    candidate_json = candidate_json[start : end + 1]
            try:
                payload_data = json.loads(candidate_json)
            except json.JSONDecodeError as exc:
                raise RAGMalformedOutputError(
                    "Model response could not be parsed as valid structured JSON.",
                    provider=response.provider,
                    model=response.model,
                ) from exc

        if not isinstance(payload_data, dict):
            raise RAGMalformedOutputError(
                "Model structured output must be a JSON object.",
                provider=response.provider,
                model=response.model,
            )

        try:
            parsed = _ModelGroundedPayload.model_validate(payload_data)
        except ValidationError as exc:
            raise RAGMalformedOutputError(
                "Model structured output failed grounded answer schema validation.",
                provider=response.provider,
                model=response.model,
            ) from exc

        if not parsed.answer.strip() and not parsed.insufficient_evidence:
            raise RAGMalformedOutputError(
                "Model returned a blank answer without setting insufficient_evidence.",
                provider=response.provider,
                model=response.model,
            )
        return parsed

    @staticmethod
    def _sanitize_answer_brackets(answer: str, valid_ids: set[str]) -> tuple[str, list[str]]:
        """Remove fabricated inline [Cxx] citation markers while preserving Markdown structure."""
        rejected_inline: list[str] = []
        line_removed = False

        def _replace(match: re.Match[str]) -> str:
            nonlocal line_removed
            raw_list = match.group(1)
            tokens = [tok.strip().upper() for tok in raw_list.split(",") if tok.strip()]
            kept: list[str] = []
            for tok in tokens:
                if tok in valid_ids:
                    if tok not in kept:
                        kept.append(tok)
                else:
                    line_removed = True
                    if tok not in rejected_inline:
                        rejected_inline.append(tok)
            return f"[{', '.join(kept)}]" if kept else ""

        cleaned_lines: list[str] = []
        in_code_fence = False
        for raw_line in answer.replace("\r\n", "\n").split("\n"):
            stripped_fence = raw_line.lstrip()
            if stripped_fence.startswith("```") or stripped_fence.startswith("~~~"):
                in_code_fence = not in_code_fence
                cleaned_lines.append(raw_line)
                continue

            if in_code_fence:
                cleaned_lines.append(raw_line)
                continue

            line_removed = False
            line = _INLINE_CITATION_BRACKET_RE.sub(_replace, raw_line)
            if line_removed:
                # Tidy spaces left behind by stripping invalid [Cxx] markers while preserving
                # leading list indentation and Markdown table alignment colons.
                line = re.sub(r"(?<=\S)[ \t]{2,}", " ", line)
                line = re.sub(r"(?<=[^\s|]) +([.,;:!?])", r"\1", line)
                line = line.rstrip()
            cleaned_lines.append(line)

        cleaned = "\n".join(cleaned_lines).strip()
        return cleaned, rejected_inline

    def validate(
        self,
        parsed: _ModelGroundedPayload,
        *,
        context_package: RAGContextPackage,
        retry_attempted: bool = False,
    ) -> ValidatedAnswerResult:
        valid_map = context_package.citation_map
        valid_ids = set(valid_map.keys())

        verified_ids_ordered: list[str] = []
        rejected_ids_ordered: list[str] = []
        warnings: list[str] = []

        def _record_verified(cid: str) -> None:
            if cid not in verified_ids_ordered:
                verified_ids_ordered.append(cid)

        def _record_rejected(cid: str) -> None:
            if cid not in rejected_ids_ordered:
                rejected_ids_ordered.append(cid)

        # 1. Validate inline [Cxx] tags in answer text
        sanitized_answer, inline_rejected = self._sanitize_answer_brackets(
            parsed.answer, valid_ids
        )
        for bad_cid in inline_rejected:
            _record_rejected(bad_cid)
        for m in _INLINE_CITATION_BRACKET_RE.finditer(parsed.answer):
            for tok in m.group(1).split(","):
                norm = tok.strip().upper()
                if norm in valid_ids:
                    _record_verified(norm)

        # 2. Validate per-claim citations strictly against context_package.citation_map
        validated_claims: list[ValidatedClaim] = []
        unsupported_claims_count = 0
        for raw_claim in parsed.claims:
            stmt = raw_claim.statement.strip()
            if not stmt:
                continue
            c_verified: list[str] = []
            c_rejected: list[str] = []
            for raw_cid in raw_claim.citation_ids:
                norm = raw_cid.strip().upper()
                if not norm:
                    continue
                if norm in valid_ids:
                    if norm not in c_verified:
                        c_verified.append(norm)
                    _record_verified(norm)
                else:
                    if norm not in c_rejected:
                        c_rejected.append(norm)
                    _record_rejected(norm)
            is_supported = len(c_verified) > 0
            if not is_supported:
                unsupported_claims_count += 1
            validated_claims.append(
                ValidatedClaim(
                    statement=stmt,
                    verified_citation_ids=c_verified,
                    rejected_citation_ids=c_rejected,
                    supported=is_supported,
                )
            )

        # 3. Validate top-level citation_ids list
        for raw_cid in parsed.citation_ids:
            norm = raw_cid.strip().upper()
            if not norm:
                continue
            if norm in valid_ids:
                _record_verified(norm)
            else:
                _record_rejected(norm)

        if rejected_ids_ordered:
            warnings.append(
                f"Removed unverified citation IDs not present in retrieved context: {', '.join(rejected_ids_ordered)}."
            )
        if unsupported_claims_count > 0 and not parsed.insufficient_evidence:
            warnings.append(
                f"{unsupported_claims_count} generated claim(s) lacked verified supporting citations."
            )

        has_missing_all_citations = (
            not parsed.insufficient_evidence and len(verified_ids_ordered) == 0
        )
        if has_missing_all_citations:
            warnings.append(
                "Model response contained zero verified supporting citations and cannot be treated as grounded."
            )

        effective_insufficient = bool(
            parsed.insufficient_evidence or has_missing_all_citations
        )
        has_issues = bool(
            rejected_ids_ordered
            or (unsupported_claims_count > 0 and not parsed.insufficient_evidence)
            or has_missing_all_citations
        )

        if has_issues:
            status = (
                CitationValidationStatus.INSUFFICIENT_EVIDENCE
                if has_missing_all_citations and not parsed.answer.strip()
                else CitationValidationStatus.SANITIZED
            )
        elif effective_insufficient:
            status = CitationValidationStatus.INSUFFICIENT_EVIDENCE
        else:
            status = CitationValidationStatus.VALID

        if effective_insufficient:
            grounding_status = GroundingStatus.INSUFFICIENT_EVIDENCE
        elif has_issues:
            grounding_status = GroundingStatus.PARTIALLY_GROUNDED
        else:
            grounding_status = GroundingStatus.GROUNDED

        verified_citations = [valid_map[cid] for cid in verified_ids_ordered]

        # Never trust arbitrary confidence values; normalize optional qualitative label
        raw_conf = (parsed.self_reported_confidence or "").strip().lower()
        clean_conf = raw_conf if raw_conf in {"low", "medium", "high"} else None

        final_answer = (
            sanitized_answer
            if sanitized_answer
            else "The retrieved documents do not contain enough verified information to answer this question."
        )

        return ValidatedAnswerResult(
            answer=final_answer,
            insufficient_evidence=effective_insufficient,
            grounding_status=grounding_status,
            model_self_reported_confidence=clean_conf,
            claims=validated_claims,
            verified_citations=verified_citations,
            validation=CitationValidationReport(
                status=status,
                has_issues=has_issues,
                verified_citation_ids=verified_ids_ordered,
                rejected_citation_ids=rejected_ids_ordered,
                unsupported_claims_count=unsupported_claims_count,
                total_claims_count=len(validated_claims),
                warnings=warnings,
                retry_attempted=retry_attempted,
            ),
        )
