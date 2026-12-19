"""Authenticated Reports workspace endpoints: generation, library CRUD & PDF/DOCX exports."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.ai.core.exceptions import AIRateLimitExceededError
from app.ai.core.runtime import AIRuntime, get_ai_runtime
from app.ai.rag import RAGService, build_rag_service
from app.api.deps import get_current_active_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.report import (
    ReportGenerateRequest,
    ReportListResponse,
    ReportResponse,
    ReportsDashboardResponse,
    ReportUpdateRequest,
)
from app.services import report_export, report_service

router = APIRouter(prefix="/reports", tags=["Reports"])


def get_report_rag_service(runtime: AIRuntime = Depends(get_ai_runtime)) -> RAGService:
    return build_rag_service(runtime=runtime)


@router.get(
    "/dashboard",
    response_model=ReportsDashboardResponse,
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
    summary="Get Reports dashboard metrics, category distribution, and recent reports",
)
def get_dashboard(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return report_service.get_dashboard_summary(db, user=current_user)


@router.post(
    "/generate",
    response_model=ReportResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid provider, model, or filter"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Project or document access forbidden"},
        404: {"model": ErrorResponse, "description": "Project, document, or model not found"},
        429: {"model": ErrorResponse, "description": "AI request rate limit exceeded"},
    },
    summary="Generate and persist a structured Markdown report using AI Core and grounded RAG",
)
async def generate_report(
    payload: ReportGenerateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
    rag_service: RAGService = Depends(get_report_rag_service),
):
    try:
        return await report_service.generate_report(
            db,
            owner=current_user,
            payload=payload,
            runtime=runtime,
            rag_service=rag_service,
        )
    except AIRateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=exc.message,
        ) from exc


@router.get(
    "",
    response_model=ReportListResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Project access forbidden"},
        404: {"model": ErrorResponse, "description": "Project not found"},
    },
    summary="List, search, filter, and sort user-owned generated reports",
)
def list_reports(
    search: str | None = Query(default=None, max_length=200),
    category: str | None = Query(
        default=None,
        pattern="^(document_summary|project_report|research_report|technical_report|general_ai)$",
    ),
    status_filter: str | None = Query(
        default=None, alias="status", pattern="^(generating|completed|failed)$"
    ),
    project_id: uuid.UUID | None = Query(default=None),
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    items, total = report_service.list_reports(
        db,
        user=current_user,
        search=search,
        category=category,
        status_filter=status_filter,
        project_id=project_id,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return ReportListResponse(items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/{report_id}",
    response_model=ReportResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Report not found"},
    },
    summary="Get full report details and Markdown content",
)
def get_report(
    report_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    report = report_service.get_report_for_user(db, report_id=report_id, user=current_user)
    return report_service.build_report_response(db, report)


@router.patch(
    "/{report_id}",
    response_model=ReportResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Report not found"},
    },
    summary="Update saved report title, category, or Markdown content",
)
def update_report(
    report_id: uuid.UUID,
    payload: ReportUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    report = report_service.get_report_for_user(db, report_id=report_id, user=current_user)
    return report_service.update_report(db, report=report, payload=payload)


@router.delete(
    "/{report_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Report not found"},
    },
    summary="Delete a generated report",
)
def delete_report(
    report_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    report = report_service.get_report_for_user(db, report_id=report_id, user=current_user)
    report_service.delete_report(db, report=report)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{report_id}/export/pdf",
    responses={
        200: {"content": {"application/pdf": {}}, "description": "PDF file"},
        400: {"model": ErrorResponse, "description": "Report has empty content"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Report not found"},
        409: {"model": ErrorResponse, "description": "Report still generating"},
    },
    summary="Export an owned report to PDF",
)
def export_report_pdf(
    report_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    report = report_service.get_report_for_user(db, report_id=report_id, user=current_user)
    project_name, _, doc_names = report_service.resolve_report_relations(db, report)
    pdf_bytes = report_export.export_report_to_pdf(
        report,
        category_label=report_service.get_category_label(report.category),
        project_name=project_name,
        document_names=doc_names,
    )
    filename = report_export.build_safe_export_filename(report.title, "pdf")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/{report_id}/export/docx",
    responses={
        200: {
            "content": {
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document": {}
            },
            "description": "DOCX file",
        },
        400: {"model": ErrorResponse, "description": "Report has empty content"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Report not found"},
        409: {"model": ErrorResponse, "description": "Report still generating"},
    },
    summary="Export an owned report to DOCX",
)
def export_report_docx(
    report_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    report = report_service.get_report_for_user(db, report_id=report_id, user=current_user)
    project_name, _, doc_names = report_service.resolve_report_relations(db, report)
    docx_bytes = report_export.export_report_to_docx(
        report,
        category_label=report_service.get_category_label(report.category),
        project_name=project_name,
        document_names=doc_names,
    )
    filename = report_export.build_safe_export_filename(report.title, "docx")
    return Response(
        content=docx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )
