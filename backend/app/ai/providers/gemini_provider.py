import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from app.ai.core.capabilities import AICapability
from app.ai.core.exceptions import (
    InvalidAIRequestError,
    ModelNotFoundError,
    ProviderAuthenticationError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.ai.providers.base import BaseLLMProvider
from app.ai.schemas.requests import AIGenerateRequest
from app.ai.schemas.responses import AIGenerateResponse, AIToolCall, AIUsageMetrics
from app.ai.schemas.streaming import AIStreamEvent


class GeminiProvider(BaseLLMProvider):
    """Official Google GenAI SDK adapter for RAIHA AI Core."""

    provider_id = "gemini"
    display_name = "Google Gemini"
    supported_capabilities = frozenset(
        {
            AICapability.TEXT_GENERATION,
            AICapability.STREAMING,
            AICapability.STRUCTURED_OUTPUT,
            AICapability.TOOL_CALLING,
            AICapability.SYSTEM_INSTRUCTIONS,
            AICapability.USAGE_REPORTING,
        }
    )

    def __init__(self, *, api_key: str | None, timeout_seconds: float = 60.0) -> None:
        self._api_key = api_key
        self._timeout = timeout_seconds
        if api_key:
            timeout_ms = max(1000, int(timeout_seconds * 1000))
            http_opts = types.HttpOptions(
                timeout=timeout_ms,
                retry_options=types.HttpRetryOptions(attempts=1),
            )
            self._client = genai.Client(api_key=api_key, http_options=http_opts)
        else:
            self._client = None

    def is_configured(self) -> bool:
        return bool(self._api_key and self._client is not None)

    def _get_client(self) -> genai.Client:
        self.ensure_configured()
        assert self._client is not None
        return self._client

    def _translate_error(self, exc: Exception, model: str) -> Exception:
        if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
            return ProviderTimeoutError(
                "Gemini request timed out.",
                provider=self.provider_id,
                model=model,
            )
        if isinstance(exc, genai_errors.APIError):
            code = getattr(exc, "code", None)
            if code in (401, 403):
                return ProviderAuthenticationError(
                    "Gemini authentication failed. Verify server credentials.",
                    provider=self.provider_id,
                    model=model,
                )
            if code == 429:
                return ProviderRateLimitError(
                    "Gemini rate limit reached.",
                    provider=self.provider_id,
                    model=model,
                )
            if code == 404:
                return ModelNotFoundError(
                    "Requested Gemini model is unavailable or unsupported for this account.",
                    provider=self.provider_id,
                    model=model,
                )
            if code in (400, 422):
                return InvalidAIRequestError(
                    f"Gemini rejected the request (status {code}).",
                    provider=self.provider_id,
                    model=model,
                )
            return ProviderUnavailableError(
                "Gemini service is temporarily unavailable.",
                provider=self.provider_id,
                model=model,
            )
        return ProviderUnavailableError(
            "Gemini execution failed.",
            provider=self.provider_id,
            model=model,
        )

    @staticmethod
    def _build_contents_and_system(
        request: AIGenerateRequest,
    ) -> tuple[list[types.Content], str | None]:
        system_parts: list[str] = []
        if request.system_instruction:
            system_parts.append(request.system_instruction)

        contents: list[types.Content] = []
        for msg in request.messages:
            if msg.role == "system":
                system_parts.append(msg.content)
                continue
            mapped_role = "model" if msg.role == "assistant" else "user"
            contents.append(
                types.Content(
                    role=mapped_role,
                    parts=[types.Part.from_text(text=msg.content)],
                )
            )

        merged_system = "\n\n".join(system_parts) if system_parts else None
        return contents, merged_system

    @staticmethod
    def _extract_finish_reason(response: Any) -> str | None:
        candidates = getattr(response, "candidates", None)
        if not candidates:
            return None
        raw_reason = getattr(candidates[0], "finish_reason", None)
        if raw_reason is None:
            return None
        value = getattr(raw_reason, "value", None)
        text = str(value) if value is not None else str(raw_reason)
        if text.startswith("FinishReason."):
            return text.split(".", 1)[1]
        return text

    @staticmethod
    def _extract_text(response: Any) -> str:
        candidates = getattr(response, "candidates", None) or []
        if candidates:
            content = getattr(candidates[0], "content", None)
            parts = getattr(content, "parts", None) or []
            text_parts = [
                part_text
                for part in parts
                if not getattr(part, "thought", False)
                for part_text in (getattr(part, "text", None),)
                if isinstance(part_text, str) and part_text
            ]
            if text_parts:
                return "".join(text_parts)
        return getattr(response, "text", None) or ""

    @staticmethod
    def _extract_metadata(
        response: Any, finish_reason: str | None
    ) -> dict[str, Any]:
        metadata: dict[str, Any] = {}
        meta = getattr(response, "usage_metadata", None)
        thoughts_tokens = getattr(meta, "thoughts_token_count", None) if meta else None
        if thoughts_tokens is not None:
            metadata["thoughts_tokens"] = thoughts_tokens
        candidates = getattr(response, "candidates", None)
        if candidates is not None:
            metadata["candidate_count"] = len(candidates)
        if finish_reason is not None:
            metadata["finish_reason"] = finish_reason
        return metadata

    @staticmethod
    def _structured_thinking_config(
        provider_model_id: str,
    ) -> types.ThinkingConfig | None:
        # Gemini Flash / Hydrogen thinking tokens share max_output_tokens; bounding thinking
        # prevents internal thoughts from starving grounded structured JSON outputs.
        # Flash-Lite models reject thinking_budget=0 with 400 INVALID_ARGUMENT.
        lower_id = provider_model_id.lower()
        if ("flash" in lower_id and "lite" not in lower_id) or "hydrogen" in lower_id:
            return types.ThinkingConfig(thinking_budget=0)
        return None
    @staticmethod
    def _extract_usage(response: Any) -> AIUsageMetrics:
        meta = getattr(response, "usage_metadata", None)
        if not meta:
            return AIUsageMetrics()
        return AIUsageMetrics(
            input_tokens=getattr(meta, "prompt_token_count", None),
            output_tokens=getattr(meta, "candidates_token_count", None),
            total_tokens=getattr(meta, "total_token_count", None),
        )

    @staticmethod
    def _effective_temperature(
        request: AIGenerateRequest, provider_model_id: str
    ) -> float | None:
        # Gemini 4 Hydrogen ignores custom sampling parameters on the server
        if provider_model_id.startswith("gemini-4"):
            return None
        return request.temperature

    async def generate(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AIGenerateResponse:
        client = self._get_client()
        started = time.perf_counter()
        contents, system_instruction = self._build_contents_and_system(request)

        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=self._effective_temperature(request, provider_model_id),
            max_output_tokens=request.max_output_tokens,
        )

        try:
            response = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=provider_model_id,
                    contents=contents,
                    config=config,
                ),
                timeout=self._timeout,
            )
        except Exception as exc:
            raise self._translate_error(exc, provider_model_id) from exc

        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        finish_reason = self._extract_finish_reason(response)

        return AIGenerateResponse(
            request_id=request_id,
            content=self._extract_text(response),
            provider=self.provider_id,
            model=provider_model_id,
            logical_model=request.model,
            task_type=request.task_type,
            usage=self._extract_usage(response),
            latency_ms=latency_ms,
            finish_reason=finish_reason,
            metadata=self._extract_metadata(response, finish_reason),
        )

    async def generate_structured(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AIGenerateResponse:
        self.ensure_capability(AICapability.STRUCTURED_OUTPUT)
        if request.structured_output is None:
            raise InvalidAIRequestError(
                "structured_output configuration is required.",
                provider=self.provider_id,
                model=provider_model_id,
            )

        client = self._get_client()
        started = time.perf_counter()
        contents, system_instruction = self._build_contents_and_system(request)

        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=self._effective_temperature(request, provider_model_id),
            max_output_tokens=request.max_output_tokens,
            response_mime_type="application/json",
            response_json_schema=request.structured_output.json_schema,
            thinking_config=self._structured_thinking_config(provider_model_id),
        )

        try:
            response = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=provider_model_id,
                    contents=contents,
                    config=config,
                ),
                timeout=self._timeout,
            )
        except Exception as exc:
            raise self._translate_error(exc, provider_model_id) from exc

        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        finish_reason = self._extract_finish_reason(response)
        raw_text = self._extract_text(response)
        incomplete_reasons = {
            "MAX_TOKENS",
            "LENGTH",
            "SAFETY",
            "RECITATION",
            "BLOCKLIST",
            "PROHIBITED_CONTENT",
            "SPII",
            "MALFORMED_RESPONSE",
            "MODEL_ARMOR",
        }
        if finish_reason and finish_reason.upper() in incomplete_reasons:
            parsed = None
        else:
            try:
                parsed = json.loads(raw_text) if raw_text else None
            except json.JSONDecodeError:
                parsed = None

        return AIGenerateResponse(
            request_id=request_id,
            content=raw_text,
            provider=self.provider_id,
            model=provider_model_id,
            logical_model=request.model,
            task_type=request.task_type,
            usage=self._extract_usage(response),
            latency_ms=latency_ms,
            finish_reason=finish_reason,
            structured_data=parsed,
            metadata=self._extract_metadata(response, finish_reason),
        )

    async def generate_with_tools(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AIGenerateResponse:
        self.ensure_capability(AICapability.TOOL_CALLING)
        if not request.tools:
            raise InvalidAIRequestError(
                "At least one tool definition is required.",
                provider=self.provider_id,
                model=provider_model_id,
            )

        client = self._get_client()
        started = time.perf_counter()
        contents, system_instruction = self._build_contents_and_system(request)

        declarations = [
            types.FunctionDeclaration(
                name=t.name,
                description=t.description,
                parameters_json_schema=t.parameters,
            )
            for t in request.tools
        ]
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=self._effective_temperature(request, provider_model_id),
            max_output_tokens=request.max_output_tokens,
            tools=[types.Tool(function_declarations=declarations)],
            thinking_config=self._structured_thinking_config(provider_model_id),
        )

        try:
            response = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=provider_model_id,
                    contents=contents,
                    config=config,
                ),
                timeout=self._timeout,
            )
        except Exception as exc:
            raise self._translate_error(exc, provider_model_id) from exc

        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        calls: list[AIToolCall] = []
        for fc in getattr(response, "function_calls", None) or []:
            calls.append(
                AIToolCall(
                    id=getattr(fc, "id", None),
                    name=fc.name,
                    arguments=dict(fc.args or {}),
                )
            )

        finish_reason = self._extract_finish_reason(response)
        return AIGenerateResponse(
            request_id=request_id,
            content=self._extract_text(response),
            provider=self.provider_id,
            model=provider_model_id,
            logical_model=request.model,
            task_type=request.task_type,
            usage=self._extract_usage(response),
            latency_ms=latency_ms,
            finish_reason=finish_reason,
            tool_calls=calls,
            metadata=self._extract_metadata(response, finish_reason),
        )

    async def stream(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AsyncIterator[AIStreamEvent]:
        client = self._get_client()
        contents, system_instruction = self._build_contents_and_system(request)

        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=self._effective_temperature(request, provider_model_id),
            max_output_tokens=request.max_output_tokens,
        )

        try:
            response_stream = await asyncio.wait_for(
                client.aio.models.generate_content_stream(
                    model=provider_model_id,
                    contents=contents,
                    config=config,
                ),
                timeout=self._timeout,
            )
        except Exception as exc:
            raise self._translate_error(exc, provider_model_id) from exc

        yield AIStreamEvent(
            event="message_start",
            request_id=request_id,
            provider=self.provider_id,
            model=provider_model_id,
        )

        last_usage: AIUsageMetrics | None = None
        finish_reason: str | None = None

        try:
            stream_iter = response_stream.__aiter__()
            while True:
                try:
                    chunk = await asyncio.wait_for(
                        stream_iter.__anext__(),
                        timeout=self._timeout,
                    )
                except StopAsyncIteration:
                    break
                text = self._extract_text(chunk)
                if text:
                    yield AIStreamEvent(
                        event="content_delta",
                        request_id=request_id,
                        provider=self.provider_id,
                        model=provider_model_id,
                        delta=text,
                    )
                usage = self._extract_usage(chunk)
                if usage.total_tokens is not None or usage.output_tokens is not None:
                    last_usage = usage
                chunk_reason = self._extract_finish_reason(chunk)
                if chunk_reason is not None:
                    finish_reason = chunk_reason
        except Exception as exc:
            raise self._translate_error(exc, provider_model_id) from exc
        finally:
            aclose = getattr(response_stream, "aclose", None)
            if callable(aclose):
                await aclose()

        if last_usage is not None:
            yield AIStreamEvent(
                event="usage",
                request_id=request_id,
                provider=self.provider_id,
                model=provider_model_id,
                usage=last_usage,
            )

        yield AIStreamEvent(
            event="message_end",
            request_id=request_id,
            provider=self.provider_id,
            model=provider_model_id,
            finish_reason=finish_reason or "stop",
        )
