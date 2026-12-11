"""Authenticated processing job endpoints."""

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.core.database import get_db
from app.ingestion.schemas.processing import ProcessingJobResponse
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.services import processing_service

router = APIRouter(prefix="/processing", tags=["Processing"])


@router.get(
    "/jobs/{job_id}",
    response_model=ProcessingJobResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Processing job not found"},
    },
    summary="Get document processing job details by ID",
)
def get_processing_job(
    job_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return processing_service.get_processing_job(
        db, job_id=job_id, user=current_user
    )
