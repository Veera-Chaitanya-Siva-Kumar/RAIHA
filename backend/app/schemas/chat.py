"""Pydantic v2 schemas for persistent General AI Chat and Project AI Chat."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ChatScopeLiteral = Literal["general", "project"]


class ChatConversationCreate(BaseModel):
    scope: ChatScopeLiteral = Field(default="general")
    title: str | None = Field(default=None, max_length=200)
    project_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    timezone: str | None = Field(default=None, max_length=64)

    @field_validator("title", "timezone", mode="before")
    @classmethod
    def clean_optional_strings(cls, value: object) -> object:
        if isinstance(value, str):
            trimmed = value.strip()
            return trimmed if trimmed else None
        return value


class ChatConversationUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    project_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    timezone: str | None = Field(default=None, max_length=64)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("Conversation title cannot be empty.")
        return trimmed

    @field_validator("timezone", mode="before")
    @classmethod
    def clean_timezone(cls, value: object) -> object:
        if isinstance(value, str):
            trimmed = value.strip()
            return trimmed if trimmed else None
        return value


class ChatMessageSendRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=12_000)
    project_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    timezone: str | None = Field(default=None, max_length=64)
    provider: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=128)
    use_external_web_search: bool = True

    @field_validator("content")
    @classmethod
    def require_content(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message content cannot be empty.")
        return cleaned

    @field_validator("timezone", "provider", "model", mode="before")
    @classmethod
    def normalize_optional(cls, value: object) -> object:
        if isinstance(value, str):
            trimmed = value.strip()
            return trimmed if trimmed else None
        return value


class ChatConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    scope: ChatScopeLiteral | str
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


class ChatConversationListResponse(BaseModel):
    items: list[ChatConversationResponse]
    total: int


class ChatMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    owner_id: uuid.UUID
    role: Literal["user", "assistant"] | str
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


class ChatConversationDetailResponse(BaseModel):
    conversation: ChatConversationResponse
    messages: list[ChatMessageResponse]
    total_messages: int


class ChatTurnResponse(BaseModel):
    conversation: ChatConversationResponse
    user_message: ChatMessageResponse
    assistant_message: ChatMessageResponse
