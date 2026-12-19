"""Authenticated General AI Chat and Project AI Chat persistence & streaming APIs."""

from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.ai.core.exceptions import AIRateLimitExceededError
from app.ai.core.runtime import AIRuntime, get_ai_runtime
from app.ai.rag import RAGService, build_rag_service
from app.api.deps import get_current_active_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.chat import (
    ChatConversationCreate,
    ChatConversationDetailResponse,
    ChatConversationListResponse,
    ChatConversationResponse,
    ChatConversationUpdate,
    ChatMessageSendRequest,
    ChatTurnResponse,
)
from app.schemas.common import ErrorResponse
from app.services import chat_service

router = APIRouter(prefix="/chats", tags=["AI Chats"])


def get_chat_rag_service(runtime: AIRuntime = Depends(get_ai_runtime)) -> RAGService:
    return build_rag_service(runtime=runtime)


@router.post(
    "",
    response_model=ChatConversationResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid scope, document, or timezone"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Project or document access forbidden"},
        404: {"model": ErrorResponse, "description": "Project or document not found"},
    },
    summary="Create a new persistent General or Project AI Chat conversation",
)
def create_chat_conversation(
    payload: ChatConversationCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return chat_service.create_chat_conversation(
        db, user=current_user, payload=payload
    )


@router.get(
    "",
    response_model=ChatConversationListResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Project access forbidden"},
        404: {"model": ErrorResponse, "description": "Project not found"},
    },
    summary="List persistent General or Project AI Chat conversations for the user",
)
def list_chat_conversations(
    scope: str | None = Query(default=None, pattern="^(general|project)$"),
    project_id: uuid.UUID | None = Query(default=None),
    search: str | None = Query(default=None, max_length=150),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return chat_service.list_chat_conversations(
        db,
        user=current_user,
        scope=scope,
        project_id=project_id,
        search=search,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{conversation_id}",
    response_model=ChatConversationDetailResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Conversation not found"},
    },
    summary="Get conversation metadata and ordered persisted message history",
)
def get_chat_conversation(
    conversation_id: uuid.UUID,
    limit: int = Query(default=200, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return chat_service.get_chat_conversation_detail(
        db, conversation_id=conversation_id, user=current_user, limit=limit
    )


@router.patch(
    "/{conversation_id}",
    response_model=ChatConversationResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid update payload"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Conversation not found"},
    },
    summary="Rename or update scope metadata for a conversation",
)
def update_chat_conversation(
    conversation_id: uuid.UUID,
    payload: ChatConversationUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    conv = chat_service.get_chat_conversation_for_user(
        db, conversation_id=conversation_id, user=current_user
    )
    return chat_service.update_chat_conversation(
        db, conversation=conv, user=current_user, payload=payload
    )


@router.delete(
    "/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Conversation not found"},
    },
    summary="Delete a conversation and all its messages",
)
def delete_chat_conversation(
    conversation_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    conv = chat_service.get_chat_conversation_for_user(
        db, conversation_id=conversation_id, user=current_user
    )
    chat_service.delete_chat_conversation(db, conversation=conv)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{conversation_id}/messages",
    response_model=ChatTurnResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid request or scope mismatch"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Conversation not found"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
        503: {"model": ErrorResponse, "description": "Preferred AI provider unavailable"},
    },
    summary="Send a message in a persistent General or Project AI Chat conversation",
)
async def send_chat_message(
    conversation_id: uuid.UUID,
    payload: ChatMessageSendRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
    rag_service: RAGService = Depends(get_chat_rag_service),
):
    conv = chat_service.get_chat_conversation_for_user(
        db, conversation_id=conversation_id, user=current_user
    )
    try:
        return await chat_service.send_chat_message(
            db,
            conversation=conv,
            user=current_user,
            payload=payload,
            runtime=runtime,
            rag_service=rag_service,
        )
    except AIRateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=exc.message
        ) from exc


@router.post(
    "/{conversation_id}/messages/stream",
    responses={
        200: {"description": "Server-Sent Events (SSE) stream for chat turn"},
        400: {"model": ErrorResponse, "description": "Invalid request or scope mismatch"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Access forbidden"},
        404: {"model": ErrorResponse, "description": "Conversation not found"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
        503: {"model": ErrorResponse, "description": "Preferred AI provider unavailable"},
    },
    summary="Stream tool progress and assistant tokens over SSE for General or Project AI Chat",
)
async def stream_chat_message(
    conversation_id: uuid.UUID,
    payload: ChatMessageSendRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
    rag_service: RAGService = Depends(get_chat_rag_service),
):
    conv = chat_service.get_chat_conversation_for_user(
        db, conversation_id=conversation_id, user=current_user
    )
    stream_iter = chat_service.stream_chat_message(
        db,
        conversation=conv,
        user=current_user,
        payload=payload,
        runtime=runtime,
        rag_service=rag_service,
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
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=exc.message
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
                "error_message": "Unexpected error during AI chat stream.",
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
