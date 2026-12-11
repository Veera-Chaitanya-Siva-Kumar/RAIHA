import asyncio
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.ai.core.capabilities import TaskProfile
from app.ai.core.exceptions import AICoreError
from app.ai.core.runtime import AIRuntime, get_ai_runtime
from app.ai.schemas.requests import AIGenerateRequest
from app.ai.schemas.responses import (
    AIGenerateResponse,
    AIHealthResponse,
    ModelListResponse,
    ProviderListResponse,
)
from app.ai.schemas.streaming import AIStreamEvent
from app.api.deps import get_current_active_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.common import ErrorResponse

router = APIRouter(prefix="/ai", tags=["AI Core"])


@router.get(
    "/providers",
    response_model=ProviderListResponse,
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
    summary="List registered LLM providers and safe capability metadata",
)
def list_providers(
    _current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
):
    items = runtime.provider_registry.list_summaries()
    return ProviderListResponse(items=items, total=len(items))


@router.get(
    "/models",
    response_model=ModelListResponse,
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
    summary="List registered models, capabilities, and configuration status",
)
def list_models(
    provider: str | None = Query(default=None),
    task_type: TaskProfile | None = Query(default=None),
    include_disabled: bool = Query(default=False),
    _current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
):
    items = runtime.model_registry.list_summaries(
        runtime.provider_registry,
        provider=provider,
        task_type=task_type,
        include_disabled=include_disabled,
    )
    return ModelListResponse(items=items, total=len(items))


@router.get(
    "/health",
    response_model=AIHealthResponse,
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
    summary="Check configuration and readiness of registered AI providers",
)
async def ai_health(
    _current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
):
    providers = runtime.provider_registry.all()
    checks = await asyncio.gather(*(p.health_check() for p in providers))
    configured_count = sum(1 for item in checks if item.configured)
    overall = "healthy" if configured_count > 0 else "degraded"
    return AIHealthResponse(
        status=overall,
        configured_providers=configured_count,
        total_providers=len(checks),
        providers=checks,
    )


@router.post(
    "/generate",
    response_model=AIGenerateResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid request or unsupported capability"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        404: {"model": ErrorResponse, "description": "Model not found"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
        502: {"model": ErrorResponse, "description": "Upstream provider authentication failure"},
        503: {"model": ErrorResponse, "description": "Provider unconfigured or unavailable"},
        504: {"model": ErrorResponse, "description": "Provider timeout"},
    },
    summary="Execute a normalized non-streaming AI generation request",
)
async def generate(
    payload: AIGenerateRequest,
    http_request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
):
    if payload.stream:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Use POST /api/v1/ai/generate/stream for SSE streaming responses.",
        )

    request_id = getattr(http_request.state, "request_id", None) or str(uuid.uuid4())
    try:
        runtime.rate_limiter.check(str(current_user.id))
        return await runtime.router.generate(
            payload,
            user_id=current_user.id,
            db=db,
            request_id=request_id,
        )
    except AICoreError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post(
    "/generate/stream",
    responses={
        200: {"description": "Server-Sent Events (SSE) normalized stream"},
        400: {"model": ErrorResponse, "description": "Invalid request or unsupported capability"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        404: {"model": ErrorResponse, "description": "Model not found"},
        429: {"model": ErrorResponse, "description": "Rate limit exceeded"},
        503: {"model": ErrorResponse, "description": "Provider unconfigured or unavailable"},
    },
    summary="Stream normalized AI generation events over Server-Sent Events (SSE)",
)
async def generate_stream(
    payload: AIGenerateRequest,
    http_request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
):
    request_id = getattr(http_request.state, "request_id", None) or str(uuid.uuid4())

    # Validate rate limit and candidate availability before starting SSE stream
    try:
        runtime.rate_limiter.check(str(current_user.id))
        runtime.router.resolve_candidates(payload, streaming=True)
    except AICoreError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    async def event_generator():
        stream_iter = runtime.router.stream(
            payload,
            user_id=current_user.id,
            db=db,
            request_id=request_id,
        )
        try:
            async for event in stream_iter:
                if await http_request.is_disconnected():
                    break
                yield event.to_sse()
        except AICoreError as exc:
            err_event = AIStreamEvent(
                event="error",
                request_id=request_id,
                provider=exc.provider,
                model=exc.model,
                error_code=exc.error_code,
                error_message=exc.message,
            )
            yield err_event.to_sse()
        except Exception:
            err_event = AIStreamEvent(
                event="error",
                request_id=request_id,
                error_code="STREAM_INTERNAL_ERROR",
                error_message="Unexpected error during AI streaming.",
            )
            yield err_event.to_sse()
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
