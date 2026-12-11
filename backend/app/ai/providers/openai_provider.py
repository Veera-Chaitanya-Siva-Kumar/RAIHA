import json
import time
from collections.abc import AsyncIterator
from typing import Any

import openai
from openai import AsyncOpenAI

from app.ai.core.capabilities import AICapability
from app.ai.core.exceptions import (
    InvalidAIRequestError,
    ProviderAuthenticationError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.ai.providers.base import BaseLLMProvider
from app.ai.schemas.requests import AIGenerateRequest
from app.ai.schemas.responses import AIGenerateResponse, AIToolCall, AIUsageMetrics
from app.ai.schemas.streaming import AIStreamEvent


class OpenAIProvider(BaseLLMProvider):
    """Official OpenAI SDK adapter for RAIHA AI Core."""

    provider_id = "openai"
    display_name = "OpenAI"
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
        self._client = (
            AsyncOpenAI(api_key=api_key, timeout=timeout_seconds, max_retries=0)
            if api_key
            else None
        )

    def is_configured(self) -> bool:
        return bool(self._api_key and self._client is not None)

    def _get_client(self) -> AsyncOpenAI:
        self.ensure_configured()
        assert self._client is not None
        return self._client

    def _translate_error(self, exc: Exception, model: str) -> Exception:
        if isinstance(exc, openai.AuthenticationError):
            return ProviderAuthenticationError(
                "OpenAI authentication failed. Verify server credentials.",
                provider=self.provider_id,
                model=model,
            )
        if isinstance(exc, openai.RateLimitError):
            return ProviderRateLimitError(
                "OpenAI rate limit reached.",
                provider=self.provider_id,
                model=model,
            )
        if isinstance(exc, openai.APITimeoutError):
            return ProviderTimeoutError(
                "OpenAI request timed out.",
                provider=self.provider_id,
                model=model,
            )
        if isinstance(exc, openai.BadRequestError):
            return InvalidAIRequestError(
                f"OpenAI rejected the request: {exc.message}",
                provider=self.provider_id,
                model=model,
            )
        if isinstance(exc, (openai.APIConnectionError, openai.InternalServerError)):
            return ProviderUnavailableError(
                "OpenAI service is temporarily unavailable.",
                provider=self.provider_id,
                model=model,
            )
        return ProviderUnavailableError(
            "OpenAI execution failed.",
            provider=self.provider_id,
            model=model,
        )

    async def generate(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AIGenerateResponse:
        client = self._get_client()
        started = time.perf_counter()

        kwargs: dict[str, Any] = {
            "model": provider_model_id,
            "messages": self.build_messages_with_system(request),
        }
        if request.temperature is not None:
            kwargs["temperature"] = request.temperature
        if request.max_output_tokens is not None:
            kwargs["max_tokens"] = request.max_output_tokens

        try:
            completion = await client.chat.completions.create(**kwargs)
        except Exception as exc:
            raise self._translate_error(exc, provider_model_id) from exc

        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        choice = completion.choices[0]
        usage = AIUsageMetrics(
            input_tokens=completion.usage.prompt_tokens if completion.usage else None,
            output_tokens=completion.usage.completion_tokens if completion.usage else None,
            total_tokens=completion.usage.total_tokens if completion.usage else None,
        )

        return AIGenerateResponse(
            request_id=request_id,
            content=choice.message.content or "",
            provider=self.provider_id,
            model=provider_model_id,
            logical_model=request.model,
            task_type=request.task_type,
            usage=usage,
            latency_ms=latency_ms,
            finish_reason=choice.finish_reason,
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

        kwargs: dict[str, Any] = {
            "model": provider_model_id,
            "messages": self.build_messages_with_system(request),
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": request.structured_output.schema_name,
                    "schema": request.structured_output.json_schema,
                    "strict": request.structured_output.strict,
                },
            },
        }
        if request.temperature is not None:
            kwargs["temperature"] = request.temperature
        if request.max_output_tokens is not None:
            kwargs["max_tokens"] = request.max_output_tokens

        try:
            completion = await client.chat.completions.create(**kwargs)
        except Exception as exc:
            raise self._translate_error(exc, provider_model_id) from exc

        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        choice = completion.choices[0]
        raw_content = choice.message.content or ""
        try:
            parsed = json.loads(raw_content) if raw_content else None
        except json.JSONDecodeError:
            parsed = None

        usage = AIUsageMetrics(
            input_tokens=completion.usage.prompt_tokens if completion.usage else None,
            output_tokens=completion.usage.completion_tokens if completion.usage else None,
            total_tokens=completion.usage.total_tokens if completion.usage else None,
        )

        return AIGenerateResponse(
            request_id=request_id,
            content=raw_content,
            provider=self.provider_id,
            model=provider_model_id,
            logical_model=request.model,
            task_type=request.task_type,
            usage=usage,
            latency_ms=latency_ms,
            finish_reason=choice.finish_reason,
            structured_data=parsed,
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

        tools_payload = [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            }
            for tool in request.tools
        ]

        kwargs: dict[str, Any] = {
            "model": provider_model_id,
            "messages": self.build_messages_with_system(request),
            "tools": tools_payload,
        }
        if request.temperature is not None:
            kwargs["temperature"] = request.temperature
        if request.max_output_tokens is not None:
            kwargs["max_tokens"] = request.max_output_tokens

        try:
            completion = await client.chat.completions.create(**kwargs)
        except Exception as exc:
            raise self._translate_error(exc, provider_model_id) from exc

        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        choice = completion.choices[0]
        calls: list[AIToolCall] = []
        for tc in choice.message.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append(
                AIToolCall(id=tc.id, name=tc.function.name, arguments=args)
            )

        usage = AIUsageMetrics(
            input_tokens=completion.usage.prompt_tokens if completion.usage else None,
            output_tokens=completion.usage.completion_tokens if completion.usage else None,
            total_tokens=completion.usage.total_tokens if completion.usage else None,
        )

        return AIGenerateResponse(
            request_id=request_id,
            content=choice.message.content or "",
            provider=self.provider_id,
            model=provider_model_id,
            logical_model=request.model,
            task_type=request.task_type,
            usage=usage,
            latency_ms=latency_ms,
            finish_reason=choice.finish_reason,
            tool_calls=calls,
        )

    async def stream(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AsyncIterator[AIStreamEvent]:
        client = self._get_client()

        kwargs: dict[str, Any] = {
            "model": provider_model_id,
            "messages": self.build_messages_with_system(request),
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if request.temperature is not None:
            kwargs["temperature"] = request.temperature
        if request.max_output_tokens is not None:
            kwargs["max_tokens"] = request.max_output_tokens

        try:
            stream = await client.chat.completions.create(**kwargs)
        except Exception as exc:
            raise self._translate_error(exc, provider_model_id) from exc

        yield AIStreamEvent(
            event="message_start",
            request_id=request_id,
            provider=self.provider_id,
            model=provider_model_id,
        )

        finish_reason: str | None = None
        try:
            async for chunk in stream:
                if chunk.choices:
                    delta_text = chunk.choices[0].delta.content
                    if delta_text:
                        yield AIStreamEvent(
                            event="content_delta",
                            request_id=request_id,
                            provider=self.provider_id,
                            model=provider_model_id,
                            delta=delta_text,
                        )
                    if chunk.choices[0].finish_reason:
                        finish_reason = chunk.choices[0].finish_reason

                if getattr(chunk, "usage", None):
                    yield AIStreamEvent(
                        event="usage",
                        request_id=request_id,
                        provider=self.provider_id,
                        model=provider_model_id,
                        usage=AIUsageMetrics(
                            input_tokens=chunk.usage.prompt_tokens,
                            output_tokens=chunk.usage.completion_tokens,
                            total_tokens=chunk.usage.total_tokens,
                        ),
                    )
        except Exception as exc:
            raise self._translate_error(exc, provider_model_id) from exc
        finally:
            close_fn = getattr(stream, "close", None)
            if callable(close_fn):
                res = close_fn()
                if hasattr(res, "__await__"):
                    await res

        yield AIStreamEvent(
            event="message_end",
            request_id=request_id,
            provider=self.provider_id,
            model=provider_model_id,
            finish_reason=finish_reason or "stop",
        )
