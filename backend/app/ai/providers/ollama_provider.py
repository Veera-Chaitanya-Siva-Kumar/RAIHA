import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.ai.core.capabilities import AICapability
from app.ai.core.exceptions import (
    InvalidAIRequestError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.ai.providers.base import BaseLLMProvider
from app.ai.schemas.requests import AIGenerateRequest
from app.ai.schemas.responses import (
    AIGenerateResponse,
    AIUsageMetrics,
    ProviderHealthItem,
)
from app.ai.schemas.streaming import AIStreamEvent


class OllamaProvider(BaseLLMProvider):
    """Local Ollama REST API adapter (optional local inference)."""

    provider_id = "ollama"
    display_name = "Ollama (Local)"
    notes = "Optional local inference server. Disabled unless OLLAMA_ENABLED=true."
    supported_capabilities = frozenset(
        {
            AICapability.TEXT_GENERATION,
            AICapability.STREAMING,
            AICapability.SYSTEM_INSTRUCTIONS,
            AICapability.USAGE_REPORTING,
        }
    )

    def __init__(
        self,
        *,
        enabled: bool,
        base_url: str,
        timeout_seconds: float = 60.0,
    ) -> None:
        self._enabled = enabled
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._client = (
            httpx.AsyncClient(
                timeout=timeout_seconds,
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            )
            if enabled and base_url
            else None
        )

    def _get_client(self) -> httpx.AsyncClient:
        self.ensure_configured()
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=self._timeout,
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            )
        return self._client

    def is_configured(self) -> bool:
        return bool(self._enabled and self._base_url)

    async def health_check(self) -> ProviderHealthItem:
        if not self.is_configured():
            return ProviderHealthItem(
                provider=self.provider_id,
                configured=False,
                status="unconfigured",
                detail="Ollama is disabled (OLLAMA_ENABLED=false).",
            )

        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{self._base_url}/api/tags")
                resp.raise_for_status()
                models = resp.json().get("models", [])
                return ProviderHealthItem(
                    provider=self.provider_id,
                    configured=True,
                    status="healthy",
                    detail=f"Reachable ({len(models)} local model(s) loaded).",
                )
        except Exception:
            return ProviderHealthItem(
                provider=self.provider_id,
                configured=True,
                status="unavailable",
                detail="Local Ollama server is not reachable.",
            )

    def _build_payload(
        self, request: AIGenerateRequest, provider_model_id: str, *, stream: bool
    ) -> dict[str, Any]:
        options: dict[str, Any] = {}
        if request.temperature is not None:
            options["temperature"] = request.temperature
        if request.max_output_tokens is not None:
            options["num_predict"] = request.max_output_tokens

        payload: dict[str, Any] = {
            "model": provider_model_id,
            "messages": self.build_messages_with_system(request),
            "stream": stream,
        }
        if options:
            payload["options"] = options
        return payload

    async def generate(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AIGenerateResponse:
        self.ensure_configured()
        started = time.perf_counter()
        payload = self._build_payload(request, provider_model_id, stream=False)

        try:
            client = self._get_client()
            resp = await client.post(f"{self._base_url}/api/chat", json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(
                "Local Ollama request timed out.",
                provider=self.provider_id,
                model=provider_model_id,
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(
                "Unable to connect to local Ollama server.",
                provider=self.provider_id,
                model=provider_model_id,
            ) from exc

        if resp.status_code == 400 or resp.status_code == 404:
            raise InvalidAIRequestError(
                f"Ollama rejected the request (status {resp.status_code}).",
                provider=self.provider_id,
                model=provider_model_id,
            )
        if resp.status_code >= 500:
            raise ProviderUnavailableError(
                "Ollama server returned an internal error.",
                provider=self.provider_id,
                model=provider_model_id,
            )

        data = resp.json()
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        in_tok = data.get("prompt_eval_count")
        out_tok = data.get("eval_count")
        total = (
            (in_tok + out_tok)
            if isinstance(in_tok, int) and isinstance(out_tok, int)
            else None
        )

        return AIGenerateResponse(
            request_id=request_id,
            content=data.get("message", {}).get("content", ""),
            provider=self.provider_id,
            model=provider_model_id,
            logical_model=request.model,
            task_type=request.task_type,
            usage=AIUsageMetrics(
                input_tokens=in_tok if isinstance(in_tok, int) else None,
                output_tokens=out_tok if isinstance(out_tok, int) else None,
                total_tokens=total,
            ),
            latency_ms=latency_ms,
            finish_reason=data.get("done_reason"),
        )

    async def stream(
        self,
        request: AIGenerateRequest,
        *,
        provider_model_id: str,
        request_id: str,
    ) -> AsyncIterator[AIStreamEvent]:
        self.ensure_configured()
        payload = self._build_payload(request, provider_model_id, stream=True)

        yield AIStreamEvent(
            event="message_start",
            request_id=request_id,
            provider=self.provider_id,
            model=provider_model_id,
        )

        try:
            client = self._get_client()
            async with client.stream(
                "POST", f"{self._base_url}/api/chat", json=payload
            ) as resp:
                    if resp.status_code in (400, 404):
                        raise InvalidAIRequestError(
                            f"Ollama rejected stream request (status {resp.status_code}).",
                            provider=self.provider_id,
                            model=provider_model_id,
                        )
                    if resp.status_code >= 500:
                        raise ProviderUnavailableError(
                            "Ollama server returned an internal error.",
                            provider=self.provider_id,
                            model=provider_model_id,
                        )

                    finish_reason: str | None = None
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        chunk = json.loads(line)
                        delta = chunk.get("message", {}).get("content")
                        if delta:
                            yield AIStreamEvent(
                                event="content_delta",
                                request_id=request_id,
                                provider=self.provider_id,
                                model=provider_model_id,
                                delta=delta,
                            )
                        if chunk.get("done"):
                            finish_reason = chunk.get("done_reason") or "stop"
                            in_tok = chunk.get("prompt_eval_count")
                            out_tok = chunk.get("eval_count")
                            if isinstance(in_tok, int) or isinstance(out_tok, int):
                                total = (
                                    (in_tok + out_tok)
                                    if isinstance(in_tok, int) and isinstance(out_tok, int)
                                    else None
                                )
                                yield AIStreamEvent(
                                    event="usage",
                                    request_id=request_id,
                                    provider=self.provider_id,
                                    model=provider_model_id,
                                    usage=AIUsageMetrics(
                                        input_tokens=in_tok if isinstance(in_tok, int) else None,
                                        output_tokens=out_tok if isinstance(out_tok, int) else None,
                                        total_tokens=total,
                                    ),
                                )
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(
                "Local Ollama stream timed out.",
                provider=self.provider_id,
                model=provider_model_id,
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(
                "Unable to stream from local Ollama server.",
                provider=self.provider_id,
                model=provider_model_id,
            ) from exc

        yield AIStreamEvent(
            event="message_end",
            request_id=request_id,
            provider=self.provider_id,
            model=provider_model_id,
            finish_reason=finish_reason or "stop",
        )
