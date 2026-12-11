import io
import re
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.ai.vector_store import build_qdrant_vector_store
from app.ingestion.jobs.cleanup import VectorCleanupManager
from app.ingestion.jobs.manager import ProcessingJobManager
from app.models.document import Document
from app.models.user import User
from app.services.project_service import get_project_for_user
from app.services.storage_service import LocalStorageBackend, StorageBackend, StorageError

# Strict per-extension MIME allowlist to prevent executable/HTML spoofing
EXTENSION_MIME_ALLOWLIST: dict[str, set[str]] = {
    ".pdf": {"application/pdf"},
    ".docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/zip",
    },
    ".doc": {"application/msword"},
    ".txt": {"text/plain"},
    ".md": {"text/markdown", "text/plain"},
    ".csv": {"text/csv", "application/csv", "text/plain"},
    ".xlsx": {
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/zip",
    },
    ".fig": {"application/octet-stream", "application/zip"},
    ".json": {"application/json", "text/json", "text/plain"},
    ".py": {"text/x-python", "text/plain", "application/x-python-code"},
    ".ts": {"text/typescript", "application/typescript", "text/plain"},
    ".tsx": {"text/typescript", "application/typescript", "text/plain"},
    ".js": {"application/javascript", "text/javascript", "text/plain"},
}

EXTENSION_TYPE_LABEL: dict[str, str] = {
    ".pdf": "PDF",
    ".docx": "DOCX",
    ".doc": "DOCX",
    ".txt": "TXT",
    ".md": "TXT",
    ".csv": "CSV",
    ".xlsx": "CSV",
    ".fig": "FIGMA",
    ".json": "CODE",
    ".py": "CODE",
    ".ts": "CODE",
    ".tsx": "CODE",
    ".js": "CODE",
}


def get_storage_backend() -> StorageBackend:
    settings = get_settings()
    return LocalStorageBackend(settings.resolved_storage_path)


def _sanitize_original_filename(raw_name: str | None) -> str:
    if not raw_name or "\x00" in raw_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A valid filename is required.",
        )
    # Strip any directory segments (including Windows backslashes or POSIX slashes)
    cleaned = raw_name.replace("\\", "/").split("/")[-1].strip()
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", cleaned)
    if not cleaned or cleaned in {".", ".."}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid filename.",
        )
    return cleaned[:255]


def _validate_uploaded_content(ext: str, raw_bytes: bytes) -> None:
    """Validate file content signatures beyond extension and MIME headers."""
    if ext == ".pdf":
        if not raw_bytes.lstrip().startswith(b"%PDF-"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="File content does not match PDF signature.",
            )
        return

    if ext == ".docx":
        if not raw_bytes.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="File content does not match DOCX archive signature.",
            )
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as archive:
                if "word/document.xml" not in archive.namelist():
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="DOCX file is missing required document content.",
                    )
        except zipfile.BadZipFile as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="File content is not a valid DOCX archive.",
            ) from exc
        return

    if ext in {".txt", ".md"}:
        has_utf16_or_utf32_bom = raw_bytes.startswith(
            (b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff")
        )
        if b"\x00" in raw_bytes and not has_utf16_or_utf32_bom:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Text file appears to contain binary content.",
            )


async def upload_document(
    db: Session,
    *,
    owner: User,
    upload: UploadFile,
    project_id: uuid.UUID | None = None,
    storage: StorageBackend | None = None,
) -> Document:
    settings = get_settings()
    storage_backend = storage or get_storage_backend()

    if project_id is not None:
        get_project_for_user(db, project_id=project_id, user=owner)

    original_filename = _sanitize_original_filename(upload.filename)
    ext = Path(original_filename).suffix.lower()

    if not ext or ext not in settings.allowed_extension_set:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File extension '{ext or '(none)'}' is not permitted.",
        )

    mime_type = (upload.content_type or "").split(";")[0].strip().lower()
    allowed_mimes = EXTENSION_MIME_ALLOWLIST.get(ext, set())
    if not mime_type or mime_type not in allowed_mimes:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"MIME type '{mime_type or 'unknown'}' is not allowed for '{ext}' files.",
        )

    # Read bounded chunks to enforce max_upload_size_bytes safely
    chunks: list[bytes] = []
    total_size = 0
    chunk_size = 64 * 1024
    while True:
        chunk = await upload.read(chunk_size)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > settings.max_upload_size_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=(
                    f"File exceeds maximum allowed size of "
                    f"{settings.max_upload_size_bytes} bytes."
                ),
            )
        chunks.append(chunk)

    if total_size == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file cannot be empty.",
        )

    raw_bytes = b"".join(chunks)
    _validate_uploaded_content(ext, raw_bytes)

    safe_filename = f"{uuid.uuid4().hex}{ext}"
    now = datetime.now(timezone.utc)
    storage_key = f"{owner.id}/{now.year:04d}/{now.month:02d}/{safe_filename}"

    try:
        stored_rel_path = storage_backend.save_bytes(storage_key, raw_bytes)
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to persist file to storage.",
        ) from exc

    document = Document(
        filename=safe_filename,
        original_filename=original_filename,
        file_type=EXTENSION_TYPE_LABEL.get(ext, ext.lstrip(".").upper()),
        mime_type=mime_type,
        file_size=total_size,
        storage_path=stored_rel_path,
        owner_id=owner.id,
        project_id=project_id,
        processing_status="pending",
    )
    db.add(document)
    db.flush()

    if ProcessingJobManager.is_extractable(document):
        ProcessingJobManager().enqueue_job(db, document, commit=False)

    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        # Compensate so no orphaned file remains on disk
        try:
            storage_backend.delete(stored_rel_path)
        except StorageError:
            pass
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to save document metadata.",
        ) from exc

    db.refresh(document)
    return document


def list_documents(
    db: Session,
    *,
    user: User,
    project_id: uuid.UUID | None = None,
    file_type: str | None = None,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Document], int]:
    base_query = select(Document)
    count_query = select(func.count(Document.id))

    if user.role != "admin":
        base_query = base_query.where(Document.owner_id == user.id)
        count_query = count_query.where(Document.owner_id == user.id)

    if project_id is not None:
        base_query = base_query.where(Document.project_id == project_id)
        count_query = count_query.where(Document.project_id == project_id)

    if file_type:
        normalized_type = file_type.strip().upper()
        base_query = base_query.where(Document.file_type == normalized_type)
        count_query = count_query.where(Document.file_type == normalized_type)

    if search:
        pattern = f"%{search.strip()}%"
        base_query = base_query.where(Document.original_filename.ilike(pattern))
        count_query = count_query.where(Document.original_filename.ilike(pattern))

    total = db.scalar(count_query) or 0
    items = list(
        db.scalars(
            base_query.order_by(Document.created_at.desc()).limit(limit).offset(offset)
        ).all()
    )
    return items, total


def get_document_for_user(
    db: Session, *, document_id: uuid.UUID, user: User
) -> Document:
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )
    if document.owner_id != user.id and user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this document.",
        )
    return document


def get_document_download_path(
    db: Session,
    *,
    document_id: uuid.UUID,
    user: User,
    storage: StorageBackend | None = None,
) -> tuple[Document, Path]:
    document = get_document_for_user(db, document_id=document_id, user=user)
    storage_backend = storage or get_storage_backend()
    try:
        file_path = storage_backend.open_path(document.storage_path)
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document file is missing from storage.",
        ) from exc
    return document, file_path


def delete_document(
    db: Session,
    *,
    document_id: uuid.UUID,
    user: User,
    storage: StorageBackend | None = None,
) -> None:
    document = get_document_for_user(db, document_id=document_id, user=user)
    settings = get_settings()
    storage_path = document.storage_path
    storage_backend = storage or get_storage_backend()
    should_cleanup_vectors = (
        settings.embedding_enabled
        or document.embedding_status != "pending"
        or document.embedded_at is not None
    )
    cleanup_manager = VectorCleanupManager()

    try:
        cleanup_task = None
        if should_cleanup_vectors:
            cleanup_task = cleanup_manager.enqueue_document_deletion_cleanup(
                db, document_id=document.id, commit=False
            )
        db.delete(document)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete document record.",
        ) from exc

    try:
        storage_backend.delete(storage_path)
    except StorageError:
        # DB row is already deleted cleanly; storage cleanup failure can be retried out-of-band
        pass

    if cleanup_task is not None:
        try:
            vector_store = build_qdrant_vector_store(settings)
            cleanup_manager.process_cleanup_task(
                db, cleanup_task, vector_store=vector_store
            )
        except Exception:
            # Durable VectorCleanupTask stays queued in PostgreSQL for worker retry
            pass
