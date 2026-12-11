"""Authenticated GitHub Intelligence Milestone 1 API routes."""

from __future__ import annotations

import logging
import uuid
from typing import NoReturn

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.core.database import get_db
from app.github.client import redact_github_secrets
from app.github.exceptions import GitHubError, GitHubOAuthStateError, GitHubRateLimitError
from app.github.schemas import (
    GitHubConnectionResponse,
    GitHubOAuthStartResponse,
    GitHubRemoteRepositoryListResponse,
    GitHubRepositoryListResponse,
    GitHubRepositoryResponse,
    GitHubRepositorySelectRequest,
)
from app.github.service import GitHubIntegrationService
from app.models.user import User

logger = logging.getLogger("raiha.api.github")

router = APIRouter(prefix="/github", tags=["github"])


def get_github_service() -> GitHubIntegrationService:
    """Dependency provider for GitHubIntegrationService (overrideable in tests)."""
    return GitHubIntegrationService()


def _raise_http_for_github_error(exc: GitHubError) -> NoReturn:
    headers: dict[str, str] | None = None
    if isinstance(exc, GitHubRateLimitError) and exc.retry_after_seconds is not None:
        headers = {"Retry-After": str(exc.retry_after_seconds)}
    raise HTTPException(
        status_code=exc.status_code,
        detail=redact_github_secrets(exc.message),
        headers=headers,
    ) from exc


@router.post(
    "/oauth/start",
    response_model=GitHubOAuthStartResponse,
    summary="Start GitHub App PKCE user authorization",
)
def start_github_oauth(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    service: GitHubIntegrationService = Depends(get_github_service),
) -> GitHubOAuthStartResponse:
    try:
        return service.oauth_start(db, current_user)
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.get(
    "/oauth/callback",
    status_code=status.HTTP_302_FOUND,
    summary="GitHub App OAuth callback",
)
async def github_oauth_callback(
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    installation_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    service: GitHubIntegrationService = Depends(get_github_service),
) -> RedirectResponse:
    try:
        await service.oauth_callback(
            db,
            code=code,
            state=state,
            error=error,
            installation_id=installation_id,
        )
        redirect_url = service.build_trusted_frontend_redirect_url(
            status_value="connected"
        )
        return RedirectResponse(url=redirect_url, status_code=status.HTTP_302_FOUND)
    except GitHubOAuthStateError as exc:
        logger.warning(
            "GitHub OAuth callback failed state/authorization check: %s",
            redact_github_secrets(exc.reason),
        )
        try:
            redirect_url = service.build_trusted_frontend_redirect_url(
                status_value="error",
                reason=exc.reason,
            )
            return RedirectResponse(url=redirect_url, status_code=status.HTTP_302_FOUND)
        except GitHubError as redirect_exc:
            _raise_http_for_github_error(redirect_exc)
    except GitHubError as exc:
        if exc.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            _raise_http_for_github_error(exc)
        logger.warning(
            "GitHub OAuth callback failed upstream/processing check: %s",
            redact_github_secrets(exc.code),
        )
        try:
            redirect_url = service.build_trusted_frontend_redirect_url(
                status_value="error",
                reason=exc.code,
            )
            return RedirectResponse(url=redirect_url, status_code=status.HTTP_302_FOUND)
        except GitHubError as redirect_exc:
            _raise_http_for_github_error(redirect_exc)


@router.get(
    "/connection",
    response_model=GitHubConnectionResponse,
    summary="Get current user's GitHub App connection status",
)
def get_github_connection(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    service: GitHubIntegrationService = Depends(get_github_service),
) -> GitHubConnectionResponse:
    try:
        return service.get_connection_status(db, current_user)
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.delete(
    "/connection",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Disconnect GitHub and purge stored tokens",
)
async def disconnect_github(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    service: GitHubIntegrationService = Depends(get_github_service),
) -> None:
    try:
        await service.disconnect(db, current_user)
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.get(
    "/remote-repositories",
    response_model=GitHubRemoteRepositoryListResponse,
    summary="List authorized GitHub App installation repositories",
)
async def list_remote_github_repositories(
    page: int = Query(default=1, ge=1, le=50),
    per_page: int = Query(default=30, ge=1, le=100),
    search: str | None = Query(default=None, max_length=120),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    service: GitHubIntegrationService = Depends(get_github_service),
) -> GitHubRemoteRepositoryListResponse:
    try:
        return await service.list_remote_repositories(
            db,
            current_user,
            page=page,
            per_page=per_page,
            search=search,
        )
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.post(
    "/repositories",
    response_model=GitHubRepositoryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Verify access and register a GitHub repository in RAIHA",
)
async def select_github_repository(
    payload: GitHubRepositorySelectRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    service: GitHubIntegrationService = Depends(get_github_service),
) -> GitHubRepositoryResponse:
    try:
        return await service.register_repository(
            db,
            current_user,
            full_name=payload.full_name,
        )
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.get(
    "/repositories",
    response_model=GitHubRepositoryListResponse,
    summary="List user's registered GitHub repositories",
)
def list_registered_github_repositories(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    service: GitHubIntegrationService = Depends(get_github_service),
) -> GitHubRepositoryListResponse:
    try:
        return service.list_repositories(db, current_user)
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.delete(
    "/repositories/{repo_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a registered GitHub repository",
)
def remove_registered_github_repository(
    repo_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    service: GitHubIntegrationService = Depends(get_github_service),
) -> None:
    try:
        service.delete_repository(db, current_user, repo_id=repo_id)
    except GitHubError as exc:
        _raise_http_for_github_error(exc)
