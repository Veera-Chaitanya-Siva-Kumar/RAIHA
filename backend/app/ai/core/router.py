import contextlib
import time
import uuid
from collections.abc import AsyncIterator

from sqlalchemy.orm import Session

from app.ai.core.capabilities import AICapability
from app.ai.core.exceptions import (
    AICoreError,
    InvalidAIRequestError,
    ModelNotFoundError,
    ProviderNotConfiguredError,
    UnsupportedCapabilityError,
)
from app.ai.core.model_policy import TASK_PROFILE_MODEL_ORDER, ModelPolicyConfig
from app.ai.core.registry import ModelDefinition, ModelRegistry, ProviderRegistry
from app.ai.prompts.manager import PromptManager
from app.ai.schemas.requests import AIGenerateRequest
from app.ai.schemas.responses import AIGenerateResponse, AIUsageMetrics
from app.ai.schemas.streaming import AIStreamEvent
from app.ai.usage.tracker import AIUsageTracker


class ModelRouter:
    """Routes normalized AI requests to eligible providers with bounded retries & fallback."""

    def __init__(
        self,
        *,
        provider_registry: ProviderRegistry,
        model_registry: ModelRegistry,
        policy: ModelPolicyConfig,
        prompt_manager: PromptManager | None = None,
        usage_tracker: AIUsageTracker | None = None,
    ) -> None:
        self.provider_registry = provider_registry
        self.model_registry = model_registry
        self.policy = policy
        self.prompt_manager = prompt_manager or PromptManager()
        self.usage_tracker = usage_tracker or AIUsageTracker()

    @staticmethod
    def _required_capabilities(
        request: AIGenerateRequest, *, streaming: bool
    ) -> set[AICapability]:
        required = {AICapability.TEXT_GENERATION}
        if streaming:
            required.add(AICapability.STREAMING)
        if request.structured_output is not None:
            required.add(AICapability.STRUCTURED_OUTPUT)
        if request.tools:
            required.add(AICapability.TOOL_CALLING)
        return required

    def _validate_candidate_capabilities(
        self,
        model_entry: ModelDefinition,
        required: set[AICapability],
    ) -> None:
        missing_model = required - set(model_entry.capabilities)
        if missing_model:
            missing_names = ", ".join(sorted(c.value for c in missing_model))
            raise UnsupportedCapabilityError(
                f"Model '{model_entry.logical_id}' does not support required capabilities: {missing_names}.",
                provider=model_entry.provider,
                model=model_entry.logical_id,
            )

        provider = self.provider_registry.get(model_entry.provider)
        missing_provider = required - set(provider.supported_capabilities)
        if missing_provider:
            missing_names = ", ".join(sorted(c.value for c in missing_provider))
            raise UnsupportedCapabilityError(
                f"Provider '{model_entry.provider}' does not support required capabilities: {missing_names}.",
                provider=model_entry.provider,
                model=model_entry.logical_id,
            )

    def resolve_candidates(
        self,
        request: AIGenerateRequest,
        *,
        streaming: bool,
    ) -> tuple[list[ModelDefinition], bool]:
        """Return (ordered_candidates, allow_cross_provider_fallback)."""
        required = self._required_capabilities(request, streaming=streaming)

        # 1. Explicit logical model requested -> strict adherence, no silent provider switch
        if request.model:
            model_entry = self.model_registry.get(request.model, require_enabled=True)
            if (
                request.provider
                and model_entry.provider.lower() != request.provider.strip().lower()
            ):
                raise InvalidAIRequestError(
                    f"Model '{request.model}' belongs to provider '{model_entry.provider}', "
                    f"not '{request.provider}'.",
                    provider=request.provider,
                    model=request.model,
                )
            self._validate_candidate_capabilities(model_entry, required)
            provider = self.provider_registry.get(model_entry.provider)
            if not provider.is_configured():
                raise ProviderNotConfiguredError(
                    f"Provider '{model_entry.provider}' for model '{model_entry.logical_id}' is not configured.",
                    provider=model_entry.provider,
                    model=model_entry.logical_id,
                )
            return [model_entry], False

        # 2. Explicit provider requested without specific model -> only models from that provider
        if request.provider:
            provider = self.provider_registry.get(request.provider)
            if not provider.is_configured():
                raise ProviderNotConfiguredError(
                    f"Requested provider '{request.provider}' is not configured.",
                    provider=request.provider,
                )
            preferred_ids = TASK_PROFILE_MODEL_ORDER.get(request.task_type, [])
            provider_models = self.model_registry.find(
                provider=provider.provider_id,
                enabled_only=True,
            )
            if not provider_models:
                raise InvalidAIRequestError(
                    f"No enabled models found for provider '{provider.provider_id}'.",
                    provider=provider.provider_id,
                )

            ordered: list[ModelDefinition] = []
            by_id = {m.logical_id: m for m in provider_models}
            if (
                self.policy.default_model
                and self.policy.default_model in by_id
            ):
                ordered.append(by_id.pop(self.policy.default_model))
            for mid in preferred_ids:
                if mid in by_id:
                    ordered.append(by_id.pop(mid))
            ordered.extend(by_id.values())

            eligible = [
                m
                for m in ordered
                if required.issubset(m.capabilities)
                and required.issubset(provider.supported_capabilities)
            ]
            if not eligible:
                missing_names = ", ".join(sorted(c.value for c in required))
                raise UnsupportedCapabilityError(
                    f"No enabled model for provider '{provider.provider_id}' supports: {missing_names}.",
                    provider=provider.provider_id,
                )
            return eligible, False

        # 3. Profile / default routing across configured providers
        ordered_candidates: list[ModelDefinition] = []
        seen: set[str] = set()

        def _try_add(model_id: str) -> None:
            if model_id in seen:
                return
            try:
                entry = self.model_registry.get(model_id, require_enabled=True)
            except AICoreError:
                return
            if not self.provider_registry.has(entry.provider):
                return
            provider = self.provider_registry.get(entry.provider)
            if not provider.is_configured():
                return
            if not required.issubset(entry.capabilities):
                return
            if not required.issubset(provider.supported_capabilities):
                return
            seen.add(model_id)
            ordered_candidates.append(entry)

        if self.policy.default_model:
            _try_add(self.policy.default_model)

        if self.policy.default_provider:
            preferred_for_default = TASK_PROFILE_MODEL_ORDER.get(request.task_type, [])
            provider_models = self.model_registry.find(
                provider=self.policy.default_provider,
                task_type=request.task_type,
                required_capabilities=required,
                enabled_only=True,
            )
            by_id = {m.logical_id: m for m in provider_models}
            for mid in preferred_for_default:
                if mid in by_id:
                    _try_add(mid)
            for m in provider_models:
                if not m.metadata.get("deprecated"):
                    _try_add(m.logical_id)

        for mid in TASK_PROFILE_MODEL_ORDER.get(request.task_type, []):
            _try_add(mid)

        for m in self.model_registry.find(
            required_capabilities=required,
            enabled_only=True,
        ):
            if not m.metadata.get("deprecated"):
                _try_add(m.logical_id)

        if not ordered_candidates:
            raise ProviderNotConfiguredError(
                "No configured AI provider supports the requested task and capabilities."
            )

        return ordered_candidates, self.policy.enable_fallback

    def _prepare_request(
        self, request: AIGenerateRequest, candidate: ModelDefinition
    ) -> AIGenerateRequest:
        resolved_system = self.prompt_manager.resolve_system_instruction(
            task_type=request.task_type,
            explicit_system_instruction=request.system_instruction,
        )
        return request.model_copy(
            update={
                "system_instruction": resolved_system,
                "model": candidate.logical_id,
            }
        )

    async def generate(
        self,
        request: AIGenerateRequest,
        *,
        user_id: uuid.UUID,
        db: Session | None = None,
        request_id: str | None = None,
    ) -> AIGenerateResponse:
        req_id = request_id or str(uuid.uuid4())
        candidates, allow_fallback = self.resolve_candidates(request, streaming=False)

        last_error: AICoreError | None = None
        for idx, candidate in enumerate(candidates):
            if idx > 0 and not allow_fallback:
                break

            provider = self.provider_registry.get(candidate.provider)
            prepared = self._prepare_request(request, candidate)
            attempts = 1 + (
                self.policy.max_transient_retries
                if self.policy.max_transient_retries > 0
                else 0
            )

            for attempt in range(attempts):
                started = time.perf_counter()
                try:
                    if request.structured_output is not None:
                        response = await provider.generate_structured(
                            prepared,
                            provider_model_id=candidate.provider_model_id,
                            request_id=req_id,
                        )
                    elif request.tools:
                        response = await provider.generate_with_tools(
                            prepared,
                            provider_model_id=candidate.provider_model_id,
                            request_id=req_id,
                        )
                    else:
                        response = await provider.generate(
                            prepared,
                            provider_model_id=candidate.provider_model_id,
                            request_id=req_id,
                        )

                    self.usage_tracker.record(
                        db,
                        user_id=user_id,
                        request_id=req_id,
                        provider=candidate.provider,
                        model=candidate.provider_model_id,
                        task_type=request.task_type.value,
                        input_tokens=response.usage.input_tokens,
                        output_tokens=response.usage.output_tokens,
                        total_tokens=response.usage.total_tokens,
                        latency_ms=response.latency_ms,
                        status="success",
                    )
                    return response

                except AICoreError as exc:
                    elapsed_ms = (time.perf_counter() - started) * 1000
                    last_error = exc
                    self.usage_tracker.record(
                        db,
                        user_id=user_id,
                        request_id=f"{req_id}-try-{idx}-{attempt}"
                        if (idx > 0 or attempt > 0)
                        else req_id,
                        provider=candidate.provider,
                        model=candidate.provider_model_id,
                        task_type=request.task_type.value,
                        input_tokens=None,
                        output_tokens=None,
                        total_tokens=None,
                        latency_ms=elapsed_ms,
                        status="failed",
                        error_code=exc.error_code,
                    )
                    if isinstance(exc, ModelNotFoundError) and allow_fallback and not request.model:
                        # Do not retry missing/retired model; advance to compatible fallback
                        break
                    if exc.is_permanent or not exc.is_transient:
                        raise
                    # Retry transient error on same candidate if retries remain
                    if attempt + 1 < attempts:
                        continue
                    # Otherwise break inner loop and try fallback candidate if allowed
                    break

            if last_error and (
                not allow_fallback
                or (
                    last_error.is_permanent
                    and not (isinstance(last_error, ModelNotFoundError) and not request.model)
                )
            ):
                raise last_error

        assert last_error is not None
        raise last_error

    async def stream(
        self,
        request: AIGenerateRequest,
        *,
        user_id: uuid.UUID,
        db: Session | None = None,
        request_id: str | None = None,
    ) -> AsyncIterator[AIStreamEvent]:
        req_id = request_id or str(uuid.uuid4())
        candidates, allow_fallback = self.resolve_candidates(request, streaming=True)

        last_error: AICoreError | None = None
        for idx, candidate in enumerate(candidates):
            if idx > 0 and not allow_fallback:
                break

            provider = self.provider_registry.get(candidate.provider)
            prepared = self._prepare_request(request, candidate)
            started = time.perf_counter()
            emitted_any_delta = False
            final_usage = AIUsageMetrics()

            try:
                async with contextlib.aclosing(
                    provider.stream(
                        prepared,
                        provider_model_id=candidate.provider_model_id,
                        request_id=req_id,
                    )
                ) as provider_stream:
                    async for event in provider_stream:
                        if event.event == "content_delta":
                            emitted_any_delta = True
                        elif event.event == "usage" and event.usage is not None:
                            final_usage = event.usage
                        yield event

                elapsed_ms = (time.perf_counter() - started) * 1000
                self.usage_tracker.record(
                    db,
                    user_id=user_id,
                    request_id=req_id,
                    provider=candidate.provider,
                    model=candidate.provider_model_id,
                    task_type=request.task_type.value,
                    input_tokens=final_usage.input_tokens,
                    output_tokens=final_usage.output_tokens,
                    total_tokens=final_usage.total_tokens,
                    latency_ms=elapsed_ms,
                    status="success",
                )
                return

            except AICoreError as exc:
                elapsed_ms = (time.perf_counter() - started) * 1000
                last_error = exc
                self.usage_tracker.record(
                    db,
                    user_id=user_id,
                    request_id=f"{req_id}-try-{idx}" if idx > 0 else req_id,
                    provider=candidate.provider,
                    model=candidate.provider_model_id,
                    task_type=request.task_type.value,
                    input_tokens=None,
                    output_tokens=None,
                    total_tokens=None,
                    latency_ms=elapsed_ms,
                    status="failed",
                    error_code=exc.error_code,
                )
                # Never fallback mid-stream after partial content was already sent to client
                if emitted_any_delta:
                    raise
                if isinstance(exc, ModelNotFoundError) and allow_fallback and not request.model:
                    continue
                if exc.is_permanent or not exc.is_transient:
                    raise

        if last_error is not None:
            raise last_error
