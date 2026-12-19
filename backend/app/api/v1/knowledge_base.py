"""Authenticated Knowledge Base workspace API endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.ai.vector_store import QdrantVectorStore, build_qdrant_vector_store
from app.api.deps import get_current_active_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.knowledge_base import (
    KnowledgeBaseDocumentExtractionResponse,
    KnowledgeBaseJobListResponse,
    KnowledgeBaseOverviewResponse,
)
from app.services import knowledge_base_service

router = APIRouter(prefix="/knowledge-base", tags=["Knowledge Base"])


def get_kb_vector_store() -> QdrantVectorStore:
    return build_qdrant_vector_store()


@router.get(
    "/overview",
    response_model=KnowledgeBaseOverviewResponse,
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
    summary="Get authenticated Knowledge Base metrics, embedding configuration, and vector health",
)
def get_overview(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    vector_store: QdrantVectorStore = Depends(get_kb_vector_store),
):
    return knowledge_base_service.get_knowledge_base_overview(
        db,
        user=current_user,
        vector_store=vector_store,
    )


@router.get(
    "/documents/{document_id}/extraction",
    response_model=KnowledgeBaseDocumentExtractionResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Document not found"},
    },
    summary="Get extracted text and metadata for an owned document",
)
def get_document_extraction(
    document_id: uuid.UUID,
    max_chars: int = Query(default=50000, ge=500, le=200000),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return knowledge_base_service.get_document_extraction_content(
        db,
        document_id=document_id,
        user=current_user,
        max_chars=max_chars,
    )


@router.get(
    "/jobs",
    response_model=KnowledgeBaseJobListResponse,
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
    summary="List paginated document ingestion and embedding jobs for the current user",
)
def list_ingestion_jobs(
    status: str | None = Query(default=None, pattern="^(queued|processing|completed|failed)$"),
    job_type: str | None = Query(default=None, pattern="^(extraction|embedding)$"),
    search: str | None = Query(default=None, max_length=150),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return knowledge_base_service.list_knowledge_base_jobs(
        db,
        user=current_user,
        status_filter=status,
        job_type=job_type,
        search=search,
        limit=limit,
        offset=offset,
    )
