"""Application service layer for document processing status, chunks, and retries."""

from __future__ import annotations

import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.core.exceptions import AICoreError
from app.ai.embeddings import build_embedding_service
from app.core.config import get_settings
from app.ingestion.jobs.manager import (
    JOB_TYPE_EMBEDDING,
    JOB_TYPE_EXTRACTION,
    DuplicateActiveJobError,
    ProcessingJobManager,
)
from app.ingestion.schemas.processing import (
    DocumentChunkListResponse,
    DocumentChunkResponse,
    DocumentProcessingStatusResponse,
    ProcessingJobResponse,
)
from app.models.document import Document
from app.models.ingestion import (
    DocumentChunk,
    DocumentExtraction,
    DocumentProcessingJob,
)
from app.models.user import User
from app.services import document_service
from app.services.project_service import get_project_for_user


def _authorize_document_access(
    db: Session, *, document_id: uuid.UUID, user: User
) -> Document:
    """Enforce both document ownership and associated project ownership."""
    document = document_service.get_document_for_user(
        db, document_id=document_id, user=user
    )
    if document.project_id is not None:
        get_project_for_user(db, project_id=document.project_id, user=user)
    return document


def get_document_processing_status(
    db: Session,
    *,
    document_id: uuid.UUID,
    user: User,
) -> DocumentProcessingStatusResponse:
    """Return aggregated processing state, extraction counts, and latest job."""
    document = _authorize_document_access(db, document_id=document_id, user=user)

    extraction = db.scalar(
        select(DocumentExtraction).where(
            DocumentExtraction.document_id == document.id
        )
    )
    chunks_count = (
        db.scalar(
            select(func.count(DocumentChunk.id)).where(
                DocumentChunk.document_id == document.id
            )
        )
        or 0
    )
    embedded_chunks_count = (
        db.scalar(
            select(func.count(DocumentChunk.id)).where(
                DocumentChunk.document_id == document.id,
                DocumentChunk.embedded_at.is_not(None),
                DocumentChunk.embedded_content_hash == DocumentChunk.content_hash,
            )
        )
        or 0
    )
    latest_job = ProcessingJobManager.get_latest_job_for_document(
        db, document.id, job_type=JOB_TYPE_EXTRACTION
    )
    latest_embedding_job = ProcessingJobManager.get_latest_job_for_document(
        db, document.id, job_type=JOB_TYPE_EMBEDDING
    )

    return DocumentProcessingStatusResponse(
        document_id=document.id,
        processing_status=document.processing_status,
        embedding_status=document.embedding_status,
        embedding_enabled=get_settings().embedding_enabled,
        page_count=extraction.page_count if extraction is not None else None,
        word_count=extraction.word_count if extraction is not None else None,
        char_count=extraction.char_count if extraction is not None else None,
        chunks_count=chunks_count,
        embedded_chunks_count=embedded_chunks_count,
        embedded_model=document.embedded_model,
        embedded_dimensions=document.embedded_dimensions,
        embedded_at=document.embedded_at,
        embedding_error_code=document.embedding_error_code,
        source_metadata=(
            dict(extraction.source_metadata) if extraction is not None else {}
        ),
        latest_job=(
            ProcessingJobResponse.model_validate(latest_job)
            if latest_job is not None
            else None
        ),
        latest_embedding_job=(
            ProcessingJobResponse.model_validate(latest_embedding_job)
            if latest_embedding_job is not None
            else None
        ),
    )


def list_document_chunks(
    db: Session,
    *,
    document_id: uuid.UUID,
    user: User,
    limit: int = 50,
    offset: int = 0,
) -> DocumentChunkListResponse:
    """Return ordered, paginated chunks owned by the authenticated user."""
    document = _authorize_document_access(db, document_id=document_id, user=user)

    total = (
        db.scalar(
            select(func.count(DocumentChunk.id)).where(
                DocumentChunk.document_id == document.id
            )
        )
        or 0
    )
    chunks = list(
        db.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document.id)
            .order_by(DocumentChunk.chunk_index.asc())
            .limit(limit)
            .offset(offset)
        ).all()
    )

    return DocumentChunkListResponse(
        items=[DocumentChunkResponse.model_validate(chunk) for chunk in chunks],
        total=total,
        limit=limit,
        offset=offset,
    )


def retry_document_processing(
    db: Session,
    *,
    document_id: uuid.UUID,
    user: User,
) -> ProcessingJobResponse:
    """Enqueue a manual processing retry if the document format supports extraction."""
    document = _authorize_document_access(db, document_id=document_id, user=user)

    if not ProcessingJobManager.is_extractable(document):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Document type '{document.file_type}' is not supported by the "
                "document intelligence pipeline."
            ),
        )

    manager = ProcessingJobManager()
    try:
        job = manager.enqueue_job(db, document, raise_if_active=True, commit=True)
    except DuplicateActiveJobError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Document already has an active processing job queued or running.",
        ) from exc

    return ProcessingJobResponse.model_validate(job)


def retry_document_embedding(
    db: Session,
    *,
    document_id: uuid.UUID,
    user: User,
) -> ProcessingJobResponse:
    """Idempotently enqueue an embedding job without rerunning completed extraction."""
    document = _authorize_document_access(db, document_id=document_id, user=user)

    if not ProcessingJobManager.is_extractable(document):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Document type '{document.file_type}' does not support embedding generation."
            ),
        )

    if document.processing_status in {"pending", "queued", "processing"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Document extraction is still in progress; retry embedding after "
                "extraction completes."
            ),
        )

    if document.processing_status != "completed":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Cannot embed document while processing_status is "
                f"'{document.processing_status}'."
            ),
        )

    chunks_count = (
        db.scalar(
            select(func.count(DocumentChunk.id)).where(
                DocumentChunk.document_id == document.id
            )
        )
        or 0
    )
    if chunks_count == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Document has no extracted chunks available for embedding.",
        )

    settings = get_settings()
    if not settings.embedding_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Embeddings are currently disabled on this server.",
        )

    embedding_service = build_embedding_service(settings)
    try:
        embedding_service._validate_configuration()
    except AICoreError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    manager = ProcessingJobManager()
    # Idempotent: returns existing queued/processing embedding job rather than duplicating
    job = manager.enqueue_job(
        db,
        document,
        job_type=JOB_TYPE_EMBEDDING,
        raise_if_active=False,
        commit=True,
    )
    return ProcessingJobResponse.model_validate(job)


def get_processing_job(
    db: Session,
    *,
    job_id: uuid.UUID,
    user: User,
) -> ProcessingJobResponse:
    """Fetch a single processing job after enforcing user and project ownership."""
    job = db.get(DocumentProcessingJob, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Processing job not found.",
        )
    if job.user_id != user.id and user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this processing job.",
        )
    _authorize_document_access(db, document_id=job.document_id, user=user)
    return ProcessingJobResponse.model_validate(job)
