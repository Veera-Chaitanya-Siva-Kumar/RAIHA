"""Application service for the Knowledge Base workspace."""

from __future__ import annotations

import re
import uuid

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.ai.embeddings import build_embedding_service
from app.ai.vector_store import QdrantVectorStore, build_qdrant_vector_store
from app.core.config import Settings, get_settings
from app.ingestion.jobs.manager import JOB_TYPE_EMBEDDING, JOB_TYPE_EXTRACTION
from app.models.document import Document
from app.models.ingestion import (
    DocumentChunk,
    DocumentExtraction,
    DocumentProcessingJob,
)
from app.models.user import User
from app.schemas.knowledge_base import (
    KnowledgeBaseDocumentExtractionResponse,
    KnowledgeBaseJobItem,
    KnowledgeBaseJobListResponse,
    KnowledgeBaseOverviewResponse,
)
from app.services import processing_service

_SENSITIVE_ERROR_RE = re.compile(
    r"traceback|c:\\|/app/|/home/|/users/|/tmp/|api[_-]?key|bearer\s+[a-z0-9]",
    re.IGNORECASE,
)


def _sanitize_job_error_message(
    error_code: str | None, error_message: str | None
) -> str | None:
    if not error_message:
        return None
    cleaned = error_message.strip()
    if not cleaned:
        return None
    if _SENSITIVE_ERROR_RE.search(cleaned):
        return (
            f"Processing failed ({error_code})."
            if error_code
            else "Document processing failed."
        )
    return cleaned[:240]


def _is_embedding_provider_configured(settings: Settings) -> bool:
    try:
        svc = build_embedding_service(settings)
        provider = svc.registry.get(svc.provider_id)
        return bool(provider.is_configured())
    except Exception:
        return False


def get_knowledge_base_overview(
    db: Session,
    *,
    user: User,
    vector_store: QdrantVectorStore | None = None,
    settings: Settings | None = None,
) -> KnowledgeBaseOverviewResponse:
    """Aggregate real PostgreSQL document/chunk/job counts and Qdrant index health."""
    active_settings = settings or get_settings()

    doc_row = db.execute(
        select(
            func.count(Document.id),
            func.coalesce(
                func.sum(case((Document.embedding_status == "completed", 1), else_=0)),
                0,
            ),
            func.coalesce(
                func.sum(case((Document.processing_status == "completed", 1), else_=0)),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (Document.processing_status.in_(("queued", "processing")))
                            | (Document.embedding_status.in_(("queued", "processing"))),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (Document.processing_status.in_(("failed", "requires_ocr")))
                            | (Document.embedding_status == "failed"),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
            func.max(Document.embedded_at),
        ).where(Document.owner_id == user.id)
    ).one()

    chunk_row = db.execute(
        select(
            func.count(DocumentChunk.id),
            func.coalesce(
                func.sum(
                    case(
                        (
                            DocumentChunk.embedded_at.is_not(None)
                            & (
                                DocumentChunk.embedded_content_hash
                                == DocumentChunk.content_hash
                            ),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
        )
        .select_from(DocumentChunk)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(Document.owner_id == user.id, DocumentChunk.user_id == user.id)
    ).one()

    job_row = db.execute(
        select(
            func.count(DocumentProcessingJob.id),
            func.coalesce(
                func.sum(
                    case((DocumentProcessingJob.status == "queued", 1), else_=0)
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case((DocumentProcessingJob.status == "processing", 1), else_=0)
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case((DocumentProcessingJob.status == "completed", 1), else_=0)
                ),
                0,
            ),
            func.coalesce(
                func.sum(case((DocumentProcessingJob.status == "failed", 1), else_=0)),
                0,
            ),
        )
        .select_from(DocumentProcessingJob)
        .join(Document, Document.id == DocumentProcessingJob.document_id)
        .where(Document.owner_id == user.id, DocumentProcessingJob.user_id == user.id)
    ).one()

    last_extracted_at = db.scalar(
        select(func.max(DocumentExtraction.updated_at))
        .select_from(DocumentExtraction)
        .join(Document, Document.id == DocumentExtraction.document_id)
        .where(Document.owner_id == user.id, DocumentExtraction.user_id == user.id)
    )

    store = vector_store or build_qdrant_vector_store(active_settings)
    qdrant_overview = store.get_collection_overview(
        model_id=active_settings.embedding_model,
        dimensions=active_settings.embedding_dimensions,
        user_id=user.id,
    )

    return KnowledgeBaseOverviewResponse(
        total_documents=int(doc_row[0] or 0),
        indexed_documents=int(doc_row[1] or 0),
        extracted_documents=int(doc_row[2] or 0),
        processing_documents=int(doc_row[3] or 0),
        failed_documents=int(doc_row[4] or 0),
        total_chunks=int(chunk_row[0] or 0),
        embedded_chunks=int(chunk_row[1] or 0),
        total_jobs=int(job_row[0] or 0),
        queued_jobs=int(job_row[1] or 0),
        processing_jobs=int(job_row[2] or 0),
        completed_jobs=int(job_row[3] or 0),
        failed_jobs=int(job_row[4] or 0),
        last_indexed_at=doc_row[5],
        last_extracted_at=last_extracted_at,
        embedding_enabled=bool(active_settings.embedding_enabled),
        embedding_provider=active_settings.embedding_provider,
        embedding_model=active_settings.embedding_model,
        embedding_dimensions=int(active_settings.embedding_dimensions),
        embedding_batch_size=int(active_settings.embedding_batch_size),
        embedding_provider_configured=_is_embedding_provider_configured(active_settings),
        qdrant_status=str(qdrant_overview["qdrant_status"]),
        qdrant_detail=str(qdrant_overview["qdrant_detail"]),
        collections_count=qdrant_overview["collections_count"],  # type: ignore[arg-type]
        collection_name=str(qdrant_overview["collection_name"]),
        collection_exists=bool(qdrant_overview["collection_exists"]),
        collection_compatible=qdrant_overview["collection_compatible"],  # type: ignore[arg-type]
        collection_points_count=qdrant_overview["collection_points_count"],  # type: ignore[arg-type]
        collection_indexed_vectors_count=qdrant_overview[
            "collection_indexed_vectors_count"
        ],  # type: ignore[arg-type]
        user_vectors_count=qdrant_overview["user_vectors_count"],  # type: ignore[arg-type]
    )


def get_document_extraction_content(
    db: Session,
    *,
    document_id: uuid.UUID,
    user: User,
    max_chars: int = 50000,
) -> KnowledgeBaseDocumentExtractionResponse:
    """Return bounded normalized extracted text and metadata for an authorized document."""
    document = processing_service._authorize_document_access(
        db, document_id=document_id, user=user
    )
    proc_status = processing_service.get_document_processing_status(
        db, document_id=document.id, user=user
    )
    extraction = db.scalar(
        select(DocumentExtraction).where(
            DocumentExtraction.document_id == document.id
        )
    )

    if extraction is None:
        return KnowledgeBaseDocumentExtractionResponse(
            document_id=document.id,
            original_filename=document.original_filename,
            file_type=document.file_type,
            mime_type=document.mime_type,
            file_size=document.file_size,
            project_id=document.project_id,
            processing_status=proc_status.processing_status,
            embedding_status=proc_status.embedding_status,
            embedding_enabled=proc_status.embedding_enabled,
            embedded_model=proc_status.embedded_model,
            embedded_dimensions=proc_status.embedded_dimensions,
            embedded_at=proc_status.embedded_at,
            embedding_error_code=proc_status.embedding_error_code,
            created_at=document.created_at,
            updated_at=document.updated_at,
            has_extraction=False,
            normalized_text=None,
            returned_chars=0,
            total_chars=0,
            truncated=False,
            page_count=proc_status.page_count,
            word_count=proc_status.word_count,
            char_count=proc_status.char_count,
            chunks_count=proc_status.chunks_count,
            embedded_chunks_count=proc_status.embedded_chunks_count,
            source_metadata=proc_status.source_metadata,
            latest_job=proc_status.latest_job,
            latest_embedding_job=proc_status.latest_embedding_job,
        )

    full_text = extraction.normalized_text or ""
    total_chars = len(full_text)
    truncated = total_chars > max_chars
    bounded_text = full_text[:max_chars] if truncated else full_text

    return KnowledgeBaseDocumentExtractionResponse(
        document_id=document.id,
        original_filename=document.original_filename,
        file_type=document.file_type,
        mime_type=document.mime_type,
        file_size=document.file_size,
        project_id=document.project_id,
        processing_status=proc_status.processing_status,
        embedding_status=proc_status.embedding_status,
        embedding_enabled=proc_status.embedding_enabled,
        embedded_model=proc_status.embedded_model,
        embedded_dimensions=proc_status.embedded_dimensions,
        embedded_at=proc_status.embedded_at,
        embedding_error_code=proc_status.embedding_error_code,
        created_at=document.created_at,
        updated_at=document.updated_at,
        has_extraction=True,
        normalized_text=bounded_text,
        returned_chars=len(bounded_text),
        total_chars=total_chars,
        truncated=truncated,
        page_count=proc_status.page_count,
        word_count=proc_status.word_count,
        char_count=proc_status.char_count,
        chunks_count=proc_status.chunks_count,
        embedded_chunks_count=proc_status.embedded_chunks_count,
        source_metadata=proc_status.source_metadata,
        latest_job=proc_status.latest_job,
        latest_embedding_job=proc_status.latest_embedding_job,
    )


def list_knowledge_base_jobs(
    db: Session,
    *,
    user: User,
    status_filter: str | None = None,
    job_type: str | None = None,
    search: str | None = None,
    limit: int = 25,
    offset: int = 0,
) -> KnowledgeBaseJobListResponse:
    """List paginated ingestion and embedding jobs owned by the current user."""
    base_filters = [
        DocumentProcessingJob.user_id == user.id,
        Document.owner_id == user.id,
    ]
    if status_filter:
        base_filters.append(DocumentProcessingJob.status == status_filter.strip().lower())
    if job_type:
        norm_type = job_type.strip().lower()
        if norm_type in {JOB_TYPE_EXTRACTION, JOB_TYPE_EMBEDDING}:
            base_filters.append(DocumentProcessingJob.job_type == norm_type)
        else:
            base_filters.append(DocumentProcessingJob.job_type == norm_type)
    if search and search.strip():
        escaped = (
            search.strip()
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        base_filters.append(Document.original_filename.ilike(f"%{escaped}%", escape="\\"))

    total = (
        db.scalar(
            select(func.count(DocumentProcessingJob.id))
            .select_from(DocumentProcessingJob)
            .join(Document, Document.id == DocumentProcessingJob.document_id)
            .where(*base_filters)
        )
        or 0
    )

    chunk_counts_sq = (
        select(
            DocumentChunk.document_id.label("doc_id"),
            func.count(DocumentChunk.id).label("chunks_count"),
        )
        .group_by(DocumentChunk.document_id)
        .subquery()
    )

    rows = db.execute(
        select(
            DocumentProcessingJob,
            Document.original_filename,
            Document.file_type,
            Document.processing_status,
            Document.embedding_status,
            func.coalesce(chunk_counts_sq.c.chunks_count, 0),
        )
        .join(Document, Document.id == DocumentProcessingJob.document_id)
        .outerjoin(
            chunk_counts_sq, chunk_counts_sq.c.doc_id == DocumentProcessingJob.document_id
        )
        .where(*base_filters)
        .order_by(DocumentProcessingJob.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    items = [
        KnowledgeBaseJobItem(
            id=job.id,
            document_id=job.document_id,
            document_name=str(doc_name),
            file_type=str(file_type),
            project_id=job.project_id,
            job_type=job.job_type,
            status=job.status,
            document_processing_status=str(doc_proc_status),
            document_embedding_status=str(doc_emb_status),
            chunks_count=int(chunks_count or 0),
            attempt_count=job.attempt_count,
            max_attempts=job.max_attempts,
            error_code=job.error_code,
            error_message=_sanitize_job_error_message(job.error_code, job.error_message),
            created_at=job.created_at,
            started_at=job.started_at,
            completed_at=job.completed_at,
            updated_at=job.updated_at,
        )
        for job, doc_name, file_type, doc_proc_status, doc_emb_status, chunks_count in rows
    ]

    return KnowledgeBaseJobListResponse(
        items=items,
        total=int(total),
        limit=limit,
        offset=offset,
    )
