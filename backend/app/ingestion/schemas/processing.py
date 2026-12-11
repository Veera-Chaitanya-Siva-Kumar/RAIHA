"""Pydantic v2 schemas for document processing status, jobs, and chunks."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ProcessingJobResponse(BaseModel):
    """Public representation of a document processing job (omits filesystem paths)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    project_id: uuid.UUID | None = None
    job_type: str = "extraction"
    status: str
    attempt_count: int
    max_attempts: int
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime


class DocumentProcessingStatusResponse(BaseModel):
    """Aggregated processing status and extraction summary for a document."""

    document_id: uuid.UUID
    processing_status: str
    embedding_status: str = "pending"
    embedding_enabled: bool = False
    page_count: int | None = None
    word_count: int | None = None
    char_count: int | None = None
    chunks_count: int = 0
    embedded_chunks_count: int = 0
    embedded_model: str | None = None
    embedded_dimensions: int | None = None
    embedded_at: datetime | None = None
    embedding_error_code: str | None = None
    source_metadata: dict[str, Any] = Field(default_factory=dict)
    latest_job: ProcessingJobResponse | None = None
    latest_embedding_job: ProcessingJobResponse | None = None


class DocumentChunkResponse(BaseModel):
    """Normalized document chunk response for RAG preparation and inspection."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    project_id: uuid.UUID | None = None
    chunk_index: int
    content: str
    page_numbers: list[int] = Field(default_factory=list)
    start_char: int
    end_char: int
    token_count_estimate: int
    content_hash: str
    created_at: datetime


class DocumentChunkListResponse(BaseModel):
    """Paginated list of document chunks."""

    items: list[DocumentChunkResponse]
    total: int
    limit: int
    offset: int
