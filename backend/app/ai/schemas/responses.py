from typing import Any, Literal

from pydantic import BaseModel, Field

from app.ai.core.capabilities import AICapability, TaskProfile


class AIUsageMetrics(BaseModel):
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


class AIToolCall(BaseModel):
    id: str | None = None
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class AIGenerateResponse(BaseModel):
    request_id: str
    content: str
    provider: str
    model: str
    logical_model: str | None = None
    task_type: TaskProfile = TaskProfile.DEFAULT_CHAT
    usage: AIUsageMetrics = Field(default_factory=AIUsageMetrics)
    latency_ms: float
    finish_reason: str | None = None
    structured_data: dict[str, Any] | list[Any] | None = None
    tool_calls: list[AIToolCall] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ProviderSummary(BaseModel):
    id: str
    display_name: str
    configured: bool
    available: bool
    supported_capabilities: list[AICapability]
    notes: str | None = None


class ProviderListResponse(BaseModel):
    items: list[ProviderSummary]
    total: int


class ModelSummary(BaseModel):
    logical_id: str
    provider: str
    provider_model_id: str
    display_name: str
    capabilities: list[AICapability]
    context_window: int | None = None
    enabled: bool
    suitable_tasks: list[TaskProfile]
    configured: bool
    metadata: dict[str, Any] = Field(default_factory=dict)


class ModelListResponse(BaseModel):
    items: list[ModelSummary]
    total: int


class ProviderHealthItem(BaseModel):
    provider: str
    configured: bool
    status: Literal["healthy", "unconfigured", "unavailable"]
    detail: str | None = None


class AIHealthResponse(BaseModel):
    status: Literal["healthy", "degraded"]
    configured_providers: int
    total_providers: int
    providers: list[ProviderHealthItem]
