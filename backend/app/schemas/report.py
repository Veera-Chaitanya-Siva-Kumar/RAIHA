from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ReportCategoryLiteral = Literal[
    "document_summary",
    "project_report",
    "research_report",
    "technical_report",
    "general_ai",
]

ReportStatusLiteral = Literal[
    "generating",
    "completed",
    "failed",
]


class ReportCategoryMetadata(BaseModel):
    key: ReportCategoryLiteral
    label: str
    description: str


class ReportGenerateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    category: ReportCategoryLiteral = Field(default="general_ai")
    project_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=25)
    instructions: str | None = Field(default=None, max_length=8000)
    provider: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=128)

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Report title cannot be empty or whitespace-only.")
        return cleaned

    @field_validator("instructions", "provider", "model", mode="before")
    @classmethod
    def normalize_optional(cls, value: object) -> object:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned if cleaned else None
        return value


class ReportUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    category: ReportCategoryLiteral | None = None
    content_markdown: str | None = Field(default=None, max_length=200_000)

    @field_validator("title")
    @classmethod
    def clean_optional_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Report title cannot be empty.")
        return cleaned

    @field_validator("content_markdown")
    @classmethod
    def clean_optional_content(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Report content cannot be empty.")
        return cleaned


class ReportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    project_id: uuid.UUID | None
    project_name: str | None = None
    document_id: uuid.UUID | None
    document_name: str | None = None
    document_ids: list[uuid.UUID] = Field(default_factory=list)
    document_names: list[str] = Field(default_factory=list)
    title: str
    category: str
    status: ReportStatusLiteral | str
    instructions: str | None
    content_markdown: str | None
    citations: list[dict[str, Any]]
    used_rag: bool
    grounding_status: str | None
    provider: str | None
    model: str | None
    logical_model: str | None
    token_usage: dict[str, Any]
    latency_ms: float | None
    error_code: str | None
    error_message: str | None
    generated_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ReportListResponse(BaseModel):
    items: list[ReportResponse]
    total: int
    limit: int
    offset: int


class ReportsDashboardCategoryCount(BaseModel):
    category: str
    label: str
    count: int


class ReportsDashboardResponse(BaseModel):
    total_reports: int
    completed_reports: int
    failed_reports: int
    generating_reports: int
    last_generated_at: datetime | None
    by_category: list[ReportsDashboardCategoryCount]
    categories: list[ReportCategoryMetadata]
    recent_reports: list[ReportResponse]
