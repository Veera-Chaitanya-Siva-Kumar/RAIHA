"""Unified conversational service for General AI Chat and Project AI Chat."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.core.capabilities import TaskProfile
from app.ai.core.exceptions import AICoreError, UnsupportedCapabilityError
from app.ai.core.runtime import AIRuntime
from app.ai.core.user_routing import resolve_effective_ai_routing
from app.ai.embeddings import (
    EmbeddingConfigurationError,
    EmbeddingDisabledError,
    EmbeddingProviderNotConfiguredError,
)
from app.ai.rag import RAGMalformedOutputError, RAGService, build_rag_service
from app.ai.schemas.requests import AIGenerateRequest, AIMessage
from app.ai.vector_store import VectorStoreError
from app.core.config import get_settings
from app.models.agent import AgentConversation, AgentMessage
from app.models.document import Document
from app.models.project import Project
from app.models.user import User
from app.schemas.chat import (
    ChatConversationCreate,
    ChatConversationDetailResponse,
    ChatConversationListResponse,
    ChatConversationResponse,
    ChatConversationUpdate,
    ChatMessageResponse,
    ChatMessageSendRequest,
    ChatTurnResponse,
)
from app.services.agent_tools import (
    ToolExecutionBundle,
    _DATETIME_INTENT_RE,
    _WEB_SEARCH_INTENT_RE,
    build_ai_tool_definitions,
    build_conversational_system_prompt,
    detect_fallback_tools_needed,
    load_bounded_history_messages,
    run_allow_listed_tool,
    sanitize_tool_text,
    should_skip_tool_planning,
    validate_timezone_name,
)
from app.services.document_service import get_document_for_user
from app.services.project_service import get_project_for_user

logger = logging.getLogger("raiha.services.chats")

GENERAL_BASE_SYSTEM_PROMPT = (
    "You are RAIHA (The Arcane Intelligence Core), a helpful, accurate enterprise AI assistant. "
    "You support multi-turn conversations across general questions, coding, analysis, workspace documents, "
    "current date/time checks, and external web research. Adapt formatting cleanly using Markdown headings, "
    "lists, tables, and fenced code blocks where helpful."
)

PROJECT_BASE_SYSTEM_PROMPT = (
    "You are RAIHA Project Assistant, scoped strictly to the active authorized project and its linked documents. "
    "Combine internal project context and document evidence ([C1]/[S1]) with live date/time and optional external "
    "web research ([W1]) when relevant. Always distinguish internal project facts from external web sources."
)


def _build_chat_conversation_response(
    db: Session, conv: AgentConversation
) -> ChatConversationResponse:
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
    resp = ChatConversationResponse.model_validate(conv)
    resp.project_name = project_name
    resp.document_name = document_name
    return resp


def _derive_chat_title(content: str) -> str:
    first_line = content.strip().splitlines()[0] if content.strip() else "New AI Session"
    cleaned = " ".join(first_line.split())
    if len(cleaned) <= 72:
        return cleaned or "New AI Session"
    return cleaned[:69].rstrip() + "..."


def get_chat_conversation_for_user(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    user: User,
) -> AgentConversation:
    conv = db.get(AgentConversation, conversation_id)
    if conv is None or conv.scope not in ("general", "project"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found.",
        )
    if conv.owner_id != user.id and user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this conversation.",
        )
    return conv


def create_chat_conversation(
    db: Session,
    *,
    user: User,
    payload: ChatConversationCreate,
) -> ChatConversationResponse:
    settings = get_settings()
    try:
        effective_tz = validate_timezone_name(
            payload.timezone, default_tz=settings.agent_default_timezone
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    if payload.scope == "project" and payload.project_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="project_id is required when creating a project-scoped conversation.",
        )

    if payload.project_id is not None:
        get_project_for_user(db, project_id=payload.project_id, user=user)

    if payload.document_id is not None:
        doc = get_document_for_user(db, document_id=payload.document_id, user=user)
        if payload.project_id is not None and doc.project_id != payload.project_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Specified document does not belong to the specified project.",
            )

    default_title = (
        payload.title
        or ("New Project Chat" if payload.scope == "project" else "New AI Session")
    )
    conv = AgentConversation(
        scope=payload.scope,
        agent_id=None,
        owner_id=user.id,
        project_id=payload.project_id,
        document_id=payload.document_id,
        title=default_title,
        timezone=effective_tz,
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return _build_chat_conversation_response(db, conv)


def list_chat_conversations(
    db: Session,
    *,
    user: User,
    scope: str | None = None,
    project_id: uuid.UUID | None = None,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> ChatConversationListResponse:
    filters: list[Any] = [AgentConversation.scope.in_(("general", "project"))]
    if user.role != "admin":
        filters.append(AgentConversation.owner_id == user.id)

    if scope:
        filters.append(AgentConversation.scope == scope)

    if project_id is not None:
        get_project_for_user(db, project_id=project_id, user=user)
        filters.append(AgentConversation.project_id == project_id)

    if search and search.strip():
        filters.append(AgentConversation.title.ilike(f"%{search.strip()}%"))

    total = int(
        db.scalar(select(func.count(AgentConversation.id)).where(*filters)) or 0
    )
    rows = db.scalars(
        select(AgentConversation)
        .where(*filters)
        .order_by(
            AgentConversation.last_message_at.desc().nullslast(),
            AgentConversation.updated_at.desc(),
        )
        .limit(limit)
        .offset(offset)
    ).all()
    return ChatConversationListResponse(
        items=[_build_chat_conversation_response(db, row) for row in rows],
        total=total,
    )


def get_chat_conversation_detail(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    user: User,
    limit: int = 200,
) -> ChatConversationDetailResponse:
    conv = get_chat_conversation_for_user(
        db, conversation_id=conversation_id, user=user
    )
    if conv.project_id is not None:
        get_project_for_user(db, project_id=conv.project_id, user=user)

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
    return ChatConversationDetailResponse(
        conversation=_build_chat_conversation_response(db, conv),
        messages=[ChatMessageResponse.model_validate(m) for m in msgs],
        total_messages=total_messages,
    )


def update_chat_conversation(
    db: Session,
    *,
    conversation: AgentConversation,
    user: User,
    payload: ChatConversationUpdate,
) -> ChatConversationResponse:
    fields_set = payload.model_fields_set
    if "title" in fields_set and payload.title is not None:
        conversation.title = payload.title

    if "timezone" in fields_set and payload.timezone is not None:
        try:
            conversation.timezone = validate_timezone_name(
                payload.timezone, default_tz=get_settings().agent_default_timezone
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc

    if "project_id" in fields_set:
        if conversation.scope == "project" and payload.project_id != conversation.project_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot reassign a project-scoped conversation to another project.",
            )
        if payload.project_id is not None:
            get_project_for_user(db, project_id=payload.project_id, user=user)
        conversation.project_id = payload.project_id

    if "document_id" in fields_set:
        if payload.document_id is not None:
            doc = get_document_for_user(db, document_id=payload.document_id, user=user)
            if conversation.project_id is not None and doc.project_id != conversation.project_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Specified document does not belong to the conversation project.",
                )
        conversation.document_id = payload.document_id

    db.commit()
    db.refresh(conversation)
    return _build_chat_conversation_response(db, conversation)


def delete_chat_conversation(
    db: Session,
    *,
    conversation: AgentConversation,
) -> None:
    db.delete(conversation)
    db.commit()


async def stream_chat_message(
    db: Session,
    *,
    conversation: AgentConversation,
    user: User,
    payload: ChatMessageSendRequest,
    runtime: AIRuntime,
    rag_service: RAGService | None = None,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """Execute one conversational turn in General or Project AI Chat and yield SSE events."""
    settings = get_settings()
    try:
        effective_timezone = validate_timezone_name(
            payload.timezone or conversation.timezone,
            default_tz=settings.agent_default_timezone,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    # Strict project scope isolation
    effective_project: Project | None = None
    if conversation.scope == "project":
        if conversation.project_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Project conversation has no associated project.",
            )
        if payload.project_id is not None and payload.project_id != conversation.project_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Project chat requests cannot target another project.",
            )
        effective_project_id: uuid.UUID | None = conversation.project_id
        effective_project = get_project_for_user(
            db, project_id=conversation.project_id, user=user
        )
    else:
        effective_project_id = (
            payload.project_id
            if payload.project_id is not None
            else conversation.project_id
        )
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
                detail="Specified document does not belong to the active project.",
            )

    resolved_provider, resolved_model = resolve_effective_ai_routing(
        db,
        user=user,
        runtime=runtime,
        explicit_provider=payload.provider,
        explicit_model=payload.model,
        validate_availability=True,
    )

    runtime.rate_limiter.check(str(user.id))

    request_uuid = uuid.uuid4()
    t_hist0 = time.perf_counter()
    prior_history = load_bounded_history_messages(db, conversation_id=conversation.id)
    history_ms = round((time.perf_counter() - t_hist0) * 1000.0, 1)
    now_dt = datetime.now(timezone.utc)

    user_msg = AgentMessage(
        conversation_id=conversation.id,
        owner_id=user.id,
        agent_id=None,
        execution_id=None,
        role="user",
        content=payload.content,
        status="completed",
        created_at=now_dt,
    )
    db.add(user_msg)

    if (
        conversation.title in ("New AI Session", "New Project Chat", "New Conversation")
        or (conversation.message_count or 0) == 0
    ):
        conversation.title = _derive_chat_title(payload.content)
    conversation.timezone = effective_timezone
    conversation.message_count = (conversation.message_count or 0) + 1
    conversation.last_message_at = now_dt
    db.commit()
    db.refresh(user_msg)
    db.refresh(conversation)

    yield (
        "conversation_start",
        {
            "conversation_id": str(conversation.id),
            "execution_id": str(request_uuid),
            "user_message": ChatMessageResponse.model_validate(user_msg).model_dump(mode="json"),
        },
    )

    t0 = time.monotonic()
    active_rag = rag_service or build_rag_service(runtime=runtime)
    bundle = ToolExecutionBundle()

    if conversation.scope == "project":
        enabled_tools = [
            "project_context",
            "document_rag",
            "semantic_search",
            "current_datetime",
        ]
        if payload.use_external_web_search:
            enabled_tools.append("web_search")
        base_prompt = PROJECT_BASE_SYSTEM_PROMPT
    else:
        enabled_tools = ["current_datetime", "document_rag", "semantic_search"]
        if payload.use_external_web_search:
            enabled_tools.append("web_search")
        if effective_project is not None:
            enabled_tools.append("project_context")
        base_prompt = GENERAL_BASE_SYSTEM_PROMPT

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
        planned_direct_content: str | None = None
        planned_provider: str | None = None
        planned_model: str | None = None
        planned_logical_model: str | None = None
        planned_usage: dict[str, Any] = {}
        called_any_tool = False
        plan_ms = 0.0
        tools_ms = 0.0
        ttft_ms: float | None = None

        requested_calls: list[tuple[str, dict[str, Any]]] = []
        is_live_rag = isinstance(active_rag, RAGService)

        if conversation.scope == "project" and is_live_rag:
            # Fast single-pass project RAG pipeline: skip redundant planning LLM round-trip.
            requested_calls.append(("project_context", {}))
            requested_calls.append(("document_rag", {"query": payload.content[:4000]}))
        else:
            skip_planning = conversation.scope == "general" and should_skip_tool_planning(
                payload.content,
                enabled_tools=enabled_tools,
                effective_project=effective_project,
                effective_document_id=effective_document_id,
                allow_web_search=payload.use_external_web_search,
            )

            if not skip_planning:
                t_plan0 = time.perf_counter()
                tool_defs = build_ai_tool_definitions(enabled_tools)
                planning_system = build_conversational_system_prompt(base_prompt, bundle=bundle)
                plan_req = AIGenerateRequest(
                    messages=full_messages,
                    system_instruction=planning_system,
                    provider=resolved_provider,
                    model=resolved_model,
                    task_type=TaskProfile.DEFAULT_CHAT,
                    temperature=0.3,
                    max_output_tokens=2048,
                    tools=tool_defs,
                )
                try:
                    plan_res = await runtime.router.generate(
                        plan_req,
                        user_id=user.id,
                        db=db,
                        request_id=f"{request_uuid.hex}-plan",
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
                        payload.content,
                        enabled_tools=enabled_tools,
                        prefer_document_rag=bool(
                            conversation.scope == "project" or effective_document_id is not None
                        ),
                    ):
                        requested_calls.append((fallback_name, {}))
                plan_ms = round((time.perf_counter() - t_plan0) * 1000.0, 1)

        # Avoid duplicate embedding + Qdrant queries when both document_rag and semantic_search are planned
        planned_names = {name for name, _ in requested_calls}
        if "document_rag" in planned_names and "semantic_search" in planned_names:
            requested_calls = [
                (name, args) for name, args in requested_calls if name != "semantic_search"
            ]

        # Safety guards for explicit time/date, web search, or scoped project/doc context
        existing_names = {name for name, _ in requested_calls}
        if (
            "current_datetime" not in existing_names
            and _DATETIME_INTENT_RE.search(payload.content)
        ):
            requested_calls.insert(0, ("current_datetime", {}))
            existing_names.add("current_datetime")
        if (
            payload.use_external_web_search
            and "web_search" in enabled_tools
            and "web_search" not in existing_names
            and _WEB_SEARCH_INTENT_RE.search(payload.content)
        ):
            requested_calls.append(("web_search", {"query": payload.content[:300]}))
            existing_names.add("web_search")
        if (
            effective_project is not None
            and "project_context" in enabled_tools
            and "project_context" not in existing_names
        ):
            requested_calls.append(("project_context", {}))

        t_tools0 = time.perf_counter()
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
                execution_id=request_uuid,
                rag_service=active_rag,
                bundle=bundle,
                provider=resolved_provider,
                model=resolved_model,
                temperature=0.3,
                max_output_tokens=2048,
                settings=None,
                defer_synthesis_for_streaming=True,
            )
            yield ("tool_result", t_trace)
        if requested_calls:
            tools_ms = round((time.perf_counter() - t_tools0) * 1000.0, 1)

        if not called_any_tool and planned_direct_content:
            final_content = planned_direct_content
            final_provider = planned_provider or final_provider
            final_model = planned_model or final_model
            final_logical_model = planned_logical_model or final_logical_model
            final_usage = planned_usage
            ttft_ms = round((time.monotonic() - t0) * 1000.0, 1)
            chunk_size = 48
            for idx in range(0, len(final_content), chunk_size):
                yield ("content_delta", {"delta": final_content[idx : idx + chunk_size]})
        else:
            final_system = build_conversational_system_prompt(base_prompt, bundle=bundle)
            stream_req = AIGenerateRequest(
                messages=full_messages,
                system_instruction=final_system,
                provider=resolved_provider,
                model=resolved_model,
                task_type=TaskProfile.DEFAULT_CHAT,
                temperature=0.3,
                max_output_tokens=2048,
                stream=True,
            )
            chunks: list[str] = []
            async for ev in runtime.router.stream(
                stream_req,
                user_id=user.id,
                db=db,
                request_id=request_uuid.hex,
            ):
                if ev.provider:
                    final_provider = ev.provider
                if ev.model:
                    final_model = ev.model
                if ev.event == "content_delta" and ev.delta:
                    if ttft_ms is None:
                        ttft_ms = round((time.monotonic() - t0) * 1000.0, 1)
                    chunks.append(ev.delta)
                    yield ("content_delta", {"delta": ev.delta})
                elif ev.event == "usage" and ev.usage is not None:
                    final_usage = ev.usage.model_dump(mode="json")
            final_content = "".join(chunks).strip() or "No response was generated by the AI provider."
            logger.info(
                "chat_turn request_id=%s conv_id=%s scope=%s history_ms=%.1f plan_ms=%.1f tools_ms=%.1f ttft_ms=%s total_ms=%.1f provider=%s model=%s citations=%d web=%d",
                request_uuid.hex,
                conversation.id,
                conversation.scope,
                history_ms,
                plan_ms,
                tools_ms,
                ttft_ms,
                round((time.monotonic() - t0) * 1000.0, 1),
                final_provider,
                final_model,
                len(bundle.internal_citations),
                len(bundle.web_sources),
            )

    except asyncio.CancelledError:
        final_status = "cancelled"
        failure_code = "EXECUTION_CANCELLED"
        failure_message = "Response generation cancelled."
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
        failure_message = sanitize_tool_text(
            getattr(exc, "message", str(exc)),
            "AI response generation failed.",
        )[:400]
    except HTTPException as exc:
        final_status = "failed"
        failure_code = f"HTTP_{exc.status_code}"
        failure_message = sanitize_tool_text(
            str(exc.detail) if exc.detail else None,
            "AI response generation failed.",
        )[:400]
    except Exception:
        logger.exception(
            "Unexpected error in chat conversation (conversation_id=%s)",
            conversation.id,
        )
        final_status = "failed"
        failure_code = "INTERNAL_CHAT_ERROR"
        failure_message = "An unexpected error occurred while generating the AI response."

    latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
    completed_at = datetime.now(timezone.utc)

    try:
        db.rollback()
    except Exception:
        pass

    persisted_conv = db.get(AgentConversation, conversation.id)
    persisted_user_msg = db.get(AgentMessage, user_msg.id)

    assistant_content = (
        final_content
        if final_status == "completed"
        else (failure_message or "Failed to generate response.")
    )
    assistant_msg = AgentMessage(
        conversation_id=conversation.id,
        owner_id=user.id,
        agent_id=None,
        execution_id=None,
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

    if persisted_conv is not None:
        persisted_conv.message_count = (persisted_conv.message_count or 0) + 1
        persisted_conv.last_message_at = completed_at

    db.commit()
    db.refresh(assistant_msg)
    if persisted_conv is not None:
        db.refresh(persisted_conv)

    conv_resp = _build_chat_conversation_response(db, persisted_conv or conversation)
    user_resp = ChatMessageResponse.model_validate(persisted_user_msg or user_msg)
    assistant_resp = ChatMessageResponse.model_validate(assistant_msg)

    if final_status == "completed":
        yield (
            "message_complete",
            ChatTurnResponse(
                conversation=conv_resp,
                user_message=user_resp,
                assistant_message=assistant_resp,
            ).model_dump(mode="json"),
        )
    else:
        yield (
            "error",
            {
                "error_code": failure_code or "AI_EXECUTION_ERROR",
                "error_message": failure_message or "AI response failed.",
                "turn": ChatTurnResponse(
                    conversation=conv_resp,
                    user_message=user_resp,
                    assistant_message=assistant_resp,
                ).model_dump(mode="json"),
            },
        )


async def send_chat_message(
    db: Session,
    *,
    conversation: AgentConversation,
    user: User,
    payload: ChatMessageSendRequest,
    runtime: AIRuntime,
    rag_service: RAGService | None = None,
) -> ChatTurnResponse:
    """Non-streaming conversational turn sharing the streaming pipeline."""
    last_turn: dict[str, Any] | None = None
    async for event_name, data in stream_chat_message(
        db,
        conversation=conversation,
        user=user,
        payload=payload,
        runtime=runtime,
        rag_service=rag_service,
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
    return ChatTurnResponse.model_validate(last_turn)
