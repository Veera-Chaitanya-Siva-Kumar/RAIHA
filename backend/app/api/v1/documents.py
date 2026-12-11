import uuid

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.core.config import get_settings
from app.core.database import get_db
from app.ingestion.schemas.processing import (
    DocumentChunkListResponse,
    DocumentProcessingStatusResponse,
    ProcessingJobResponse,
)
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.document import DocumentListResponse, DocumentResponse
from app.services import document_service, processing_service

router = APIRouter(prefix="/documents", tags=["Documents"])


@router.post(
    "/upload",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid filename, extension, or empty file"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Forbidden project access"},
        404: {"model": ErrorResponse, "description": "Referenced project not found"},
        413: {"model": ErrorResponse, "description": "Uploaded file exceeds size limit"},
        415: {"model": ErrorResponse, "description": "Unsupported MIME type"},
    },
    summary="Upload and register a document",
)
async def upload_document(
    file: UploadFile = File(...),
    project_id: uuid.UUID | None = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    document = await document_service.upload_document(
        db,
        owner=current_user,
        upload=file,
        project_id=project_id,
    )
    return DocumentResponse.model_validate(document)


@router.get(
    "",
    response_model=DocumentListResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
    },
    summary="List documents owned by the authenticated user",
)
def list_documents(
    project_id: uuid.UUID | None = Query(default=None),
    file_type: str | None = Query(default=None),
    search: str | None = Query(default=None, max_length=150),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    items, total = document_service.list_documents(
        db,
        user=current_user,
        project_id=project_id,
        file_type=file_type,
        search=search,
        limit=limit,
        offset=offset,
    )
    return DocumentListResponse(
        items=[DocumentResponse.model_validate(doc) for doc in items],
        total=total,
        embedding_enabled=get_settings().embedding_enabled,
    )


@router.get(
    "/{document_id}",
    response_model=DocumentResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Document not found"},
    },
    summary="Get document metadata by ID",
)
def get_document(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    document = document_service.get_document_for_user(
        db, document_id=document_id, user=current_user
    )
    return DocumentResponse.model_validate(document)


@router.get(
    "/{document_id}/download",
    responses={
        200: {"description": "Binary document download"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Document or stored file not found"},
    },
    summary="Download a stored document",
)
def download_document(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    document, file_path = document_service.get_document_download_path(
        db, document_id=document_id, user=current_user
    )
    return FileResponse(
        path=file_path,
        media_type=document.mime_type,
        filename=document.original_filename,
    )


@router.delete(
    "/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Document not found"},
    },
    summary="Delete a document and its stored file",
)
def delete_document(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    document_service.delete_document(
        db, document_id=document_id, user=current_user
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{document_id}/processing-status",
    response_model=DocumentProcessingStatusResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Document not found"},
    },
    summary="Get document intelligence processing status and metadata",
)
def get_document_processing_status(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return processing_service.get_document_processing_status(
        db, document_id=document_id, user=current_user
    )


@router.get(
    "/{document_id}/chunks",
    response_model=DocumentChunkListResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Document not found"},
    },
    summary="List normalized text chunks for a processed document",
)
def list_document_chunks(
    document_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return processing_service.list_document_chunks(
        db,
        document_id=document_id,
        user=current_user,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/{document_id}/retry-processing",
    response_model=ProcessingJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        400: {"model": ErrorResponse, "description": "Unsupported document format"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Document not found"},
        409: {"model": ErrorResponse, "description": "Processing job already active"},
    },
    summary="Re-enqueue a document for extraction and chunking",
)
def retry_document_processing(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return processing_service.retry_document_processing(
        db, document_id=document_id, user=current_user
    )


@router.post(
    "/{document_id}/retry-embedding",
    response_model=ProcessingJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        400: {"model": ErrorResponse, "description": "Document ineligible for embedding"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Document not found"},
        409: {"model": ErrorResponse, "description": "Extraction still in progress"},
        503: {"model": ErrorResponse, "description": "Embeddings disabled or provider unconfigured"},
    },
    summary="Idempotently enqueue an embedding job for an extracted document",
)
def retry_document_embedding(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return processing_service.retry_document_embedding(
        db, document_id=document_id, user=current_user
    )
