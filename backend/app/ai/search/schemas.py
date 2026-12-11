"""Pydantic v2 request and response schemas for PostgreSQL-hydrated semantic search."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field, field_validator


class SemanticSearchRequest(BaseModel):
    """Authenticated semantic vector search query against user-owned documents."""

    query: str = Field(..., min_length=1, max_length=4000)
    limit: int = Field(default=5, ge=1, le=20)
    document_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    score_threshold: float | None = Field(default=None, ge=-1.0, le=1.0)

    @field_validator("query")
    @classmethod
    def validate_non_blank_query(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Search query cannot be empty or whitespace-only.")
        return stripped


class SemanticSearchHit(BaseModel):
    """Single PostgreSQL-hydrated search result (never sourced directly from Qdrant)."""

    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_name: str
    file_type: str
    project_id: uuid.UUID | None = None
    chunk_index: int
    content: str
    score: float
    page_numbers: list[int] = Field(default_factory=list)
    start_char: int
    end_char: int
    token_count_estimate: int


class SemanticSearchResponse(BaseModel):
    """Ranked, tenant-isolated semantic search results."""

    results: list[SemanticSearchHit]
    total: int
    limit: int
    model: str
    dimensions: int
