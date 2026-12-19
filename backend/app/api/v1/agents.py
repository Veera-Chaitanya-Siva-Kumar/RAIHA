"""Authenticated AI Agents CRUD, tool configuration, execution & history endpoints."""

from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.ai.core.exceptions import AIRateLimitExceededError
from app.ai.core.runtime import AIRuntime, get_ai_runtime
from app.ai.rag import RAGService, build_rag_service
from app.api.deps import get_current_active_user
from app.core.database import get_db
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
    AgentExecutionListResponse,
    AgentExecutionResponse,
    AgentListResponse,
    AgentResponse,
    AgentsDashboardResponse,
    AgentTemplateListResponse,
    AgentUpdate,
)
from app.schemas.common import ErrorResponse
from app.services import agent_service

router = APIRouter(prefix="/agents", tags=["Agents"])


def get_agent_rag_service(runtime: AIRuntime = Depends(get_ai_runtime)) -> RAGService:
    return build_rag_service(runtime=runtime)


@router.get(
    "/templates",
    response_model=AgentTemplateListResponse,
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
    summary="List built-in agent templates and supported safe tools",
)
def list_templates(
    _current_user: User = Depends(get_current_active_user),
):
    return agent_service.list_templates_and_tools()


@router.get(
    "/dashboard",
    response_model=AgentsDashboardResponse,
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
    summary="Get user-scoped Agents dashboard counts, provider readiness, and recent executions",
)
def get_dashboard(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
):
    return agent_service.get_dashboard_summary(db, user=current_user, runtime=runtime)


@router.get(
    "/executions",
    response_model=AgentExecutionListResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Agent not found"},
    },
    summary="List paginated execution history for the authenticated user",
)
def list_agent_executions(
    agent_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(
        default=None, alias="status", pattern="^(running|completed|failed|cancelled)$"
    ),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    items, total = agent_service.list_executions(
        db,
        user=current_user,
        agent_id=agent_id,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )
    return AgentExecutionListResponse(items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/executions/{execution_id}",
    response_model=AgentExecutionResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Execution not found"},
    },
    summary="Get detailed information for a specific agent execution",
)
def get_agent_execution(
    execution_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    execution = agent_service.get_execution_for_user(
        db, execution_id=execution_id, user=current_user
    )
    return AgentExecutionResponse.model_validate(execution)


@router.post(
    "/executions/{execution_id}/cancel",
    response_model=AgentExecutionResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Execution not found"},
        409: {"model": ErrorResponse, "description": "Execution is not running"},
    },
    summary="Cancel an in-progress agent execution",
)
def cancel_agent_execution(
    execution_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    execution = agent_service.get_execution_for_user(
        db, execution_id=execution_id, user=current_user
    )
    return agent_service.cancel_execution(db, execution=execution)


@router.post(
    "",
    response_model=AgentResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid provider, model, or configuration"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Project access forbidden"},
        404: {"model": ErrorResponse, "description": "Project or model not found"},
        409: {"model": ErrorResponse, "description": "Duplicate agent name"},
    },
    summary="Create a configurable AI agent",
)
def create_agent(
    payload: AgentCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
):
    return agent_service.create_agent(
        db, owner=current_user, payload=payload, runtime=runtime
    )


@router.get(
    "",
    response_model=AgentListResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Project access forbidden"},
        404: {"model": ErrorResponse, "description": "Project not found"},
    },
    summary="List configured AI agents owned by the authenticated user",
)
def list_agents(
    search: str | None = Query(default=None, max_length=120),
    agent_type: str | None = Query(default=None, max_length=40),
    is_enabled: bool | None = Query(default=None),
    project_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    items, total = agent_service.list_agents(
        db,
        user=current_user,
        search=search,
        agent_type=agent_type,
        is_enabled=is_enabled,
        project_id=project_id,
        limit=limit,
        offset=offset,
    )
    return AgentListResponse(items=items, total=total)


@router.get(
    "/{agent_id}",
    response_model=AgentResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Agent not found"},
    },
    summary="Get details for an owned agent",
)
def get_agent(
    agent_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    agent = agent_service.get_agent_for_user(db, agent_id=agent_id, user=current_user)
    return agent_service.build_agent_response(db, agent)


@router.patch(
    "/{agent_id}",
    response_model=AgentResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid provider, model, or configuration"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Agent, project, or model not found"},
        409: {"model": ErrorResponse, "description": "Duplicate agent name"},
    },
    summary="Update or enable/disable an owned agent",
)
def update_agent(
    agent_id: uuid.UUID,
    payload: AgentUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
):
    agent = agent_service.get_agent_for_user(db, agent_id=agent_id, user=current_user)
    return agent_service.update_agent(
        db, agent=agent, user=current_user, payload=payload, runtime=runtime
    )


@router.delete(
    "/{agent_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Agent not found"},
    },
    summary="Delete an owned agent (retains execution audit history with null agent reference)",
)
def delete_agent(
    agent_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    agent = agent_service.get_agent_for_user(db, agent_id=agent_id, user=current_user)
    agent_service.delete_agent(db, agent=agent)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{agent_id}/execute",
    response_model=AgentExecutionResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Agent disabled or invalid task parameters"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Agent, project, or document not found"},
        409: {"model": ErrorResponse, "description": "Duplicate execution ID"},
        429: {"model": ErrorResponse, "description": "AI request rate limit exceeded"},
    },
    summary="Execute an enabled AI agent task and persist execution telemetry",
)
async def execute_agent_task(
    agent_id: uuid.UUID,
    payload: AgentExecuteRequest,
    http_request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
    rag_service: RAGService = Depends(get_agent_rag_service),
):
    agent = agent_service.get_agent_for_user(db, agent_id=agent_id, user=current_user)
    try:
        return await agent_service.execute_agent(
            db,
            agent=agent,
            user=current_user,
            payload=payload,
            runtime=runtime,
            rag_service=rag_service,
            http_request=http_request,
        )
    except AIRateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=exc.message,
        ) from exc


@router.post(
    "/{agent_id}/conversations",
    response_model=AgentConversationResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid scope or timezone"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Agent, project, or document not found"},
    },
    summary="Start a new persistent conversation thread with an agent",
)
def create_agent_conversation(
    agent_id: uuid.UUID,
    payload: AgentConversationCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    agent = agent_service.get_agent_for_user(db, agent_id=agent_id, user=current_user)
    return agent_service.create_conversation(
        db, agent=agent, user=current_user, payload=payload
    )


@router.get(
    "/{agent_id}/conversations",
    response_model=AgentConversationListResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Agent not found"},
    },
    summary="List conversation threads for an owned agent",
)
def list_agent_conversations(
    agent_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    agent = agent_service.get_agent_for_user(db, agent_id=agent_id, user=current_user)
    return agent_service.list_conversations(
        db, agent=agent, user=current_user, limit=limit, offset=offset
    )


@router.get(
    "/{agent_id}/conversations/{conversation_id}",
    response_model=AgentConversationDetailResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Agent or conversation not found"},
    },
    summary="Get conversation metadata and ordered message history",
)
def get_agent_conversation_detail(
    agent_id: uuid.UUID,
    conversation_id: uuid.UUID,
    limit: int = Query(default=200, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    agent = agent_service.get_agent_for_user(db, agent_id=agent_id, user=current_user)
    return agent_service.get_conversation_detail(
        db, agent=agent, conversation_id=conversation_id, user=current_user, limit=limit
    )


@router.delete(
    "/{agent_id}/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Agent or conversation not found"},
    },
    summary="Delete a conversation thread and all of its persisted messages",
)
def delete_agent_conversation(
    agent_id: uuid.UUID,
    conversation_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    agent = agent_service.get_agent_for_user(db, agent_id=agent_id, user=current_user)
    agent_service.delete_conversation(
        db, agent=agent, conversation_id=conversation_id, user=current_user
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{agent_id}/conversations/{conversation_id}/messages",
    response_model=AgentConversationTurnResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Agent disabled or invalid request"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Agent or conversation not found"},
        409: {"model": ErrorResponse, "description": "Duplicate execution ID"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
    },
    summary="Send a user message in an agent conversation and persist the assistant turn",
)
async def send_agent_conversation_message(
    agent_id: uuid.UUID,
    conversation_id: uuid.UUID,
    payload: AgentConversationMessageRequest,
    http_request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
    rag_service: RAGService = Depends(get_agent_rag_service),
):
    agent = agent_service.get_agent_for_user(db, agent_id=agent_id, user=current_user)
    conv = agent_service.get_conversation_for_user(
        db, agent=agent, conversation_id=conversation_id, user=current_user
    )
    try:
        return await agent_service.send_conversation_message(
            db,
            agent=agent,
            conversation=conv,
            user=current_user,
            payload=payload,
            runtime=runtime,
            rag_service=rag_service,
            http_request=http_request,
        )
    except AIRateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=exc.message,
        ) from exc


@router.post(
    "/{agent_id}/conversations/{conversation_id}/messages/stream",
    responses={
        200: {"description": "Server-Sent Events (SSE) stream for conversational turn"},
        400: {"model": ErrorResponse, "description": "Agent disabled or invalid request"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Agent or conversation not found"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
    },
    summary="Stream tool progress and assistant tokens over SSE for an agent conversation turn",
)
async def stream_agent_conversation_message(
    agent_id: uuid.UUID,
    conversation_id: uuid.UUID,
    payload: AgentConversationMessageRequest,
    http_request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
    rag_service: RAGService = Depends(get_agent_rag_service),
):
    agent = agent_service.get_agent_for_user(db, agent_id=agent_id, user=current_user)
    conv = agent_service.get_conversation_for_user(
        db, agent=agent, conversation_id=conversation_id, user=current_user
    )

    # Run synchronous preflight inside generator's first yield OR validate upfront cleanly:
    stream_iter = agent_service.stream_conversation_message(
        db,
        agent=agent,
        conversation=conv,
        user=current_user,
        payload=payload,
        runtime=runtime,
        rag_service=rag_service,
        http_request=http_request,
    )

    try:
        first_event = await stream_iter.__anext__()
    except StopAsyncIteration:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Conversation stream closed unexpectedly.",
        )
    except AIRateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=exc.message,
        ) from exc

    async def event_generator():
        try:
            event_name, data = first_event
            yield f"event: {event_name}\ndata: {json.dumps(data)}\n\n"
            async for event_name, data in stream_iter:
                yield f"event: {event_name}\ndata: {json.dumps(data)}\n\n"
        except Exception:
            err_payload = {
                "error_code": "STREAM_INTERNAL_ERROR",
                "error_message": "Unexpected error during agent conversation stream.",
            }
            yield f"event: error\ndata: {json.dumps(err_payload)}\n\n"
        finally:
            aclose = getattr(stream_iter, "aclose", None)
            if callable(aclose):
                await aclose()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
