"""Authenticated GitHub Intelligence Milestone 1 API routes."""

from __future__ import annotations

import logging
import uuid
from typing import NoReturn

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.core.database import get_db
from app.github.client import redact_github_secrets
from app.github.exceptions import (
    GitHubError,
    GitHubOAuthStateError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubResourceNotFoundError,
)
from app.github.classification_service import RepositoryClassificationService
from app.github.job_manager import GitHubSyncJobManager
from app.github.schemas import (
    GitHubClassifyTriggerRequest,
    GitHubConnectionResponse,
    GitHubOAuthStartResponse,
    GitHubRemoteRepositoryListResponse,
    GitHubRepositoryClassificationResponse,
    GitHubRepositoryDetailResponse,
    GitHubRepositoryListResponse,
    GitHubRepositoryResponse,
    GitHubRepositorySelectRequest,
    GitHubRepositorySyncHistoryItem,
    GitHubRepositorySyncStatusResponse,
    GitHubSyncHistoryListResponse,
    GitHubSyncJobResponse,
    GitHubSyncTriggerRequest,
)
from app.github.service import GitHubIntegrationService
from app.models.github import GitHubRepository, GitHubRepositorySync
from app.models.user import User

logger = logging.getLogger("raiha.api.github")

router = APIRouter(prefix="/github", tags=["github"])


def get_github_service() -> GitHubIntegrationService:
    """Dependency provider for GitHubIntegrationService (overrideable in tests)."""
    return GitHubIntegrationService()


def get_github_sync_job_manager() -> GitHubSyncJobManager:
    """Dependency provider for GitHubSyncJobManager."""
    return GitHubSyncJobManager()


def _get_owned_repository(
    db: Session, current_user: User, repo_id: uuid.UUID
) -> GitHubRepository:
    entity = db.get(GitHubRepository, repo_id)
    if entity is None:
        raise GitHubResourceNotFoundError("Registered repository was not found.")
    if entity.owner_id != current_user.id:
        raise GitHubPermissionError(
            "You do not have permission to access this repository."
        )
    return entity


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


@router.get(
    "/repositories/{repo_id}",
    response_model=GitHubRepositoryDetailResponse,
    summary="Get registered GitHub repository details and sync summary",
)
def get_registered_github_repository(
    repo_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> GitHubRepositoryDetailResponse:
    try:
        entity = _get_owned_repository(db, current_user, repo_id)
        return GitHubRepositoryDetailResponse.model_validate(entity)
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.post(
    "/repositories/{repo_id}/sync",
    response_model=GitHubSyncJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Enqueue a repository synchronization job (Stage 2B source retrieval default)",
)
def trigger_repository_sync(
    repo_id: uuid.UUID,
    payload: GitHubSyncTriggerRequest = Body(default_factory=GitHubSyncTriggerRequest),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    manager: GitHubSyncJobManager = Depends(get_github_sync_job_manager),
) -> GitHubSyncJobResponse:
    try:
        repo = _get_owned_repository(db, current_user, repo_id)
        job = manager.enqueue_sync_job(
            db,
            repository=repo,
            owner_id=current_user.id,
            sync_mode=payload.mode,
            job_scope=payload.scope,
        )
        return GitHubSyncJobResponse.model_validate(job)
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.post(
    "/repositories/{repo_id}/sync/cancel",
    response_model=GitHubSyncJobResponse,
    summary="Cancel a queued or running repository synchronization job",
)
def cancel_repository_sync(
    repo_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    manager: GitHubSyncJobManager = Depends(get_github_sync_job_manager),
) -> GitHubSyncJobResponse:
    try:
        repo = _get_owned_repository(db, current_user, repo_id)
        job = manager.request_cancel_job(
            db,
            repository=repo,
            owner_id=current_user.id,
        )
        return GitHubSyncJobResponse.model_validate(job)
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.get(
    "/repositories/{repo_id}/sync-status",
    response_model=GitHubRepositorySyncStatusResponse,
    summary="Get repository synchronization status and active/latest job progress",
)
def get_repository_sync_status(
    repo_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    manager: GitHubSyncJobManager = Depends(get_github_sync_job_manager),
) -> GitHubRepositorySyncStatusResponse:
    try:
        repo = _get_owned_repository(db, current_user, repo_id)
        active = manager.get_active_job_for_repository(db, repo.id)
        latest = manager.get_latest_job_for_repository(db, repo.id)
        return GitHubRepositorySyncStatusResponse(
            repository_id=repo.id,
            active_sync_id=repo.active_sync_id,
            sync_status=repo.sync_status,
            intelligence_level=repo.intelligence_level,
            is_accessible=repo.is_accessible,
            last_synced_at=repo.last_synced_at,
            last_synced_commit_sha=repo.last_synced_commit_sha,
            last_synced_tree_sha=repo.last_synced_tree_sha,
            last_sync_error_code=repo.last_sync_error_code,
            sync_summary=dict(repo.sync_summary or {}),
            active_job=(
                GitHubSyncJobResponse.model_validate(active)
                if active is not None
                else None
            ),
            latest_job=(
                GitHubSyncJobResponse.model_validate(latest)
                if latest is not None
                else None
            ),
        )
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.get(
    "/repositories/{repo_id}/sync-history",
    response_model=GitHubSyncHistoryListResponse,
    summary="Get repository synchronization checkpoint history",
)
def get_repository_sync_history(
    repo_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> GitHubSyncHistoryListResponse:
    try:
        repo = _get_owned_repository(db, current_user, repo_id)
        total = db.scalar(
            select(func.count(GitHubRepositorySync.id)).where(
                GitHubRepositorySync.repository_id == repo.id,
                GitHubRepositorySync.owner_id == current_user.id,
            )
        ) or 0
        rows = (
            db.execute(
                select(GitHubRepositorySync)
                .where(
                    GitHubRepositorySync.repository_id == repo.id,
                    GitHubRepositorySync.owner_id == current_user.id,
                )
                .order_by(GitHubRepositorySync.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )
        return GitHubSyncHistoryListResponse(
            items=[GitHubRepositorySyncHistoryItem.model_validate(r) for r in rows],
            total=int(total),
        )
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.post(
    "/repositories/{repo_id}/classify",
    response_model=GitHubSyncJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Enqueue a deterministic Stage 2C source classification job",
)
def trigger_repository_classification(
    repo_id: uuid.UUID,
    payload: GitHubClassifyTriggerRequest = Body(
        default_factory=GitHubClassifyTriggerRequest
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    manager: GitHubSyncJobManager = Depends(get_github_sync_job_manager),
) -> GitHubSyncJobResponse:
    try:
        repo = _get_owned_repository(db, current_user, repo_id)
        job = manager.enqueue_classification_job(
            db,
            repository=repo,
            owner_id=current_user.id,
            force=payload.force,
        )
        return GitHubSyncJobResponse.model_validate(job)
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.get(
    "/repositories/{repo_id}/classification",
    response_model=GitHubRepositoryClassificationResponse,
    summary="Get Stage 2C classification summary for the repository's active snapshot",
)
def get_repository_classification(
    repo_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> GitHubRepositoryClassificationResponse:
    try:
        repo = _get_owned_repository(db, current_user, repo_id)
        return RepositoryClassificationService.build_classification_response(
            db, repo=repo
        )
    except GitHubError as exc:
        _raise_http_for_github_error(exc)
