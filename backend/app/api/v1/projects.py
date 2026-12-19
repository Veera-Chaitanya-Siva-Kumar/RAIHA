import uuid

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.document import DocumentResponse
from app.schemas.project import (
    ProjectCreate,
    ProjectListResponse,
    ProjectResponse,
    ProjectUpdate,
)
from app.services import project_service

router = APIRouter(prefix="/projects", tags=["Projects"])


@router.post(
    "",
    response_model=ProjectResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        409: {"model": ErrorResponse, "description": "Duplicate project name"},
    },
    summary="Create a new project",
)
def create_project(
    payload: ProjectCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    project = project_service.create_project(db, owner=current_user, payload=payload)
    return project_service.build_project_response(db, project)


@router.get(
    "",
    response_model=ProjectListResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
    },
    summary="List projects accessible to the authenticated user",
)
def list_projects(
    search: str | None = Query(default=None, max_length=150),
    sort_by: str = Query(default="updated_at", pattern="^(updated_at|created_at|name)$"),
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    items, total = project_service.list_projects(
        db,
        user=current_user,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return ProjectListResponse(items=items, total=total)


@router.get(
    "/{project_id}",
    response_model=ProjectResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Project not found"},
    },
    summary="Get a single project by ID",
)
def get_project(
    project_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    project = project_service.get_project_for_user(
        db, project_id=project_id, user=current_user
    )
    return project_service.build_project_response(db, project)


@router.patch(
    "/{project_id}",
    response_model=ProjectResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Project not found"},
        409: {"model": ErrorResponse, "description": "Duplicate project name"},
    },
    summary="Update project name or description",
)
def update_project(
    project_id: uuid.UUID,
    payload: ProjectUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    project = project_service.update_project(
        db, project_id=project_id, user=current_user, payload=payload
    )
    return project_service.build_project_response(db, project)


@router.post(
    "/{project_id}/documents/{document_id}",
    response_model=DocumentResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Project or document not found"},
    },
    summary="Associate an existing owned document with a project",
)
def attach_document_to_project(
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    doc = project_service.attach_document_to_project(
        db, project_id=project_id, document_id=document_id, user=current_user
    )
    return DocumentResponse.model_validate(doc)


@router.delete(
    "/{project_id}/documents/{document_id}",
    response_model=DocumentResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {
            "model": ErrorResponse,
            "description": "Project, document, or association not found",
        },
    },
    summary="Safely remove a document association from a project without deleting the document",
)
def remove_document_from_project(
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    doc = project_service.remove_document_from_project(
        db, project_id=project_id, document_id=document_id, user=current_user
    )
    return DocumentResponse.model_validate(doc)


@router.delete(
    "/{project_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Project not found"},
    },
    summary="Delete a project safely (unlinks associated documents without deleting them)",
)
def delete_project(
    project_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    project_service.delete_project(db, project_id=project_id, user=current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
