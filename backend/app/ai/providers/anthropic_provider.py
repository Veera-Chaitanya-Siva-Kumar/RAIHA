import time
from collections.abc import AsyncIterator
from typing import Any

import anthropic
from anthropic import AsyncAnthropic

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


class AnthropicProvider(BaseLLMProvider):
    """Official Anthropic SDK adapter for RAIHA AI Core."""

    provider_id = "anthropic"
    display_name = "Anthropic Claude"
    supported_capabilities = frozenset(
        {
            AICapability.TEXT_GENERATION,
            AICapability.STREAMING,
            AICapability.TOOL_CALLING,
            AICapability.SYSTEM_INSTRUCTIONS,
            AICapability.USAGE_REPORTING,
        }
    )

    def __init__(self, *, api_key: str | None, timeout_seconds: float = 60.0) -> None:
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._client = (
            AsyncAnthropic(api_key=api_key, timeout=timeout_seconds, max_retries=0)
            if api_key
            else None
        )

    def is_configured(self) -> bool:
        return bool(self._api_key and self._client is not None)

    def _get_client(self) -> AsyncAnthropic:
        self.ensure_configured()
        assert self._client is not None
        return self._client

    def _translate_error(self, exc: Exception, model: str) -> Exception:
        if isinstance(exc, anthropic.AuthenticationError):
            return ProviderAuthenticationError(
                "Anthropic authentication failed. Verify server credentials.",
                provider=self.provider_id,
                model=model,
            )
        if isinstance(exc, anthropic.RateLimitError):
            return ProviderRateLimitError(
                "Anthropic rate limit reached.",
                provider=self.provider_id,
                model=model,
            )
        if isinstance(exc, anthropic.APITimeoutError):
            return ProviderTimeoutError(
                "Anthropic request timed out.",
                provider=self.provider_id,
                model=model,
            )
        if isinstance(exc, anthropic.BadRequestError):
            return InvalidAIRequestError(
                f"Anthropic rejected the request: {exc.message}",
                provider=self.provider_id,
                model=model,
            )
        if isinstance(exc, (anthropic.APIConnectionError, anthropic.InternalServerError)):
            return ProviderUnavailableError(
                "Anthropic service is temporarily unavailable.",
                provider=self.provider_id,
                model=model,
            )
        return ProviderUnavailableError(
            "Anthropic execution failed.",
            provider=self.provider_id,
            model=model,
        )

    @staticmethod
    def _build_anthropic_messages(
        request: AIGenerateRequest,
    ) -> tuple[list[dict[str, str]], str | None]:
        system_parts: list[str] = []
        if request.system_instruction:
            system_parts.append(request.system_instruction)

        messages: list[dict[str, str]] = []
        for msg in request.messages:
            if msg.role == "system":
                system_parts.append(msg.content)
                continue
            role = "assistant" if msg.role == "assistant" else "user"
            messages.append({"role": role, "content": msg.content})

        merged_system = "\n\n".join(system_parts) if system_parts else None
        return messages, merged_system

    @staticmethod
    def _extract_text_and_tools(content_blocks: list[Any]) -> tuple[str, list[AIToolCall]]:
        texts: list[str] = []
        calls: list[AIToolCall] = []
        for block in content_blocks:
            block_type = getattr(block, "type", None)
            if block_type == "text":
                texts.append(getattr(block, "text", ""))
            elif block_type == "tool_use":
                calls.append(
                    AIToolCall(
                        id=getattr(block, "id", None),
                        name=getattr(block, "name", ""),
                        arguments=dict(getattr(block, "input", {}) or {}),
                    )
                )
        return "".join(texts), calls

    async def generate(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AIGenerateResponse:
        client = self._get_client()
        started = time.perf_counter()
        messages, system_prompt = self._build_anthropic_messages(request)

        kwargs: dict[str, Any] = {
            "model": provider_model_id,
            "max_tokens": request.max_output_tokens or 1024,
            "messages": messages,
        }
        if system_prompt:
            kwargs["system"] = system_prompt
        if request.temperature is not None:
            kwargs["temperature"] = request.temperature

        try:
            message = await client.messages.create(**kwargs)
        except Exception as exc:
            raise self._translate_error(exc, provider_model_id) from exc

        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        text, _ = self._extract_text_and_tools(message.content)
        in_tok = message.usage.input_tokens if message.usage else None
        out_tok = message.usage.output_tokens if message.usage else None
        total = (in_tok + out_tok) if (in_tok is not None and out_tok is not None) else None

        return AIGenerateResponse(
            request_id=request_id,
            content=text,
            provider=self.provider_id,
            model=provider_model_id,
            logical_model=request.model,
            task_type=request.task_type,
            usage=AIUsageMetrics(
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=total,
            ),
            latency_ms=latency_ms,
            finish_reason=message.stop_reason,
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
        messages, system_prompt = self._build_anthropic_messages(request)

        tools_payload = [
            {
                "name": t.name,
                "description": t.description,
                "input_schema": t.parameters,
            }
            for t in request.tools
        ]

        kwargs: dict[str, Any] = {
            "model": provider_model_id,
            "max_tokens": request.max_output_tokens or 1024,
            "messages": messages,
            "tools": tools_payload,
        }
        if system_prompt:
            kwargs["system"] = system_prompt
        if request.temperature is not None:
            kwargs["temperature"] = request.temperature

        try:
            message = await client.messages.create(**kwargs)
        except Exception as exc:
            raise self._translate_error(exc, provider_model_id) from exc

        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        text, calls = self._extract_text_and_tools(message.content)
        in_tok = message.usage.input_tokens if message.usage else None
        out_tok = message.usage.output_tokens if message.usage else None
        total = (in_tok + out_tok) if (in_tok is not None and out_tok is not None) else None

        return AIGenerateResponse(
            request_id=request_id,
            content=text,
            provider=self.provider_id,
            model=provider_model_id,
            logical_model=request.model,
            task_type=request.task_type,
            usage=AIUsageMetrics(
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=total,
            ),
            latency_ms=latency_ms,
            finish_reason=message.stop_reason,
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
        messages, system_prompt = self._build_anthropic_messages(request)

        kwargs: dict[str, Any] = {
            "model": provider_model_id,
            "max_tokens": request.max_output_tokens or 1024,
            "messages": messages,
        }
        if system_prompt:
            kwargs["system"] = system_prompt
        if request.temperature is not None:
            kwargs["temperature"] = request.temperature

        yield AIStreamEvent(
            event="message_start",
            request_id=request_id,
            provider=self.provider_id,
            model=provider_model_id,
        )

        finish_reason: str | None = None
        try:
            async with client.messages.stream(**kwargs) as stream:
                async for text_chunk in stream.text_stream:
                    if text_chunk:
                        yield AIStreamEvent(
                            event="content_delta",
                            request_id=request_id,
                            provider=self.provider_id,
                            model=provider_model_id,
                            delta=text_chunk,
                        )
                final_msg = await stream.get_final_message()
                finish_reason = getattr(final_msg, "stop_reason", None)
                usage = getattr(final_msg, "usage", None)
                if usage:
                    in_tok = getattr(usage, "input_tokens", None)
                    out_tok = getattr(usage, "output_tokens", None)
                    total = (
                        (in_tok + out_tok)
                        if (in_tok is not None and out_tok is not None)
                        else None
                    )
                    yield AIStreamEvent(
                        event="usage",
                        request_id=request_id,
                        provider=self.provider_id,
                        model=provider_model_id,
                        usage=AIUsageMetrics(
                            input_tokens=in_tok,
                            output_tokens=out_tok,
                            total_tokens=total,
                        ),
                    )
        except Exception as exc:
            raise self._translate_error(exc, provider_model_id) from exc

        yield AIStreamEvent(
            event="message_end",
            request_id=request_id,
            provider=self.provider_id,
            model=provider_model_id,
            finish_reason=finish_reason or "end_turn",
        )
