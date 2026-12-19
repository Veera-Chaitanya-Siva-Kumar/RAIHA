import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.vector_store import build_qdrant_vector_store
from app.core.config import get_settings
from app.models.document import Document
from app.models.ingestion import (
    DocumentChunk,
    DocumentExtraction,
    DocumentProcessingJob,
)
from app.models.project import Project
from app.models.user import User
from app.schemas.project import ProjectCreate, ProjectResponse, ProjectUpdate


def _sync_document_project_vectors(
    *, document: Document, owner_id: uuid.UUID, project_id: uuid.UUID | None
) -> None:
    if (
        document.embedding_status != "completed"
        or not document.embedded_model
        or not document.embedded_dimensions
    ):
        return
    try:
        settings = get_settings()
        store = build_qdrant_vector_store(settings)
        collection_name = store.collection_name_for(
            document.embedded_model, document.embedded_dimensions
        )
        store.update_document_project_payload(
            collection_name,
            document_id=document.id,
            user_id=owner_id,
            project_id=project_id,
        )
    except Exception:
        pass


def build_project_response(db: Session, project: Project) -> ProjectResponse:
    count = (
        db.scalar(
            select(func.count(Document.id)).where(Document.project_id == project.id)
        )
        or 0
    )
    resp = ProjectResponse.model_validate(project)
    resp.document_count = int(count)
    resp.status = "active"
    return resp


def create_project(
    db: Session, *, owner: User, payload: ProjectCreate
) -> Project:
    project = Project(
        name=payload.name,
        description=payload.description,
        owner_id=owner.id,
    )
    db.add(project)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A project with this name already exists.",
        ) from exc
    db.refresh(project)
    return project


def list_projects(
    db: Session,
    *,
    user: User,
    search: str | None = None,
    sort_by: str = "updated_at",
    sort_order: str = "desc",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[ProjectResponse], int]:
    base_filters = []
    if user.role != "admin":
        base_filters.append(Project.owner_id == user.id)

    if search and search.strip():
        escaped = (
            search.strip()
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        pattern = f"%{escaped}%"
        base_filters.append(
            Project.name.ilike(pattern, escape="\\")
            | Project.description.ilike(pattern, escape="\\")
        )

    count_query = select(func.count(Project.id)).where(*base_filters)
    total = db.scalar(count_query) or 0

    sort_col = {
        "updated_at": Project.updated_at,
        "created_at": Project.created_at,
        "name": Project.name,
    }.get(sort_by, Project.updated_at)
    order_expr = sort_col.asc() if sort_order == "asc" else sort_col.desc()

    doc_counts_sq = (
        select(
            Document.project_id.label("proj_id"),
            func.count(Document.id).label("doc_count"),
        )
        .where(Document.project_id.is_not(None))
        .group_by(Document.project_id)
        .subquery()
    )

    rows = db.execute(
        select(Project, func.coalesce(doc_counts_sq.c.doc_count, 0))
        .outerjoin(doc_counts_sq, doc_counts_sq.c.proj_id == Project.id)
        .where(*base_filters)
        .order_by(order_expr, Project.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    items: list[ProjectResponse] = []
    for project, doc_count in rows:
        item = ProjectResponse.model_validate(project)
        item.document_count = int(doc_count or 0)
        item.status = "active"
        items.append(item)
    return items, int(total)


def get_project_for_user(
    db: Session, *, project_id: uuid.UUID, user: User
) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found.",
        )
    if project.owner_id != user.id and user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this project.",
        )
    return project


def update_project(
    db: Session,
    *,
    project_id: uuid.UUID,
    user: User,
    payload: ProjectUpdate,
) -> Project:
    project = get_project_for_user(db, project_id=project_id, user=user)

    if payload.name is not None:
        project.name = payload.name
    if "description" in payload.model_fields_set:
        project.description = payload.description

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A project with this name already exists.",
        ) from exc
    db.refresh(project)
    return project


def attach_document_to_project(
    db: Session,
    *,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    user: User,
) -> Document:
    project = get_project_for_user(db, project_id=project_id, user=user)
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )
    if document.owner_id != user.id and user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to modify this document.",
        )

    document.project_id = project.id
    project.updated_at = datetime.now(timezone.utc)
    db.execute(
        update(DocumentExtraction)
        .where(DocumentExtraction.document_id == document.id)
        .values(project_id=project.id)
    )
    db.execute(
        update(DocumentChunk)
        .where(DocumentChunk.document_id == document.id)
        .values(project_id=project.id)
    )
    db.execute(
        update(DocumentProcessingJob)
        .where(DocumentProcessingJob.document_id == document.id)
        .values(project_id=project.id)
    )
    db.commit()
    db.refresh(document)

    _sync_document_project_vectors(
        document=document, owner_id=document.owner_id, project_id=project.id
    )
    return document


def remove_document_from_project(
    db: Session,
    *,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    user: User,
) -> Document:
    project = get_project_for_user(db, project_id=project_id, user=user)
    document = db.get(Document, document_id)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )
    if document.owner_id != user.id and user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to modify this document.",
        )
    if document.project_id != project.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document is not associated with this project.",
        )

    document.project_id = None
    project.updated_at = datetime.now(timezone.utc)
    db.execute(
        update(DocumentExtraction)
        .where(DocumentExtraction.document_id == document.id)
        .values(project_id=None)
    )
    db.execute(
        update(DocumentChunk)
        .where(DocumentChunk.document_id == document.id)
        .values(project_id=None)
    )
    db.execute(
        update(DocumentProcessingJob)
        .where(DocumentProcessingJob.document_id == document.id)
        .values(project_id=None)
    )
    db.commit()
    db.refresh(document)

    _sync_document_project_vectors(
        document=document, owner_id=document.owner_id, project_id=None
    )
    return document


def delete_project(db: Session, *, project_id: uuid.UUID, user: User) -> None:
    project = get_project_for_user(db, project_id=project_id, user=user)
    affected_docs = list(
        db.scalars(select(Document).where(Document.project_id == project.id)).all()
    )
    db.execute(
        update(DocumentExtraction)
        .where(DocumentExtraction.project_id == project.id)
        .values(project_id=None)
    )
    db.execute(
        update(DocumentChunk)
        .where(DocumentChunk.project_id == project.id)
        .values(project_id=None)
    )
    db.execute(
        update(DocumentProcessingJob)
        .where(DocumentProcessingJob.project_id == project.id)
        .values(project_id=None)
    )
    db.execute(
        update(Document)
        .where(Document.project_id == project.id)
        .values(project_id=None)
    )
    db.delete(project)
    db.commit()

    for doc in affected_docs:
        _sync_document_project_vectors(
            document=doc, owner_id=doc.owner_id, project_id=None
        )
