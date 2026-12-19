"""Pydantic v2 schemas for RAIHA Knowledge Base overview, extraction reader, and ingestion history."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.ingestion.schemas.processing import ProcessingJobResponse


class KnowledgeBaseOverviewResponse(BaseModel):
    """User-scoped Knowledge Base dashboard metrics, embedding config, and vector health."""

    total_documents: int = 0
    indexed_documents: int = 0
    extracted_documents: int = 0
    processing_documents: int = 0
    failed_documents: int = 0

    total_chunks: int = 0
    embedded_chunks: int = 0

    total_jobs: int = 0
    queued_jobs: int = 0
    processing_jobs: int = 0
    completed_jobs: int = 0
    failed_jobs: int = 0

    last_indexed_at: datetime | None = None
    last_extracted_at: datetime | None = None

    embedding_enabled: bool = False
    embedding_provider: str
    embedding_model: str
    embedding_dimensions: int
    embedding_batch_size: int
    embedding_provider_configured: bool = False

    qdrant_status: str
    qdrant_detail: str
    collections_count: int | None = None
    collection_name: str
    collection_exists: bool = False
    collection_compatible: bool | None = None
    collection_points_count: int | None = None
    collection_indexed_vectors_count: int | None = None
    user_vectors_count: int | None = None


class KnowledgeBaseDocumentExtractionResponse(BaseModel):
    """Extracted normalized text, metadata, and processing state for a Knowledge Base document."""

    document_id: uuid.UUID
    original_filename: str
    file_type: str
    mime_type: str
    file_size: int
    project_id: uuid.UUID | None = None
    processing_status: str
    embedding_status: str
    embedding_enabled: bool
    embedded_model: str | None = None
    embedded_dimensions: int | None = None
    embedded_at: datetime | None = None
    embedding_error_code: str | None = None
    created_at: datetime
    updated_at: datetime

    has_extraction: bool = False
    normalized_text: str | None = None
    returned_chars: int = 0
    total_chars: int = 0
    truncated: bool = False

    page_count: int | None = None
    word_count: int | None = None
    char_count: int | None = None
    chunks_count: int = 0
    embedded_chunks_count: int = 0
    source_metadata: dict[str, Any] = Field(default_factory=dict)

    latest_job: ProcessingJobResponse | None = None
    latest_embedding_job: ProcessingJobResponse | None = None


class KnowledgeBaseJobItem(BaseModel):
    """Ingestion or embedding job entry enriched with document context."""

    id: uuid.UUID
    document_id: uuid.UUID
    document_name: str
    file_type: str
    project_id: uuid.UUID | None = None
    job_type: str
    status: str
    document_processing_status: str
    document_embedding_status: str
    chunks_count: int = 0
    attempt_count: int
    max_attempts: int
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime


class KnowledgeBaseJobListResponse(BaseModel):
    """Paginated user-scoped ingestion & embedding history."""

    items: list[KnowledgeBaseJobItem]
    total: int
    limit: int
    offset: int
