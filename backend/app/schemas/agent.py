from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

AgentTypeLiteral = Literal[
    "general",
    "researcher",
    "coder",
    "summarizer",
    "analysis",
    "triage",
    "report",
]

AllowedToolLiteral = Literal[
    "document_rag",
    "semantic_search",
    "project_context",
    "current_datetime",
    "web_search",
]

ExecutionStatusLiteral = Literal[
    "running",
    "completed",
    "failed",
    "cancelled",
]

MessageRoleLiteral = Literal["user", "assistant"]


def _normalize_tools(value: list[str] | None) -> list[str]:
    if not value:
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in value:
        key = item.strip()
        if key and key not in seen:
            seen.add(key)
            cleaned.append(key)
    return cleaned


class AgentToolDefinition(BaseModel):
    key: AllowedToolLiteral
    name: str
    description: str
    requires_project_or_docs: bool = False


class AgentTemplateResponse(BaseModel):
    template_key: str
    name: str
    agent_type: AgentTypeLiteral
    description: str
    system_prompt: str
    enabled_tools: list[AllowedToolLiteral]
    temperature: float
    max_output_tokens: int


class AgentTemplateListResponse(BaseModel):
    items: list[AgentTemplateResponse]
    tools: list[AgentToolDefinition]
    total: int


class AgentCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    agent_type: AgentTypeLiteral = Field(default="general")
    system_prompt: str = Field(..., min_length=1, max_length=20_000)
    provider: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=128)
    temperature: float = Field(default=0.3, ge=0.0, le=2.0)
    max_output_tokens: int = Field(default=2048, ge=64, le=32_768)
    enabled_tools: list[AllowedToolLiteral] = Field(default_factory=list, max_length=10)
    is_enabled: bool = True
    project_id: uuid.UUID | None = None
    template_key: str | None = Field(default=None, max_length=64)

    @field_validator("name", "system_prompt")
    @classmethod
    def require_non_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be empty or whitespace-only.")
        return cleaned

    @field_validator("description", "provider", "model", "template_key", mode="before")
    @classmethod
    def normalize_optional_strings(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned if cleaned else None
        return value

    @field_validator("enabled_tools", mode="after")
    @classmethod
    def dedupe_tools(cls, value: list[AllowedToolLiteral]) -> list[AllowedToolLiteral]:
        return _normalize_tools(value)  # type: ignore[return-value]


class AgentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    agent_type: AgentTypeLiteral | None = None
    system_prompt: str | None = Field(default=None, min_length=1, max_length=20_000)
    provider: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=128)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_output_tokens: int | None = Field(default=None, ge=64, le=32_768)
    enabled_tools: list[AllowedToolLiteral] | None = Field(default=None, max_length=10)
    is_enabled: bool | None = None
    project_id: uuid.UUID | None = None

    @field_validator("name", "system_prompt")
    @classmethod
    def validate_optional_non_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be empty or whitespace-only.")
        return cleaned

    @field_validator("description", "provider", "model", mode="before")
    @classmethod
    def normalize_optional_strings(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned if cleaned else None
        return value

    @field_validator("enabled_tools", mode="after")
    @classmethod
    def dedupe_tools(cls, value: list[AllowedToolLiteral] | None) -> list[AllowedToolLiteral] | None:
        if value is None:
            return None
        return _normalize_tools(value)  # type: ignore[return-value]


class AgentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    project_id: uuid.UUID | None
    project_name: str | None = None
    name: str
    description: str | None
    agent_type: str
    system_prompt: str
    provider: str | None
    model: str | None
    temperature: float
    max_output_tokens: int
    enabled_tools: list[str]
    is_enabled: bool
    template_key: str | None
    execution_count: int
    last_executed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AgentListResponse(BaseModel):
    items: list[AgentResponse]
    total: int


class AgentExecuteRequest(BaseModel):
    task_input: str = Field(..., min_length=1, max_length=12_000)
    project_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    execution_id: uuid.UUID | None = None

    @field_validator("task_input")
    @classmethod
    def clean_task_input(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Task input cannot be empty.")
        return cleaned


class AgentWebCitation(BaseModel):
    citation_id: str
    title: str
    url: str
    snippet: str = ""
    published_at: str | None = None
    source_provider: str | None = None


class AgentConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    project_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    timezone: str | None = Field(default=None, max_length=64)

    @field_validator("title", "timezone", mode="before")
    @classmethod
    def clean_optional_text(cls, value: object) -> object:
        if isinstance(value, str):
            trimmed = value.strip()
            return trimmed if trimmed else None
        return value


class AgentConversationMessageRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=12_000)
    project_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    timezone: str | None = Field(default=None, max_length=64)
    execution_id: uuid.UUID | None = None

    @field_validator("content")
    @classmethod
    def require_content(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message content cannot be empty.")
        return cleaned

    @field_validator("timezone", mode="before")
    @classmethod
    def clean_timezone(cls, value: object) -> object:
        if isinstance(value, str):
            trimmed = value.strip()
            return trimmed if trimmed else None
        return value


class AgentMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    owner_id: uuid.UUID
    agent_id: uuid.UUID | None
    execution_id: uuid.UUID | None
    role: MessageRoleLiteral | str
    content: str
    status: str
    provider: str | None
    model: str | None
    logical_model: str | None
    used_rag: bool
    grounding_status: str | None
    tools_used: list[str]
    tool_trace: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    web_sources: list[dict[str, Any]]
    token_usage: dict[str, Any]
    latency_ms: float | None
    error_code: str | None
    error_message: str | None
    created_at: datetime


class AgentConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    agent_id: uuid.UUID
    owner_id: uuid.UUID
    project_id: uuid.UUID | None
    project_name: str | None = None
    document_id: uuid.UUID | None
    document_name: str | None = None
    title: str
    timezone: str
    message_count: int
    last_message_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AgentConversationListResponse(BaseModel):
    items: list[AgentConversationResponse]
    total: int


class AgentConversationDetailResponse(BaseModel):
    conversation: AgentConversationResponse
    messages: list[AgentMessageResponse]
    total_messages: int


class AgentConversationTurnResponse(BaseModel):
    conversation: AgentConversationResponse
    user_message: AgentMessageResponse
    assistant_message: AgentMessageResponse
    execution: "AgentExecutionResponse"


class AgentExecutionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    agent_id: uuid.UUID | None
    conversation_id: uuid.UUID | None = None
    owner_id: uuid.UUID
    project_id: uuid.UUID | None
    document_id: uuid.UUID | None
    agent_name: str
    agent_type: str
    task_input: str
    status: ExecutionStatusLiteral | str
    provider: str | None
    model: str | None
    logical_model: str | None
    used_rag: bool
    grounding_status: str | None
    tools_used: list[str]
    output_text: str | None
    citations: list[dict[str, Any]]
    tool_trace: list[dict[str, Any]]
    token_usage: dict[str, Any]
    latency_ms: float | None
    error_code: str | None
    error_message: str | None
    started_at: datetime
    completed_at: datetime | None
    created_at: datetime


class AgentExecutionListResponse(BaseModel):
    items: list[AgentExecutionResponse]
    total: int
    limit: int
    offset: int


class AgentsDashboardResponse(BaseModel):
    total_agents: int
    active_agents: int
    disabled_agents: int
    total_executions: int
    successful_executions: int
    failed_executions: int
    cancelled_executions: int
    running_executions: int
    available_providers: int
    configured_providers: int
    recent_executions: list[AgentExecutionResponse]
