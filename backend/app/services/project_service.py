import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.project import Project
from app.models.user import User
from app.schemas.project import ProjectCreate, ProjectUpdate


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
    db: Session, *, user: User, limit: int = 50, offset: int = 0
) -> tuple[list[Project], int]:
    base_query = select(Project)
    count_query = select(func.count(Project.id))

    if user.role != "admin":
        base_query = base_query.where(Project.owner_id == user.id)
        count_query = count_query.where(Project.owner_id == user.id)

    total = db.scalar(count_query) or 0
    items = list(
        db.scalars(
            base_query.order_by(Project.created_at.desc()).limit(limit).offset(offset)
        ).all()
    )
    return items, total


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


def delete_project(db: Session, *, project_id: uuid.UUID, user: User) -> None:
    project = get_project_for_user(db, project_id=project_id, user=user)
    db.delete(project)
    db.commit()
