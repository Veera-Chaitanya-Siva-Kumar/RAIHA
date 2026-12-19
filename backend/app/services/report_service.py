from __future__ import annotations

import logging
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.ai.core.capabilities import TaskProfile
from app.ai.core.exceptions import AICoreError
from app.ai.core.runtime import AIRuntime
from app.ai.core.user_routing import resolve_effective_ai_routing
from app.ai.embeddings import (
    EmbeddingConfigurationError,
    EmbeddingDisabledError,
    EmbeddingProviderNotConfiguredError,
)
from app.ai.rag import (
    RAGAnswerRequest,
    RAGMalformedOutputError,
    RAGService,
    build_rag_service,
)
from app.ai.rag.reranker import BaselineReranker
from app.ai.rag.schemas import (
    ContextOrderingStrategy,
    RAGRetrievalConfig,
)
from app.ai.schemas.requests import AIGenerateRequest, AIMessage
from app.ai.search.schemas import SemanticSearchHit
from app.ai.vector_store import VectorStoreError
from app.models.document import Document
from app.models.ingestion import DocumentExtraction
from app.models.project import Project
from app.models.report import Report, ReportDocument
from app.models.user import User
from app.schemas.report import (
    ReportCategoryMetadata,
    ReportGenerateRequest,
    ReportResponse,
    ReportsDashboardCategoryCount,
    ReportsDashboardResponse,
    ReportUpdateRequest,
)
from app.services.agent_service import validate_provider_and_model
from app.services.document_service import get_document_for_user
from app.services.project_service import get_project_for_user

logger = logging.getLogger("raiha.services.reports")

_SECRET_PATTERN = re.compile(
    r"(AIza[0-9A-Za-z\-_]{16,}|sk-[0-9A-Za-z\-_]{16,}|ghp_[0-9A-Za-z]{16,}|Bearer\s+[0-9A-Za-z\-_.]{16,})"
)

REPORT_CATEGORIES: list[ReportCategoryMetadata] = [
    ReportCategoryMetadata(
        key="document_summary",
        label="Document Summary",
        description="Structured summary grounded in an uploaded document with source citations.",
    ),
    ReportCategoryMetadata(
        key="project_report",
        label="Project Report",
        description="Executive and operational report across a project and its indexed knowledge base.",
    ),
    ReportCategoryMetadata(
        key="research_report",
        label="Research Report",
        description="In-depth analytical synthesis with structured findings, tables, and references.",
    ),
    ReportCategoryMetadata(
        key="technical_report",
        label="Technical Report",
        description="Architecture, implementation, and engineering assessment with actionable recommendations.",
    ),
    ReportCategoryMetadata(
        key="general_ai",
        label="General AI Report",
        description="Flexible AI-generated enterprise briefing tailored to custom user instructions.",
    ),
]

CATEGORY_LABELS: dict[str, str] = {c.key: c.label for c in REPORT_CATEGORIES}


def get_category_label(category: str) -> str:
    return CATEGORY_LABELS.get(category, category.replace("_", " ").title())


def _sanitize_error_message(raw: str | None, fallback: str = "Report generation failed.") -> str:
    if not raw:
        return fallback
    cleaned = _SECRET_PATTERN.sub("[REDACTED]", raw).strip()
    if len(cleaned) > 400:
        cleaned = cleaned[:397] + "..."
    return cleaned or fallback


def get_report_for_user(db: Session, *, report_id: uuid.UUID, user: User) -> Report:
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Report not found.",
        )
    if report.owner_id != user.id and user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this report.",
        )
    return report


def resolve_report_relations(
    db: Session, report: Report
) -> tuple[str | None, list[uuid.UUID], list[str]]:
    project_name: str | None = None
    if report.project_id is not None:
        project_name = db.scalar(select(Project.name).where(Project.id == report.project_id))

    assoc_rows = db.scalars(
        select(ReportDocument)
        .where(ReportDocument.report_id == report.id)
        .order_by(ReportDocument.position.asc())
    ).all()

    doc_ids: list[uuid.UUID] = []
    doc_names: list[str] = []
    if assoc_rows:
        live_ids = [r.document_id for r in assoc_rows if r.document_id is not None]
        live_map: dict[uuid.UUID, str] = {}
        if live_ids:
            for did, dname in db.execute(
                select(Document.id, Document.original_filename).where(Document.id.in_(live_ids))
            ).all():
                live_map[did] = dname
        for r in assoc_rows:
            if r.document_id is not None:
                doc_ids.append(r.document_id)
                doc_names.append(live_map.get(r.document_id, r.document_name))
            else:
                doc_names.append(r.document_name)
    elif report.document_id is not None:
        legacy_name = db.scalar(
            select(Document.original_filename).where(Document.id == report.document_id)
        )
        doc_ids.append(report.document_id)
        if legacy_name:
            doc_names.append(legacy_name)

    return project_name, doc_ids, doc_names


def build_report_response(db: Session, report: Report) -> ReportResponse:
    project_name, doc_ids, doc_names = resolve_report_relations(db, report)
    resp = ReportResponse.model_validate(report)
    resp.project_name = project_name
    resp.document_ids = doc_ids
    resp.document_names = doc_names
    resp.document_name = doc_names[0] if doc_names else None
    return resp


def _hydrate_report_list(db: Session, rows: list[Report]) -> list[ReportResponse]:
    if not rows:
        return []
    report_ids = [r.id for r in rows]
    project_ids = {r.project_id for r in rows if r.project_id is not None}
    legacy_doc_ids = {r.document_id for r in rows if r.document_id is not None}

    assoc_rows = db.scalars(
        select(ReportDocument)
        .where(ReportDocument.report_id.in_(report_ids))
        .order_by(ReportDocument.position.asc())
    ).all()
    assoc_by_report: dict[uuid.UUID, list[ReportDocument]] = {}
    all_doc_ids = set(legacy_doc_ids)
    for ar in assoc_rows:
        assoc_by_report.setdefault(ar.report_id, []).append(ar)
        if ar.document_id is not None:
            all_doc_ids.add(ar.document_id)

    project_names: dict[uuid.UUID, str] = {}
    if project_ids:
        for pid, pname in db.execute(
            select(Project.id, Project.name).where(Project.id.in_(project_ids))
        ).all():
            project_names[pid] = pname

    doc_names_map: dict[uuid.UUID, str] = {}
    if all_doc_ids:
        for did, dname in db.execute(
            select(Document.id, Document.original_filename).where(Document.id.in_(all_doc_ids))
        ).all():
            doc_names_map[did] = dname

    items: list[ReportResponse] = []
    for row in rows:
        resp = ReportResponse.model_validate(row)
        resp.project_name = project_names.get(row.project_id) if row.project_id else None
        r_assocs = assoc_by_report.get(row.id)
        if r_assocs:
            r_doc_ids: list[uuid.UUID] = []
            r_doc_names: list[str] = []
            for ar in r_assocs:
                if ar.document_id is not None:
                    r_doc_ids.append(ar.document_id)
                    r_doc_names.append(doc_names_map.get(ar.document_id, ar.document_name))
                else:
                    r_doc_names.append(ar.document_name)
            resp.document_ids = r_doc_ids
            resp.document_names = r_doc_names
            resp.document_name = r_doc_names[0] if r_doc_names else None
        elif row.document_id is not None:
            resp.document_ids = [row.document_id]
            dname = doc_names_map.get(row.document_id)
            resp.document_names = [dname] if dname else []
            resp.document_name = dname
        items.append(resp)
    return items


def list_reports(
    db: Session,
    *,
    user: User,
    search: str | None = None,
    category: str | None = None,
    status_filter: str | None = None,
    project_id: uuid.UUID | None = None,
    sort_order: str = "desc",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[ReportResponse], int]:
    filters = []
    if user.role != "admin":
        filters.append(Report.owner_id == user.id)
    if category:
        filters.append(Report.category == category)
    if status_filter:
        filters.append(Report.status == status_filter)
    if project_id is not None:
        get_project_for_user(db, project_id=project_id, user=user)
        filters.append(Report.project_id == project_id)
    if search and search.strip():
        escaped = (
            search.strip()
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        filters.append(Report.title.ilike(f"%{escaped}%", escape="\\"))

    total = int(db.scalar(select(func.count(Report.id)).where(*filters)) or 0)
    order_col = (
        Report.created_at.asc() if sort_order == "asc" else Report.created_at.desc()
    )
    rows = db.scalars(
        select(Report)
        .where(*filters)
        .order_by(order_col, Report.updated_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    return _hydrate_report_list(db, list(rows)), total


def get_dashboard_summary(db: Session, *, user: User) -> ReportsDashboardResponse:
    base_filter = [] if user.role == "admin" else [Report.owner_id == user.id]

    counts = db.execute(
        select(
            func.count(Report.id),
            func.coalesce(func.sum(case((Report.status == "completed", 1), else_=0)), 0),
            func.coalesce(func.sum(case((Report.status == "failed", 1), else_=0)), 0),
            func.coalesce(func.sum(case((Report.status == "generating", 1), else_=0)), 0),
            func.max(Report.generated_at),
        ).where(*base_filter)
    ).one()

    cat_rows = db.execute(
        select(Report.category, func.count(Report.id))
        .where(*base_filter)
        .group_by(Report.category)
    ).all()
    cat_map = {str(cat): int(cnt) for cat, cnt in cat_rows}
    by_category = [
        ReportsDashboardCategoryCount(
            category=meta.key,
            label=meta.label,
            count=cat_map.get(meta.key, 0),
        )
        for meta in REPORT_CATEGORIES
    ]

    recent_rows = db.scalars(
        select(Report)
        .where(*base_filter)
        .order_by(Report.created_at.desc())
        .limit(6)
    ).all()

    return ReportsDashboardResponse(
        total_reports=int(counts[0] or 0),
        completed_reports=int(counts[1] or 0),
        failed_reports=int(counts[2] or 0),
        generating_reports=int(counts[3] or 0),
        last_generated_at=counts[4],
        by_category=by_category,
        categories=REPORT_CATEGORIES,
        recent_reports=_hydrate_report_list(db, list(recent_rows)),
    )


def update_report(
    db: Session,
    *,
    report: Report,
    payload: ReportUpdateRequest,
) -> ReportResponse:
    fields_set = payload.model_fields_set
    if "title" in fields_set and payload.title is not None:
        report.title = payload.title
    if "category" in fields_set and payload.category is not None:
        report.category = payload.category
    if "content_markdown" in fields_set and payload.content_markdown is not None:
        report.content_markdown = payload.content_markdown
        if report.status == "failed":
            report.status = "completed"
            report.error_code = None
            report.error_message = None

    db.commit()
    db.refresh(report)
    return build_report_response(db, report)


def delete_report(db: Session, *, report: Report) -> None:
    db.delete(report)
    db.commit()


def _build_project_inventory_block(
    db: Session, *, project: Project, user: User
) -> str:
    stmt = select(Document).where(Document.project_id == project.id)
    if user.role != "admin":
        stmt = stmt.where(Document.owner_id == user.id)
    docs = db.scalars(stmt.order_by(Document.updated_at.desc()).limit(25)).all()
    lines = [
        f"Project Title: {project.name}",
        f"Project Description: {project.description or 'None provided'}",
        f"Attached Documents ({len(docs)}):",
    ]
    if not docs:
        lines.append("- No documents attached to this project yet.")
    else:
        for d in docs:
            lines.append(
                f"- {d.original_filename} ({d.file_type.upper()}, "
                f"processing={d.processing_status}, embedding={d.embedding_status})"
            )
    return "\n".join(lines)


def _load_document_extraction_excerpt(
    db: Session, *, document: Document, max_chars: int = 12_000
) -> str | None:
    extraction = db.scalar(
        select(DocumentExtraction).where(DocumentExtraction.document_id == document.id)
    )
    if extraction is None or not (extraction.normalized_text or "").strip():
        return None
    text = extraction.normalized_text.strip()
    if len(text) > max_chars:
        text = text[:max_chars] + "\n...[truncated for context budget]"
    return text


def _dedupe_document_ids(payload: ReportGenerateRequest) -> list[uuid.UUID]:
    ordered: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    for raw_id in [payload.document_id, *(payload.document_ids or [])]:
        if raw_id is not None and raw_id not in seen:
            seen.add(raw_id)
            ordered.append(raw_id)
    return ordered


async def _run_multi_document_rag(
    db: Session,
    *,
    rag_service: RAGService,
    owner: User,
    question: str,
    selected_docs: list[Document],
    project: Project | None,
    provider: str | None,
    model: str | None,
    request_id: str,
):
    combined_hits: list[SemanticSearchHit] = []
    seen_chunks: set[uuid.UUID] = set()
    model_used = "gemini-embedding-001"
    dims_used = 1536
    per_doc_limit = max(3, min(8, 18 // max(1, len(selected_docs))))

    for doc in selected_docs:
        hits, model_used, dims_used = await rag_service.retriever.retrieve(
            db,
            user=owner,
            question=question,
            limit=per_doc_limit,
            document_id=doc.id,
            project_id=project.id if project else None,
            score_threshold=None,
            request_id=request_id,
        )
        for hit in hits:
            if hit.chunk_id not in seen_chunks:
                seen_chunks.add(hit.chunk_id)
                combined_hits.append(hit)

    if not combined_hits:
        return None

    combined_hits.sort(key=lambda h: h.score, reverse=True)
    max_total = min(20, max(6, len(combined_hits)))
    config = RAGRetrievalConfig(
        top_k=max_total,
        max_chunks_per_document=4,
        max_context_tokens=8000,
        ordering=ContextOrderingStrategy.DOCUMENT_GROUPED,
        reranking_enabled=False,
    )
    ranked_candidates, rerank_report = BaselineReranker().rerank(
        question=question,
        candidates=combined_hits,
        candidate_limit=len(combined_hits),
        final_limit=max_total,
    )
    context_package = rag_service.context_builder.build(
        question=question,
        candidates=combined_hits,
        config=config,
        model=model_used,
        dimensions=dims_used,
        ranked_candidates=ranked_candidates,
        reranking_report=rerank_report,
    )
    return await rag_service.answer_generator.generate(
        db,
        context_package=context_package,
        user_id=owner.id,
        provider=provider,
        model=model,
        temperature=0.2,
        max_output_tokens=3072,
        request_id=request_id,
    )


async def generate_report(
    db: Session,
    *,
    owner: User,
    payload: ReportGenerateRequest,
    runtime: AIRuntime,
    rag_service: RAGService | None = None,
) -> ReportResponse:
    project: Project | None = None
    selected_docs: list[Document] = []

    if payload.project_id is not None:
        project = get_project_for_user(db, project_id=payload.project_id, user=owner)

    for doc_id in _dedupe_document_ids(payload):
        doc = get_document_for_user(db, document_id=doc_id, user=owner)
        if project is not None and doc.project_id != project.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Selected document '{doc.original_filename}' does not belong to the selected project.",
            )
        selected_docs.append(doc)

    norm_provider, norm_model = resolve_effective_ai_routing(
        db,
        user=owner,
        runtime=runtime,
        explicit_provider=payload.provider,
        explicit_model=payload.model,
        validate_availability=False,
    )

    runtime.rate_limiter.check(str(owner.id))

    report = Report(
        owner_id=owner.id,
        project_id=project.id if project else None,
        document_id=selected_docs[0].id if selected_docs else None,
        title=payload.title,
        category=payload.category,
        status="generating",
        instructions=payload.instructions,
        provider=norm_provider,
        model=norm_model,
        logical_model=norm_model,
    )
    db.add(report)
    db.flush()
    for idx, doc in enumerate(selected_docs):
        db.add(
            ReportDocument(
                report_id=report.id,
                document_id=doc.id,
                document_name=doc.original_filename,
                position=idx,
            )
        )
    db.commit()
    db.refresh(report)
    report_id = report.id

    active_rag = rag_service or build_rag_service(runtime=runtime)
    category_label = get_category_label(payload.category)
    t0 = time.monotonic()

    content_markdown: str | None = None
    citations_payload: list[dict[str, Any]] = []
    used_rag = False
    grounding_status: str | None = None
    used_provider = norm_provider
    used_model = norm_model
    used_logical_model = norm_model
    token_usage: dict[str, Any] = {}
    failure_code: str | None = None
    failure_message: str | None = None
    final_status = "completed"

    try:
        # 1. Try grounded RAG whenever selected document(s) or project are provided
        rag_succeeded = False
        if selected_docs or project is not None:
            rag_query = (
                f"Generate a thorough, well-structured {category_label} titled '{payload.title}'. "
                f"{payload.instructions or 'Synthesize key findings, architecture, metrics, and recommendations from the authorized sources.'}"
            )[:4000]
            try:
                rag_resp = None
                if len(selected_docs) <= 1:
                    rag_resp = await active_rag.answer_question(
                        db,
                        request=RAGAnswerRequest(
                            question=rag_query,
                            project_id=project.id if project else None,
                            document_id=selected_docs[0].id if selected_docs else None,
                            retrieval_limit=10,
                            max_context_tokens=8000,
                            provider=norm_provider,
                            model=norm_model,
                            temperature=0.2,
                            max_output_tokens=3072,
                        ),
                        user=owner,
                        request_id=report_id.hex,
                    )
                elif (
                    hasattr(active_rag, "retriever")
                    and hasattr(active_rag, "context_builder")
                    and hasattr(active_rag, "answer_generator")
                ):
                    rag_resp = await _run_multi_document_rag(
                        db,
                        rag_service=active_rag,
                        owner=owner,
                        question=rag_query,
                        selected_docs=selected_docs,
                        project=project,
                        provider=norm_provider,
                        model=norm_model,
                        request_id=report_id.hex,
                    )

                if (
                    rag_resp is not None
                    and not rag_resp.insufficient_evidence
                    and rag_resp.answer.strip()
                ):
                    content_markdown = rag_resp.answer.strip()
                    citations_payload = [
                        c.model_dump(mode="json") for c in rag_resp.verified_citations
                    ]
                    used_rag = True
                    grounding_status = rag_resp.grounding_status.value
                    if rag_resp.generation:
                        used_provider = rag_resp.generation.provider or used_provider
                        used_model = rag_resp.generation.model or used_model
                        used_logical_model = (
                            rag_resp.generation.logical_model or used_logical_model
                        )
                        if rag_resp.generation.usage:
                            token_usage = rag_resp.generation.usage.model_dump(mode="json")
                    rag_succeeded = True
            except (
                EmbeddingDisabledError,
                EmbeddingProviderNotConfiguredError,
                EmbeddingConfigurationError,
                VectorStoreError,
                RAGMalformedOutputError,
            ) as exc:
                logger.info(
                    "RAG grounding skipped/unavailable for report %s: %s",
                    report_id,
                    getattr(exc, "error_code", type(exc).__name__),
                )

        # 2. Fallback to authorized extracted text across all selected documents + project metadata
        if not rag_succeeded:
            system_parts = [
                "You are RAIHA Enterprise Report Generator.",
                f"Produce a well-structured {category_label} in clean Markdown using clear headings (##, ###), bullet/numbered lists, and Markdown tables where useful.",
                "CRITICAL INTEGRITY RULE: Never invent or fabricate source citations ([C1], etc.), URLs, document quotes, or unverified metrics. Only state facts directly supported by the provided authorized workspace context or clearly frame analysis/recommendations as general guidance when no document text is supplied.",
            ]
            context_blocks: list[str] = []

            if project is not None:
                context_blocks.append(
                    f"[AUTHORIZED PROJECT INVENTORY]\n{_build_project_inventory_block(db, project=project, user=owner)}"
                )

            if selected_docs:
                per_doc_chars = max(1500, 14_000 // len(selected_docs))
                pending_notes: list[str] = []
                cit_idx = 1
                for doc in selected_docs:
                    extracted_text = _load_document_extraction_excerpt(
                        db, document=doc, max_chars=per_doc_chars
                    )
                    if extracted_text:
                        cid = f"D{cit_idx}"
                        cit_idx += 1
                        context_blocks.append(
                            f"[{cid}: EXTRACTED DOCUMENT CONTENT — {doc.original_filename} ({doc.file_type.upper()})]\n{extracted_text}"
                        )
                        citations_payload.append(
                            {
                                "citation_id": cid,
                                "document_id": str(doc.id),
                                "document_name": doc.original_filename,
                                "file_type": doc.file_type,
                                "project_id": str(doc.project_id)
                                if doc.project_id
                                else None,
                                "chunk_id": str(doc.id),
                                "chunk_index": 0,
                                "page_numbers": [],
                                "start_char": 0,
                                "end_char": len(extracted_text),
                                "similarity_score": 1.0,
                            }
                        )
                    else:
                        pending_notes.append(
                            f"- {doc.original_filename} (processing={doc.processing_status}, embedding={doc.embedding_status})"
                        )

                if citations_payload:
                    grounding_status = "extraction_grounded"
                    system_parts.append(
                        "When referencing facts from the extracted sources above, cite their bracketed IDs such as [D1] or [D2] faithfully."
                    )
                if pending_notes:
                    context_blocks.append(
                        "[SELECTED DOCUMENTS WITHOUT EXTRACTED TEXT YET]\n"
                        + "\n".join(pending_notes)
                        + "\nNote: Do not fabricate content for documents whose extraction has not completed."
                    )

            if context_blocks:
                system_parts.append("\n\n".join(context_blocks))

            user_prompt_lines = [
                f"Report Title: {payload.title}",
                f"Report Type: {category_label}",
            ]
            if payload.instructions:
                user_prompt_lines.append(f"User Instructions:\n{payload.instructions}")
            else:
                user_prompt_lines.append(
                    "Provide a thorough, executive-ready Markdown report covering Overview, Key Findings, Analysis Table or Breakdown, and Next Steps."
                )

            ai_req = AIGenerateRequest(
                messages=[AIMessage(role="user", content="\n\n".join(user_prompt_lines))],
                system_instruction="\n\n".join(system_parts)[:19_500],
                provider=norm_provider,
                model=norm_model,
                task_type=TaskProfile.SUMMARIZATION
                if payload.category == "document_summary"
                else TaskProfile.DEFAULT_CHAT,
                temperature=0.25,
                max_output_tokens=3072,
            )
            ai_res = await runtime.router.generate(
                ai_req,
                user_id=owner.id,
                db=db,
                request_id=report_id.hex,
            )
            content_markdown = ai_res.content.strip()
            used_provider = ai_res.provider
            used_model = ai_res.model
            used_logical_model = ai_res.logical_model
            token_usage = ai_res.usage.model_dump(mode="json")

    except AICoreError as exc:
        final_status = "failed"
        failure_code = exc.error_code
        failure_message = _sanitize_error_message(exc.message, "AI provider error.")
    except HTTPException as exc:
        final_status = "failed"
        failure_code = f"HTTP_{exc.status_code}"
        failure_message = _sanitize_error_message(
            str(exc.detail) if exc.detail else None
        )
    except Exception:
        logger.exception("Unexpected error generating report %s", report_id)
        final_status = "failed"
        failure_code = "REPORT_GENERATION_FAILED"
        failure_message = "An unexpected error occurred while generating the report."

    latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
    finished_at = datetime.now(timezone.utc)

    try:
        db.rollback()
    except Exception:
        pass

    persisted = db.get(Report, report_id)
    if persisted is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Generated report record could not be loaded.",
        )

    persisted.status = final_status
    persisted.latency_ms = latency_ms
    if final_status == "completed":
        persisted.content_markdown = content_markdown
        persisted.citations = citations_payload
        persisted.used_rag = used_rag
        persisted.grounding_status = grounding_status
        persisted.provider = used_provider
        persisted.model = used_model
        persisted.logical_model = used_logical_model
        persisted.token_usage = token_usage
        persisted.generated_at = finished_at
        persisted.error_code = None
        persisted.error_message = None
    else:
        persisted.error_code = failure_code
        persisted.error_message = failure_message

    db.commit()
    db.refresh(persisted)
    return build_report_response(db, persisted)
