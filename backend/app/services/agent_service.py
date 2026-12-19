from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from datetime import datetime, timezone
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import HTTPException, Request, status
from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.core.capabilities import TaskProfile
from app.ai.core.exceptions import (
    AICoreError,
    InvalidAIRequestError,
    UnsupportedCapabilityError,
)
from app.ai.core.runtime import AIRuntime
from app.ai.core.user_routing import (
    resolve_effective_ai_routing,
    validate_provider_model_pair,
)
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
from app.ai.schemas.requests import AIGenerateRequest, AIMessage
from app.ai.search import SemanticSearchRequest, SemanticSearchService
from app.ai.vector_store import VectorStoreError
from app.core.config import get_settings
from app.models.agent import Agent, AgentConversation, AgentExecution, AgentMessage
from app.models.document import Document
from app.models.project import Project
from app.models.user import User
from app.schemas.agent import (
    AgentConversationCreate,
    AgentConversationDetailResponse,
    AgentConversationListResponse,
    AgentConversationMessageRequest,
    AgentConversationResponse,
    AgentConversationTurnResponse,
    AgentCreate,
    AgentExecuteRequest,
    AgentExecutionResponse,
    AgentMessageResponse,
    AgentResponse,
    AgentsDashboardResponse,
    AgentTemplateListResponse,
    AgentTemplateResponse,
    AgentToolDefinition,
    AgentUpdate,
)
from app.services.agent_tools import (
    REGISTERED_AGENT_TOOLS,
    ToolExecutionBundle,
    _DATETIME_INTENT_RE,
    _WEB_SEARCH_INTENT_RE,
    build_ai_tool_definitions,
    build_conversational_system_prompt,
    detect_fallback_tools_needed,
    execute_current_datetime_tool,
    execute_web_search_tool,
    load_bounded_history_messages,
    run_allow_listed_tool,
    should_skip_tool_planning,
    validate_timezone_name,
)
from app.services.document_service import get_document_for_user
from app.services.project_service import get_project_for_user

logger = logging.getLogger("raiha.services.agents")

_SECRET_PATTERN = re.compile(
    r"(AIza[0-9A-Za-z\-_]{16,}|sk-[0-9A-Za-z\-_]{16,}|ghp_[0-9A-Za-z]{16,}|Bearer\s+[0-9A-Za-z\-_.]{16,})"
)

ALLOWED_TOOL_DEFINITIONS: list[AgentToolDefinition] = [
    AgentToolDefinition(
        key="current_datetime",
        name="Current Date & Time",
        description="Provides verified current date, local time, timezone, and UTC offset (defaults to Asia/Kolkata).",
        requires_project_or_docs=False,
    ),
    AgentToolDefinition(
        key="web_search",
        name="Live Web Search",
        description="Searches public internet sources for current information and returns titled, dated URL citations.",
        requires_project_or_docs=False,
    ),
    AgentToolDefinition(
        key="document_rag",
        name="Grounded Document RAG",
        description="Retrieves authorized document chunks via Qdrant and generates citation-verified answers.",
        requires_project_or_docs=False,
    ),
    AgentToolDefinition(
        key="semantic_search",
        name="Semantic Vector Search",
        description="Searches indexed document embeddings to inject relevant excerpts into agent context.",
        requires_project_or_docs=False,
    ),
    AgentToolDefinition(
        key="project_context",
        name="Project Workspace Context",
        description="Includes metadata and document inventory from the agent's associated project.",
        requires_project_or_docs=True,
    ),
]

BUILTIN_TEMPLATES: list[AgentTemplateResponse] = [
    AgentTemplateResponse(
        template_key="general-assistant",
        name="General Assistant",
        agent_type="general",
        description="Conversational enterprise assistant for multi-turn Q&A, live time/web lookup, drafting, and analysis.",
        system_prompt=(
            "You are RAIHA General Assistant, a helpful, accurate enterprise AI conversational assistant. "
            "Maintain context across turns, ask brief clarifying questions if ambiguous, use enabled tools "
            "for live date/time or web facts, and format answers cleanly in Markdown."
        ),
        enabled_tools=["current_datetime", "web_search"],
        temperature=0.3,
        max_output_tokens=2048,
    ),
    AgentTemplateResponse(
        template_key="document-researcher",
        name="Document Researcher",
        agent_type="researcher",
        description="Combines authorized enterprise documents with live web & date context to deliver cited answers.",
        system_prompt=(
            "You are RAIHA Document Researcher. Ground claims in retrieved enterprise documents [C1]/[S1] "
            "and verified web sources [W1], clearly distinguish internal documents from external links, and "
            "state explicitly when evidence is unavailable."
        ),
        enabled_tools=["document_rag", "semantic_search", "project_context", "current_datetime", "web_search"],
        temperature=0.2,
        max_output_tokens=2048,
    ),
    AgentTemplateResponse(
        template_key="code-assistant",
        name="Code Assistant",
        agent_type="coder",
        description="Assists with software architecture, code review, debugging, refactoring, and up-to-date docs.",
        system_prompt=(
            "You are RAIHA Code Assistant, a principal software engineer. Provide secure, idiomatic, "
            "production-grade technical guidance, concise fenced code blocks, and clear tradeoff analysis."
        ),
        enabled_tools=["project_context", "current_datetime", "web_search"],
        temperature=0.2,
        max_output_tokens=3072,
    ),
    AgentTemplateResponse(
        template_key="summarizer",
        name="Summarizer",
        agent_type="summarizer",
        description="Distills documents, specifications, and project materials into concise executive summaries.",
        system_prompt=(
            "You are RAIHA Summarizer. Distill provided material or retrieved document context into a "
            "crisp executive overview, bulleted key findings, risks, and actionable next steps."
        ),
        enabled_tools=["semantic_search", "project_context", "current_datetime"],
        temperature=0.2,
        max_output_tokens=2048,
    ),
]

_ACTIVE_CANCELLATIONS: dict[uuid.UUID, asyncio.Event] = {}


def _sanitize_error_message(raw: str | None, fallback: str = "Agent execution failed.") -> str:
    if not raw:
        return fallback
    cleaned = _SECRET_PATTERN.sub("[REDACTED]", raw).strip()
    if len(cleaned) > 400:
        cleaned = cleaned[:397] + "..."
    return cleaned or fallback


def _task_profile_for_agent(agent_type: str) -> TaskProfile:
    if agent_type == "coder":
        return TaskProfile.CODING
    if agent_type == "summarizer":
        return TaskProfile.SUMMARIZATION
    return TaskProfile.DEFAULT_CHAT


def list_templates_and_tools() -> AgentTemplateListResponse:
    return AgentTemplateListResponse(
        items=BUILTIN_TEMPLATES,
        tools=ALLOWED_TOOL_DEFINITIONS,
        total=len(BUILTIN_TEMPLATES),
    )


def validate_provider_and_model(
    runtime: AIRuntime,
    *,
    provider: str | None,
    model: str | None,
) -> tuple[str | None, str | None]:
    return validate_provider_model_pair(
        runtime, provider=provider, model=model, require_configured=False
    )


def build_agent_response(db: Session, agent: Agent) -> AgentResponse:
    project_name: str | None = None
    if agent.project_id is not None:
        project_name = db.scalar(select(Project.name).where(Project.id == agent.project_id))
    resp = AgentResponse.model_validate(agent)
    resp.project_name = project_name
    return resp


def get_agent_for_user(db: Session, *, agent_id: uuid.UUID, user: User) -> Agent:
    agent = db.get(Agent, agent_id)
    if agent is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent not found.",
        )
    if agent.owner_id != user.id and user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this agent.",
        )
    return agent


def get_execution_for_user(
    db: Session, *, execution_id: uuid.UUID, user: User
) -> AgentExecution:
    execution = db.get(AgentExecution, execution_id)
    if execution is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent execution not found.",
        )
    if execution.owner_id != user.id and user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this agent execution.",
        )
    return execution


def create_agent(
    db: Session,
    *,
    owner: User,
    payload: AgentCreate,
    runtime: AIRuntime,
) -> AgentResponse:
    if payload.project_id is not None:
        get_project_for_user(db, project_id=payload.project_id, user=owner)

    provider, model = validate_provider_and_model(
        runtime, provider=payload.provider, model=payload.model
    )

    agent = Agent(
        owner_id=owner.id,
        project_id=payload.project_id,
        name=payload.name,
        description=payload.description,
        agent_type=payload.agent_type,
        system_prompt=payload.system_prompt,
        provider=provider,
        model=model,
        temperature=payload.temperature,
        max_output_tokens=payload.max_output_tokens,
        enabled_tools=list(payload.enabled_tools),
        is_enabled=payload.is_enabled,
        template_key=payload.template_key,
    )
    db.add(agent)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An agent with this name already exists.",
        ) from exc
    db.refresh(agent)
    return build_agent_response(db, agent)


def list_agents(
    db: Session,
    *,
    user: User,
    search: str | None = None,
    agent_type: str | None = None,
    is_enabled: bool | None = None,
    project_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[AgentResponse], int]:
    filters = []
    if user.role != "admin":
        filters.append(Agent.owner_id == user.id)
    if agent_type:
        filters.append(Agent.agent_type == agent_type)
    if is_enabled is not None:
        filters.append(Agent.is_enabled.is_(is_enabled))
    if project_id is not None:
        get_project_for_user(db, project_id=project_id, user=user)
        filters.append(Agent.project_id == project_id)
    if search and search.strip():
        escaped = (
            search.strip()
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        pattern = f"%{escaped}%"
        filters.append(Agent.name.ilike(pattern, escape="\\"))

    total = int(
        db.scalar(select(func.count(Agent.id)).where(*filters)) or 0
    )
    rows = db.scalars(
        select(Agent)
        .where(*filters)
        .order_by(Agent.updated_at.desc(), Agent.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    project_ids = {row.project_id for row in rows if row.project_id is not None}
    project_names: dict[uuid.UUID, str] = {}
    if project_ids:
        for pid, pname in db.execute(
            select(Project.id, Project.name).where(Project.id.in_(project_ids))
        ).all():
            project_names[pid] = pname

    items: list[AgentResponse] = []
    for row in rows:
        resp = AgentResponse.model_validate(row)
        resp.project_name = project_names.get(row.project_id) if row.project_id else None
        items.append(resp)

    return items, total


def update_agent(
    db: Session,
    *,
    agent: Agent,
    user: User,
    payload: AgentUpdate,
    runtime: AIRuntime,
) -> AgentResponse:
    fields_set = payload.model_fields_set

    if "project_id" in fields_set:
        if payload.project_id is not None:
            get_project_for_user(db, project_id=payload.project_id, user=user)
        agent.project_id = payload.project_id

    candidate_provider = payload.provider if "provider" in fields_set else agent.provider
    candidate_model = payload.model if "model" in fields_set else agent.model
    if "provider" in fields_set and "model" not in fields_set and candidate_provider is None:
        # Provider cleared without explicitly changing model; retain model only if valid
        pass
    if "provider" in fields_set or "model" in fields_set:
        norm_provider, norm_model = validate_provider_and_model(
            runtime,
            provider=candidate_provider,
            model=candidate_model,
        )
        agent.provider = norm_provider
        agent.model = norm_model

    if "name" in fields_set and payload.name is not None:
        agent.name = payload.name
    if "description" in fields_set:
        agent.description = payload.description
    if "agent_type" in fields_set and payload.agent_type is not None:
        agent.agent_type = payload.agent_type
    if "system_prompt" in fields_set and payload.system_prompt is not None:
        agent.system_prompt = payload.system_prompt
    if "temperature" in fields_set and payload.temperature is not None:
        agent.temperature = payload.temperature
    if "max_output_tokens" in fields_set and payload.max_output_tokens is not None:
        agent.max_output_tokens = payload.max_output_tokens
    if "enabled_tools" in fields_set and payload.enabled_tools is not None:
        agent.enabled_tools = list(payload.enabled_tools)
    if "is_enabled" in fields_set and payload.is_enabled is not None:
        agent.is_enabled = payload.is_enabled

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An agent with this name already exists.",
        ) from exc
    db.refresh(agent)
    return build_agent_response(db, agent)


def delete_agent(db: Session, *, agent: Agent) -> None:
    db.delete(agent)
    db.commit()


def list_executions(
    db: Session,
    *,
    user: User,
    agent_id: uuid.UUID | None = None,
    status_filter: str | None = None,
    limit: int = 30,
    offset: int = 0,
) -> tuple[list[AgentExecutionResponse], int]:
    filters = []
    if user.role != "admin":
        filters.append(AgentExecution.owner_id == user.id)
    if agent_id is not None:
        get_agent_for_user(db, agent_id=agent_id, user=user)
        filters.append(AgentExecution.agent_id == agent_id)
    if status_filter:
        filters.append(AgentExecution.status == status_filter)

    total = int(
        db.scalar(select(func.count(AgentExecution.id)).where(*filters)) or 0
    )
    rows = db.scalars(
        select(AgentExecution)
        .where(*filters)
        .order_by(AgentExecution.started_at.desc(), AgentExecution.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return [AgentExecutionResponse.model_validate(row) for row in rows], total


def get_dashboard_summary(
    db: Session,
    *,
    user: User,
    runtime: AIRuntime,
) -> AgentsDashboardResponse:
    agent_filter = [] if user.role == "admin" else [Agent.owner_id == user.id]
    exec_filter = [] if user.role == "admin" else [AgentExecution.owner_id == user.id]

    agent_counts = db.execute(
        select(
            func.count(Agent.id),
            func.coalesce(
                func.sum(case((Agent.is_enabled.is_(True), 1), else_=0)), 0
            ),
        ).where(*agent_filter)
    ).one()
    total_agents = int(agent_counts[0] or 0)
    active_agents = int(agent_counts[1] or 0)

    exec_counts = db.execute(
        select(
            func.count(AgentExecution.id),
            func.coalesce(
                func.sum(case((AgentExecution.status == "completed", 1), else_=0)), 0
            ),
            func.coalesce(
                func.sum(case((AgentExecution.status == "failed", 1), else_=0)), 0
            ),
            func.coalesce(
                func.sum(case((AgentExecution.status == "cancelled", 1), else_=0)), 0
            ),
            func.coalesce(
                func.sum(case((AgentExecution.status == "running", 1), else_=0)), 0
            ),
        ).where(*exec_filter)
    ).one()

    provider_summaries = runtime.provider_registry.list_summaries()
    configured_providers = sum(1 for item in provider_summaries if item.configured)

    recent_rows = db.scalars(
        select(AgentExecution)
        .where(*exec_filter)
        .order_by(AgentExecution.started_at.desc(), AgentExecution.created_at.desc())
        .limit(10)
    ).all()

    return AgentsDashboardResponse(
        total_agents=total_agents,
        active_agents=active_agents,
        disabled_agents=max(0, total_agents - active_agents),
        total_executions=int(exec_counts[0] or 0),
        successful_executions=int(exec_counts[1] or 0),
        failed_executions=int(exec_counts[2] or 0),
        cancelled_executions=int(exec_counts[3] or 0),
        running_executions=int(exec_counts[4] or 0),
        available_providers=len(provider_summaries),
        configured_providers=configured_providers,
        recent_executions=[
            AgentExecutionResponse.model_validate(row) for row in recent_rows
        ],
    )


def _load_project_context(
    db: Session,
    *,
    project: Project,
    user: User,
) -> tuple[str, dict[str, Any]]:
    doc_stmt = select(Document).where(Document.project_id == project.id)
    if user.role != "admin":
        doc_stmt = doc_stmt.where(Document.owner_id == user.id)
    docs = db.scalars(
        doc_stmt.order_by(Document.updated_at.desc()).limit(15)
    ).all()

    lines = [
        f"Project Name: {project.name}",
        f"Project Description: {project.description or 'None provided'}",
        f"Documents in Scope ({len(docs)} shown):",
    ]
    for doc in docs:
        lines.append(
            f"- {doc.original_filename} ({doc.file_type}, processing={doc.processing_status}, embedding={doc.embedding_status})"
        )
    trace = {
        "tool": "project_context",
        "status": "completed",
        "detail": f"Loaded project '{project.name}' with {len(docs)} document(s).",
    }
    return "\n".join(lines), trace


async def _run_agent_pipeline(
    db: Session,
    *,
    agent: Agent,
    user: User,
    task_input: str,
    effective_project: Project | None,
    effective_document_id: uuid.UUID | None,
    execution_id: uuid.UUID,
    runtime: AIRuntime,
    rag_service: RAGService,
    resolved_provider: str | None = None,
    resolved_model: str | None = None,
) -> dict[str, Any]:
    effective_provider = resolved_provider if resolved_provider is not None else agent.provider
    effective_model = resolved_model if resolved_model is not None else agent.model
    enabled_tools = list(agent.enabled_tools or [])
    tools_used: list[str] = []
    tool_trace: list[dict[str, Any]] = []
    project_context_block: str | None = None

    if "project_context" in enabled_tools:
        if effective_project is not None:
            project_context_block, trace = _load_project_context(
                db, project=effective_project, user=user
            )
            tools_used.append("project_context")
            tool_trace.append(trace)
        else:
            tool_trace.append(
                {
                    "tool": "project_context",
                    "status": "skipped",
                    "detail": "No project associated with this agent or execution.",
                }
            )

    if "document_rag" in enabled_tools:
        rag_question = task_input[:4000]
        rag_resp = await rag_service.answer_question(
            db,
            request=RAGAnswerRequest(
                question=rag_question,
                project_id=effective_project.id if effective_project else None,
                document_id=effective_document_id,
                provider=effective_provider,
                model=effective_model,
                temperature=agent.temperature,
                max_output_tokens=agent.max_output_tokens,
            ),
            user=user,
            request_id=execution_id.hex,
        )
        tools_used.append("document_rag")
        citations_payload = [
            c.model_dump(mode="json") for c in rag_resp.verified_citations
        ]
        tool_trace.append(
            {
                "tool": "document_rag",
                "status": "completed",
                "detail": (
                    f"Grounding={rag_resp.grounding_status.value}; "
                    f"verified_citations={len(citations_payload)}"
                ),
            }
        )
        gen = rag_resp.generation
        usage_dict = (
            gen.usage.model_dump(mode="json") if gen and gen.usage else {}
        )
        return {
            "provider": gen.provider if gen else agent.provider,
            "model": gen.model if gen else agent.model,
            "logical_model": gen.logical_model if gen else agent.model,
            "used_rag": True,
            "grounding_status": rag_resp.grounding_status.value,
            "tools_used": tools_used,
            "tool_trace": tool_trace,
            "output_text": rag_resp.answer,
            "citations": citations_payload,
            "token_usage": usage_dict,
        }

    search_context_block: str | None = None
    search_citations: list[dict[str, Any]] = []
    if "semantic_search" in enabled_tools:
        try:
            search_service = SemanticSearchService(settings=get_settings())
            search_resp = await search_service.search(
                db,
                request=SemanticSearchRequest(
                    query=task_input[:500],
                    project_id=effective_project.id if effective_project else None,
                    document_id=effective_document_id,
                    limit=5,
                ),
                user=user,
            )
            tools_used.append("semantic_search")
            tool_trace.append(
                {
                    "tool": "semantic_search",
                    "status": "completed",
                    "detail": f"Retrieved {len(search_resp.hits)} relevant chunk(s).",
                }
            )
            if search_resp.hits:
                excerpt_lines = []
                for idx, hit in enumerate(search_resp.hits, start=1):
                    excerpt_lines.append(
                        f"[S{idx}] {hit.document_name} (chunk {hit.chunk_index}, score {hit.score:.2f}):\n{hit.content[:900]}"
                    )
                    search_citations.append(
                        {
                            "citation_id": f"S{idx}",
                            "document_id": str(hit.document_id),
                            "document_name": hit.document_name,
                            "file_type": hit.file_type,
                            "project_id": str(hit.project_id) if hit.project_id else None,
                            "chunk_id": str(hit.chunk_id),
                            "chunk_index": hit.chunk_index,
                            "page_numbers": hit.page_numbers,
                            "start_char": hit.start_char,
                            "end_char": hit.end_char,
                            "similarity_score": hit.score,
                        }
                    )
                search_context_block = "\n\n".join(excerpt_lines)
        except (
            EmbeddingDisabledError,
            EmbeddingProviderNotConfiguredError,
            EmbeddingConfigurationError,
            VectorStoreError,
        ) as exc:
            tool_trace.append(
                {
                    "tool": "semantic_search",
                    "status": "unavailable",
                    "detail": _sanitize_error_message(exc.message, "Semantic search unavailable."),
                }
            )

    system_parts = [agent.system_prompt]
    if "current_datetime" in enabled_tools and _DATETIME_INTENT_RE.search(task_input):
        dt_payload, dt_trace = execute_current_datetime_tool(
            {}, default_timezone=get_settings().agent_default_timezone
        )
        tools_used.append("current_datetime")
        tool_trace.append(dt_trace)
        if dt_payload.get("status") == "completed":
            system_parts.append(
                f"[VERIFIED CURRENT DATE & TIME]\n{dt_payload['human_date']} "
                f"{dt_payload['time']} ({dt_payload['timezone']}, UTC{dt_payload['utc_offset']})"
            )
    if "web_search" in enabled_tools and _WEB_SEARCH_INTENT_RE.search(task_input):
        w_payload, w_trace, w_hits = await execute_web_search_tool(
            {"query": task_input[:300]}, settings=get_settings()
        )
        tools_used.append("web_search")
        tool_trace.append(w_trace)
        if w_hits:
            w_lines = [f"[{h['citation_id']}] {h['title']}\nURL: {h['url']}\n{h['snippet']}" for h in w_hits]
            system_parts.append("[EXTERNAL WEB SEARCH RESULTS]\n" + "\n\n".join(w_lines))
    if project_context_block:
        system_parts.append(f"[AUTHORIZED PROJECT CONTEXT]\n{project_context_block}")
    if search_context_block:
        system_parts.append(
            "[RETRIEVED DOCUMENT EXCERPTS]\n"
            f"{search_context_block}\n"
            "When citing these excerpts, reference their bracketed ID such as [S1]."
        )
    combined_system = "\n\n".join(system_parts)[:19_500]

    ai_req = AIGenerateRequest(
        messages=[AIMessage(role="user", content=task_input)],
        system_instruction=combined_system,
        provider=effective_provider,
        model=effective_model,
        task_type=_task_profile_for_agent(agent.agent_type),
        temperature=agent.temperature,
        max_output_tokens=agent.max_output_tokens,
    )
    ai_res = await runtime.router.generate(
        ai_req,
        user_id=user.id,
        db=db,
        request_id=execution_id.hex,
    )
    return {
        "provider": ai_res.provider,
        "model": ai_res.model,
        "logical_model": ai_res.logical_model,
        "used_rag": bool(search_citations),
        "grounding_status": None,
        "tools_used": tools_used,
        "tool_trace": tool_trace,
        "output_text": ai_res.content,
        "citations": search_citations,
        "token_usage": ai_res.usage.model_dump(mode="json"),
    }


async def execute_agent(
    db: Session,
    *,
    agent: Agent,
    user: User,
    payload: AgentExecuteRequest,
    runtime: AIRuntime,
    rag_service: RAGService | None = None,
    http_request: Request | None = None,
) -> AgentExecutionResponse:
    if not agent.is_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This agent is disabled. Enable the agent before running tasks.",
        )

    effective_project: Project | None = None
    effective_project_id = (
        payload.project_id if payload.project_id is not None else agent.project_id
    )
    if effective_project_id is not None:
        effective_project = get_project_for_user(
            db, project_id=effective_project_id, user=user
        )

    if payload.document_id is not None:
        document = get_document_for_user(db, document_id=payload.document_id, user=user)
        if (
            payload.project_id is not None
            and document.project_id != payload.project_id
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Specified document does not belong to the specified project.",
            )

    runtime.rate_limiter.check(str(user.id))

    resolved_provider, resolved_model = resolve_effective_ai_routing(
        db,
        user=user,
        runtime=runtime,
        explicit_provider=agent.provider,
        explicit_model=agent.model,
        validate_availability=False,
    )

    execution_id = payload.execution_id or uuid.uuid4()
    if payload.execution_id is not None and db.get(AgentExecution, execution_id) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An execution with this ID already exists.",
        )

    started_at = datetime.now(timezone.utc)
    execution = AgentExecution(
        id=execution_id,
        agent_id=agent.id,
        owner_id=user.id,
        project_id=effective_project_id,
        document_id=payload.document_id,
        agent_name=agent.name,
        agent_type=agent.agent_type,
        task_input=payload.task_input,
        status="running",
        provider=resolved_provider,
        model=resolved_model,
        logical_model=resolved_model,
        used_rag="document_rag" in (agent.enabled_tools or []),
        started_at=started_at,
    )
    db.add(execution)
    db.commit()
    db.refresh(execution)

    active_rag_service = rag_service or build_rag_service(runtime=runtime)
    cancel_event = asyncio.Event()
    _ACTIVE_CANCELLATIONS[execution_id] = cancel_event
    t0 = time.monotonic()

    result_data: dict[str, Any] | None = None
    failure_code: str | None = None
    failure_message: str | None = None
    final_status = "completed"

    run_task = asyncio.create_task(
        _run_agent_pipeline(
            db,
            agent=agent,
            user=user,
            task_input=payload.task_input,
            effective_project=effective_project,
            effective_document_id=payload.document_id,
            execution_id=execution_id,
            runtime=runtime,
            rag_service=active_rag_service,
            resolved_provider=resolved_provider,
            resolved_model=resolved_model,
        )
    )

    try:
        while not run_task.done():
            if cancel_event.is_set() or (
                http_request is not None and await http_request.is_disconnected()
            ):
                run_task.cancel()
                break
            done, _ = await asyncio.wait({run_task}, timeout=0.25)
            if run_task in done:
                break

        result_data = await run_task
    except asyncio.CancelledError:
        final_status = "cancelled"
        failure_code = "EXECUTION_CANCELLED"
        failure_message = "Execution was cancelled by user."
    except (
        AICoreError,
        RAGMalformedOutputError,
        EmbeddingDisabledError,
        EmbeddingProviderNotConfiguredError,
        EmbeddingConfigurationError,
        VectorStoreError,
    ) as exc:
        final_status = "failed"
        failure_code = getattr(exc, "error_code", "AI_EXECUTION_ERROR")
        failure_message = _sanitize_error_message(
            getattr(exc, "message", str(exc)),
            "AI execution failed.",
        )
    except HTTPException as exc:
        final_status = "failed"
        failure_code = f"HTTP_{exc.status_code}"
        failure_message = _sanitize_error_message(
            str(exc.detail) if exc.detail else None,
            "Agent execution failed.",
        )
    except Exception:
        logger.exception(
            "Unexpected error during agent execution (execution_id=%s, agent_id=%s)",
            execution_id,
            agent.id,
        )
        final_status = "failed"
        failure_code = "INTERNAL_EXECUTION_ERROR"
        failure_message = "An unexpected error occurred during agent execution."
    finally:
        _ACTIVE_CANCELLATIONS.pop(execution_id, None)

    latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
    completed_at = datetime.now(timezone.utc)

    # Clear any aborted session state caused by upstream error handling before persisting result.
    try:
        db.rollback()
    except Exception:
        pass

    persisted = db.get(AgentExecution, execution_id)
    if persisted is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Execution record could not be loaded.",
        )

    persisted.status = final_status
    persisted.latency_ms = latency_ms
    persisted.completed_at = completed_at

    if final_status == "completed" and result_data is not None:
        persisted.provider = result_data.get("provider")
        persisted.model = result_data.get("model")
        persisted.logical_model = result_data.get("logical_model")
        persisted.used_rag = bool(result_data.get("used_rag", False))
        persisted.grounding_status = result_data.get("grounding_status")
        persisted.tools_used = list(result_data.get("tools_used") or [])
        persisted.tool_trace = list(result_data.get("tool_trace") or [])
        persisted.output_text = result_data.get("output_text")
        persisted.citations = list(result_data.get("citations") or [])
        persisted.token_usage = dict(result_data.get("token_usage") or {})
        persisted.error_code = None
        persisted.error_message = None
    else:
        persisted.error_code = failure_code
        persisted.error_message = failure_message

    persisted_agent = db.get(Agent, agent.id)
    if persisted_agent is not None:
        persisted_agent.execution_count = (persisted_agent.execution_count or 0) + 1
        persisted_agent.last_executed_at = completed_at

    db.commit()
    db.refresh(persisted)
    return AgentExecutionResponse.model_validate(persisted)


# ---------------------------------------------------------------------------
# Conversational Agent Workspace (Persistent Multi-Turn Threads + SSE)
# ---------------------------------------------------------------------------


def _build_conversation_response(
    db: Session, conv: AgentConversation
) -> AgentConversationResponse:
    project_name: str | None = None
    document_name: str | None = None
    if conv.project_id is not None:
        project_name = db.scalar(
            select(Project.name).where(Project.id == conv.project_id)
        )
    if conv.document_id is not None:
        document_name = db.scalar(
            select(Document.original_filename).where(Document.id == conv.document_id)
        )
    resp = AgentConversationResponse.model_validate(conv)
    resp.project_name = project_name
    resp.document_name = document_name
    return resp


def _derive_conversation_title(content: str) -> str:
    first_line = content.strip().splitlines()[0] if content.strip() else "New Conversation"
    cleaned = " ".join(first_line.split())
    if len(cleaned) <= 72:
        return cleaned or "New Conversation"
    return cleaned[:69].rstrip() + "..."


def get_conversation_for_user(
    db: Session,
    *,
    agent: Agent,
    conversation_id: uuid.UUID,
    user: User,
) -> AgentConversation:
    conv = db.get(AgentConversation, conversation_id)
    if conv is None or conv.scope != "agent" or conv.agent_id != agent.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found for this agent.",
        )
    if conv.owner_id != user.id and user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this conversation.",
        )
    return conv


def create_conversation(
    db: Session,
    *,
    agent: Agent,
    user: User,
    payload: AgentConversationCreate,
) -> AgentConversationResponse:
    settings = get_settings()
    try:
        effective_tz = validate_timezone_name(
            payload.timezone,
            default_tz=settings.agent_default_timezone,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    effective_project_id = (
        payload.project_id if payload.project_id is not None else agent.project_id
    )
    if effective_project_id is not None:
        get_project_for_user(db, project_id=effective_project_id, user=user)

    if payload.document_id is not None:
        doc = get_document_for_user(db, document_id=payload.document_id, user=user)
        if effective_project_id is not None and doc.project_id != effective_project_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Specified document does not belong to the specified project.",
            )

    conv = AgentConversation(
        scope="agent",
        agent_id=agent.id,
        owner_id=user.id,
        project_id=effective_project_id,
        document_id=payload.document_id,
        title=payload.title or "New Conversation",
        timezone=effective_tz,
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return _build_conversation_response(db, conv)


def list_conversations(
    db: Session,
    *,
    agent: Agent,
    user: User,
    limit: int = 50,
    offset: int = 0,
) -> AgentConversationListResponse:
    filters = [
        AgentConversation.scope == "agent",
        AgentConversation.agent_id == agent.id,
    ]
    if user.role != "admin":
        filters.append(AgentConversation.owner_id == user.id)

    total = int(
        db.scalar(select(func.count(AgentConversation.id)).where(*filters)) or 0
    )
    rows = db.scalars(
        select(AgentConversation)
        .where(*filters)
        .order_by(
            AgentConversation.last_message_at.desc().nullslast(),
            AgentConversation.created_at.desc(),
        )
        .limit(limit)
        .offset(offset)
    ).all()
    return AgentConversationListResponse(
        items=[_build_conversation_response(db, row) for row in rows],
        total=total,
    )


def get_conversation_detail(
    db: Session,
    *,
    agent: Agent,
    conversation_id: uuid.UUID,
    user: User,
    limit: int = 200,
) -> AgentConversationDetailResponse:
    conv = get_conversation_for_user(
        db, agent=agent, conversation_id=conversation_id, user=user
    )
    total_messages = int(
        db.scalar(
            select(func.count(AgentMessage.id)).where(
                AgentMessage.conversation_id == conv.id
            )
        )
        or 0
    )
    msgs = db.scalars(
        select(AgentMessage)
        .where(AgentMessage.conversation_id == conv.id)
        .order_by(AgentMessage.created_at.asc())
        .limit(limit)
    ).all()
    return AgentConversationDetailResponse(
        conversation=_build_conversation_response(db, conv),
        messages=[AgentMessageResponse.model_validate(m) for m in msgs],
        total_messages=total_messages,
    )


def delete_conversation(
    db: Session,
    *,
    agent: Agent,
    conversation_id: uuid.UUID,
    user: User,
) -> None:
    conv = get_conversation_for_user(
        db, agent=agent, conversation_id=conversation_id, user=user
    )
    db.delete(conv)
    db.commit()


async def stream_conversation_message(
    db: Session,
    *,
    agent: Agent,
    conversation: AgentConversation,
    user: User,
    payload: AgentConversationMessageRequest,
    runtime: AIRuntime,
    rag_service: RAGService | None = None,
    http_request: Request | None = None,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """Execute one conversational turn with history, safe tools & streaming SSE events."""
    if not agent.is_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This agent is disabled. Enable the agent before chatting.",
        )

    settings = get_settings()
    try:
        effective_timezone = validate_timezone_name(
            payload.timezone or conversation.timezone,
            default_tz=settings.agent_default_timezone,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    effective_project_id = (
        payload.project_id
        if payload.project_id is not None
        else (conversation.project_id if conversation.project_id is not None else agent.project_id)
    )
    effective_project: Project | None = None
    if effective_project_id is not None:
        effective_project = get_project_for_user(
            db, project_id=effective_project_id, user=user
        )

    effective_document_id = (
        payload.document_id if payload.document_id is not None else conversation.document_id
    )
    if effective_document_id is not None:
        doc = get_document_for_user(db, document_id=effective_document_id, user=user)
        if effective_project_id is not None and doc.project_id != effective_project_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Specified document does not belong to the specified project.",
            )

    runtime.rate_limiter.check(str(user.id))

    resolved_provider, resolved_model = resolve_effective_ai_routing(
        db,
        user=user,
        runtime=runtime,
        explicit_provider=agent.provider,
        explicit_model=agent.model,
        validate_availability=False,
    )

    execution_id = payload.execution_id or uuid.uuid4()
    if payload.execution_id is not None and db.get(AgentExecution, execution_id) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An execution with this ID already exists.",
        )

    prior_history = load_bounded_history_messages(db, conversation_id=conversation.id)
    now_dt = datetime.now(timezone.utc)

    user_msg = AgentMessage(
        conversation_id=conversation.id,
        owner_id=user.id,
        agent_id=agent.id,
        execution_id=execution_id,
        role="user",
        content=payload.content,
        status="completed",
        created_at=now_dt,
    )
    db.add(user_msg)

    if conversation.title == "New Conversation" or (conversation.message_count or 0) == 0:
        conversation.title = _derive_conversation_title(payload.content)
    conversation.timezone = effective_timezone
    conversation.message_count = (conversation.message_count or 0) + 1
    conversation.last_message_at = now_dt

    execution = AgentExecution(
        id=execution_id,
        agent_id=agent.id,
        conversation_id=conversation.id,
        owner_id=user.id,
        project_id=effective_project_id,
        document_id=effective_document_id,
        agent_name=agent.name,
        agent_type=agent.agent_type,
        task_input=payload.content,
        status="running",
        provider=resolved_provider,
        model=resolved_model,
        logical_model=resolved_model,
        used_rag=False,
        started_at=now_dt,
    )
    db.add(execution)
    db.commit()
    db.refresh(user_msg)
    db.refresh(conversation)
    db.refresh(execution)

    yield (
        "conversation_start",
        {
            "conversation_id": str(conversation.id),
            "execution_id": str(execution_id),
            "user_message": AgentMessageResponse.model_validate(user_msg).model_dump(mode="json"),
        },
    )

    t0 = time.monotonic()
    active_rag = rag_service or build_rag_service(runtime=runtime)
    bundle = ToolExecutionBundle()
    enabled_tools = [
        t for t in (agent.enabled_tools or []) if t in REGISTERED_AGENT_TOOLS
    ]

    full_messages = [*prior_history, AIMessage(role="user", content=payload.content)]
    final_content = ""
    final_provider = resolved_provider
    final_model = resolved_model
    final_logical_model = resolved_model
    final_usage: dict[str, Any] = {}
    final_status = "completed"
    failure_code: str | None = None
    failure_message: str | None = None

    try:
        # Step 1: Resolve & run allow-listed tools
        planned_direct_content: str | None = None
        planned_provider: str | None = None
        planned_model: str | None = None
        planned_logical_model: str | None = None
        planned_usage: dict[str, Any] = {}
        called_any_tool = False

        if not should_skip_tool_planning(
            payload.content,
            enabled_tools=enabled_tools,
            effective_project=effective_project,
            effective_document_id=effective_document_id,
            allow_web_search="web_search" in enabled_tools,
        ):
            tool_defs = build_ai_tool_definitions(enabled_tools)
            planning_system = build_conversational_system_prompt(
                agent.system_prompt, bundle=bundle
            )
            plan_req = AIGenerateRequest(
                messages=full_messages,
                system_instruction=planning_system,
                provider=resolved_provider,
                model=resolved_model,
                task_type=_task_profile_for_agent(agent.agent_type),
                temperature=agent.temperature,
                max_output_tokens=agent.max_output_tokens,
                tools=tool_defs,
            )
            requested_calls: list[tuple[str, dict[str, Any]]] = []
            try:
                plan_res = await runtime.router.generate(
                    plan_req,
                    user_id=user.id,
                    db=db,
                    request_id=f"{execution_id.hex}-plan",
                )
                if plan_res.tool_calls:
                    seen_calls: set[str] = set()
                    for tc in plan_res.tool_calls[:5]:
                        sig = f"{tc.name}:{json.dumps(tc.arguments or {}, sort_keys=True, default=str)}"
                        if sig not in seen_calls:
                            seen_calls.add(sig)
                            requested_calls.append((tc.name, dict(tc.arguments or {})))
                else:
                    planned_direct_content = plan_res.content
                    planned_provider = plan_res.provider
                    planned_model = plan_res.model
                    planned_logical_model = plan_res.logical_model
                    planned_usage = plan_res.usage.model_dump(mode="json")
            except UnsupportedCapabilityError:
                for fallback_name in detect_fallback_tools_needed(
                    payload.content, enabled_tools=enabled_tools
                ):
                    requested_calls.append((fallback_name, {}))

            # Deterministic safety check for explicit date/time or web queries
            existing_call_names = {name for name, _ in requested_calls}
            if (
                "current_datetime" in enabled_tools
                and "current_datetime" not in existing_call_names
                and _DATETIME_INTENT_RE.search(payload.content)
            ):
                requested_calls.insert(0, ("current_datetime", {}))
                existing_call_names.add("current_datetime")
            if (
                "web_search" in enabled_tools
                and "web_search" not in existing_call_names
                and _WEB_SEARCH_INTENT_RE.search(payload.content)
            ):
                requested_calls.append(("web_search", {"query": payload.content[:300]}))
                existing_call_names.add("web_search")
            if (
                "project_context" in enabled_tools
                and effective_project is not None
                and "project_context" not in existing_call_names
            ):
                requested_calls.append(("project_context", {}))

            # Avoid redundant second embedding + Qdrant round-trip if both RAG and semantic_search queued
            planned_names = {name for name, _ in requested_calls}
            if "document_rag" in planned_names and "semantic_search" in planned_names:
                requested_calls = [
                    (name, args) for name, args in requested_calls if name != "semantic_search"
                ]

            for tool_name, tool_args in requested_calls:
                called_any_tool = True
                yield (
                    "tool_start",
                    {
                        "tool": tool_name,
                        "status": "running",
                        "detail": f"Running {tool_name}...",
                    },
                )
                _t_res, t_trace = await run_allow_listed_tool(
                    tool_name,
                    tool_args,
                    db=db,
                    enabled_tools=enabled_tools,
                    user=user,
                    effective_project=effective_project,
                    effective_document_id=effective_document_id,
                    effective_timezone=effective_timezone,
                    default_query=payload.content,
                    execution_id=execution_id,
                    rag_service=active_rag,
                    bundle=bundle,
                    provider=resolved_provider,
                    model=resolved_model,
                    temperature=agent.temperature,
                    max_output_tokens=agent.max_output_tokens,
                    settings=None,
                    defer_synthesis_for_streaming=True,
                )
                yield ("tool_result", t_trace)

        # Step 2: Stream final conversational reply via AI Core
        if not called_any_tool and planned_direct_content:
            final_content = planned_direct_content
            final_provider = planned_provider or final_provider
            final_model = planned_model or final_model
            final_logical_model = planned_logical_model or final_logical_model
            final_usage = planned_usage
            chunk_size = 48
            for idx in range(0, len(final_content), chunk_size):
                yield ("content_delta", {"delta": final_content[idx : idx + chunk_size]})
        else:
            final_system = build_conversational_system_prompt(
                agent.system_prompt, bundle=bundle
            )
            stream_req = AIGenerateRequest(
                messages=full_messages,
                system_instruction=final_system,
                provider=resolved_provider,
                model=resolved_model,
                task_type=_task_profile_for_agent(agent.agent_type),
                temperature=agent.temperature,
                max_output_tokens=agent.max_output_tokens,
                stream=True,
            )
            chunks: list[str] = []
            async for ev in runtime.router.stream(
                stream_req,
                user_id=user.id,
                db=db,
                request_id=execution_id.hex,
            ):
                if ev.provider:
                    final_provider = ev.provider
                if ev.model:
                    final_model = ev.model
                if ev.event == "content_delta" and ev.delta:
                    chunks.append(ev.delta)
                    yield ("content_delta", {"delta": ev.delta})
                elif ev.event == "usage" and ev.usage is not None:
                    final_usage = ev.usage.model_dump(mode="json")
            final_content = "".join(chunks).strip()
            if not final_content:
                final_content = "No response was generated by the AI provider."

    except asyncio.CancelledError:
        final_status = "cancelled"
        failure_code = "EXECUTION_CANCELLED"
        failure_message = "Conversation response cancelled."
    except (
        AICoreError,
        RAGMalformedOutputError,
        EmbeddingDisabledError,
        EmbeddingProviderNotConfiguredError,
        EmbeddingConfigurationError,
        VectorStoreError,
    ) as exc:
        final_status = "failed"
        failure_code = getattr(exc, "error_code", "AI_EXECUTION_ERROR")
        failure_message = _sanitize_error_message(
            getattr(exc, "message", str(exc)),
            "Agent response generation failed.",
        )
    except HTTPException as exc:
        final_status = "failed"
        failure_code = f"HTTP_{exc.status_code}"
        failure_message = _sanitize_error_message(
            str(exc.detail) if exc.detail else None,
            "Agent response generation failed.",
        )
    except Exception:
        logger.exception(
            "Unexpected error in agent conversation (conversation_id=%s, execution_id=%s)",
            conversation.id,
            execution_id,
        )
        final_status = "failed"
        failure_code = "INTERNAL_EXECUTION_ERROR"
        failure_message = "An unexpected error occurred while generating the agent response."

    latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
    completed_at = datetime.now(timezone.utc)

    try:
        db.rollback()
    except Exception:
        pass

    persisted_conv = db.get(AgentConversation, conversation.id)
    persisted_exec = db.get(AgentExecution, execution_id)
    persisted_user_msg = db.get(AgentMessage, user_msg.id)

    assistant_content = (
        final_content
        if final_status == "completed"
        else (failure_message or "Failed to generate response.")
    )
    assistant_msg = AgentMessage(
        conversation_id=conversation.id,
        owner_id=user.id,
        agent_id=agent.id,
        execution_id=execution_id,
        role="assistant",
        content=assistant_content,
        status=final_status,
        provider=final_provider,
        model=final_model,
        logical_model=final_logical_model,
        used_rag=bundle.used_rag,
        grounding_status=bundle.grounding_status,
        tools_used=list(bundle.tools_used),
        tool_trace=list(bundle.tool_trace),
        citations=list(bundle.internal_citations),
        web_sources=list(bundle.web_sources),
        token_usage=dict(final_usage or {}),
        latency_ms=latency_ms,
        error_code=failure_code if final_status != "completed" else None,
        error_message=failure_message if final_status != "completed" else None,
        created_at=completed_at,
    )
    db.add(assistant_msg)

    if persisted_exec is not None:
        persisted_exec.status = final_status
        persisted_exec.latency_ms = latency_ms
        persisted_exec.completed_at = completed_at
        persisted_exec.provider = final_provider
        persisted_exec.model = final_model
        persisted_exec.logical_model = final_logical_model
        persisted_exec.used_rag = bundle.used_rag
        persisted_exec.grounding_status = bundle.grounding_status
        persisted_exec.tools_used = list(bundle.tools_used)
        persisted_exec.tool_trace = list(bundle.tool_trace)
        persisted_exec.citations = list(bundle.internal_citations)
        persisted_exec.token_usage = dict(final_usage or {})
        if final_status == "completed":
            persisted_exec.output_text = final_content
            persisted_exec.error_code = None
            persisted_exec.error_message = None
        else:
            persisted_exec.error_code = failure_code
            persisted_exec.error_message = failure_message

    if persisted_conv is not None:
        persisted_conv.message_count = (persisted_conv.message_count or 0) + 1
        persisted_conv.last_message_at = completed_at

    persisted_agent = db.get(Agent, agent.id)
    if persisted_agent is not None:
        persisted_agent.execution_count = (persisted_agent.execution_count or 0) + 1
        persisted_agent.last_executed_at = completed_at

    db.commit()
    db.refresh(assistant_msg)
    if persisted_conv is not None:
        db.refresh(persisted_conv)
    if persisted_exec is not None:
        db.refresh(persisted_exec)

    conv_resp = _build_conversation_response(db, persisted_conv or conversation)
    user_resp = AgentMessageResponse.model_validate(persisted_user_msg or user_msg)
    assistant_resp = AgentMessageResponse.model_validate(assistant_msg)
    exec_resp = AgentExecutionResponse.model_validate(persisted_exec or execution)

    if final_status == "completed":
        yield (
            "message_complete",
            AgentConversationTurnResponse(
                conversation=conv_resp,
                user_message=user_resp,
                assistant_message=assistant_resp,
                execution=exec_resp,
            ).model_dump(mode="json"),
        )
    else:
        yield (
            "error",
            {
                "error_code": failure_code or "AI_EXECUTION_ERROR",
                "error_message": failure_message or "Agent response failed.",
                "turn": AgentConversationTurnResponse(
                    conversation=conv_resp,
                    user_message=user_resp,
                    assistant_message=assistant_resp,
                    execution=exec_resp,
                ).model_dump(mode="json"),
            },
        )


async def send_conversation_message(
    db: Session,
    *,
    agent: Agent,
    conversation: AgentConversation,
    user: User,
    payload: AgentConversationMessageRequest,
    runtime: AIRuntime,
    rag_service: RAGService | None = None,
    http_request: Request | None = None,
) -> AgentConversationTurnResponse:
    """Non-streaming conversational turn sharing the exact streaming pipeline."""
    last_turn: dict[str, Any] | None = None
    async for event_name, data in stream_conversation_message(
        db,
        agent=agent,
        conversation=conversation,
        user=user,
        payload=payload,
        runtime=runtime,
        rag_service=rag_service,
        http_request=http_request,
    ):
        if event_name == "message_complete":
            last_turn = data
        elif event_name == "error" and isinstance(data.get("turn"), dict):
            last_turn = data["turn"]

    if last_turn is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Conversation turn produced no persisted response.",
        )
    return AgentConversationTurnResponse.model_validate(last_turn)


def cancel_execution(
    db: Session,
    *,
    execution: AgentExecution,
) -> AgentExecutionResponse:
    if execution.status != "running":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot cancel execution in '{execution.status}' state.",
        )

    cancel_event = _ACTIVE_CANCELLATIONS.get(execution.id)
    if cancel_event is not None:
        cancel_event.set()

    execution.status = "cancelled"
    execution.error_code = "EXECUTION_CANCELLED"
    execution.error_message = "Execution was cancelled by user."
    execution.completed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(execution)
    return AgentExecutionResponse.model_validate(execution)
