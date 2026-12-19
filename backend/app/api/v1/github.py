"""Authenticated GitHub Intelligence Milestone 1 API routes."""

from __future__ import annotations

import logging
import uuid
from functools import lru_cache
from typing import Literal, NoReturn

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.core.config import get_settings
from app.core.database import get_db
from app.github.classification_service import RepositoryClassificationService
from app.github.client import redact_github_secrets
from app.github.dependency_service import RepositoryDependencyService
from app.github.vulnerability_service import RepositoryVulnerabilityService
from app.github.exceptions import (
    GitHubError,
    GitHubOAuthStateError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubResourceNotFoundError,
    GitHubSnapshotChangedError,
)
from app.github.job_manager import GitHubSyncJobManager
from app.github.read_service import (
    GitHubRepositoryReadService,
    InMemoryGitHubContentRateLimiter,
)
from app.github.schemas import (
    GitHubClassifyTriggerRequest,
    GitHubConnectionResponse,
    GitHubDependencyAnalyzeTriggerRequest,
    GitHubDependencySummaryResponse,
    GitHubOAuthStartResponse,
    GitHubRemoteRepositoryListResponse,
    GitHubRepositoryClassificationResponse,
    GitHubRepositoryDependencyDetailResponse,
    GitHubRepositoryDependencyGraphResponse,
    GitHubRepositoryDependencyListResponse,
    GitHubRepositoryDetailResponse,
    GitHubRepositoryFileContentResponse,
    GitHubRepositoryFileDetailResponse,
    GitHubRepositoryFileListResponse,
    GitHubRepositoryListResponse,
    GitHubRepositoryResponse,
    GitHubRepositorySelectRequest,
    GitHubRepositorySyncHistoryItem,
    GitHubRepositorySyncStatusResponse,
    GitHubRepositoryTreeResponse,
    GitHubSyncHistoryListResponse,
    GitHubSyncJobResponse,
    GitHubSyncTriggerRequest,
    GitHubVulnerabilityListResponse,
    GitHubVulnerabilityScanTriggerRequest,
    GitHubVulnerabilitySummaryResponse,
)
from app.github.service import GitHubIntegrationService
from app.models.github import GitHubRepository, GitHubRepositorySync
from app.models.user import User
from app.services.storage_service import LocalStorageBackend

logger = logging.getLogger("raiha.api.github")

router = APIRouter(prefix="/github", tags=["github"])


def get_github_service() -> GitHubIntegrationService:
    """Dependency provider for GitHubIntegrationService (overrideable in tests)."""
    return GitHubIntegrationService()


def get_github_sync_job_manager() -> GitHubSyncJobManager:
    """Dependency provider for GitHubSyncJobManager."""
    return GitHubSyncJobManager()


@lru_cache(maxsize=8)
def _cached_content_rate_limiter(
    max_requests: int, window_seconds: int
) -> InMemoryGitHubContentRateLimiter:
    return InMemoryGitHubContentRateLimiter(
        max_requests=max_requests,
        window_seconds=window_seconds,
    )


def get_github_content_rate_limiter() -> InMemoryGitHubContentRateLimiter:
    """Dependency provider for per-user sanitized file content rate limiting."""
    settings = get_settings()
    return _cached_content_rate_limiter(
        settings.github_content_rate_limit_requests,
        settings.github_content_rate_limit_window_seconds,
    )


def get_github_storage() -> LocalStorageBackend:
    """Dependency provider for verified local repository storage reads."""
    return LocalStorageBackend(get_settings().resolved_storage_path)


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
    headers: dict[str, str] = {"X-GitHub-Error-Code": exc.code}
    if isinstance(exc, GitHubRateLimitError) and exc.retry_after_seconds is not None:
        headers["Retry-After"] = str(exc.retry_after_seconds)
    if (
        isinstance(exc, GitHubSnapshotChangedError)
        and exc.active_sync_id is not None
    ):
        headers["X-GitHub-Active-Sync-Id"] = str(exc.active_sync_id)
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


@router.get(
    "/repositories/{repo_id}/files",
    response_model=GitHubRepositoryFileListResponse,
    summary="List snapshot-pinned sanitized repository files and classification metadata",
)
def list_repository_files(
    repo_id: uuid.UUID,
    sync_id: uuid.UUID | None = Query(default=None),
    dir_path: str | None = Query(default=None),
    search: str | None = Query(default=None),
    language: str | None = Query(default=None),
    category: str | None = Query(default=None),
    is_generated: bool | None = Query(default=None),
    is_test: bool | None = Query(default=None),
    retrieval_status: str | None = Query(default=None),
    sort_by: Literal[
        "path", "size_bytes", "sanitized_size_bytes", "language", "category"
    ] = Query(default="path"),
    sort_order: Literal["asc", "desc"] = Query(default="asc"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> GitHubRepositoryFileListResponse:
    try:
        return GitHubRepositoryReadService.list_files(
            db,
            owner_id=current_user.id,
            repo_id=repo_id,
            sync_id=sync_id,
            dir_path=dir_path,
            search=search,
            language=language,
            category=category,
            is_generated=is_generated,
            is_test=is_test,
            retrieval_status=retrieval_status,
            sort_by=sort_by,
            sort_order=sort_order,
            limit=limit,
            offset=offset,
        )
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.get(
    "/repositories/{repo_id}/tree",
    response_model=GitHubRepositoryTreeResponse,
    summary="Browse immediate directory children and rolled-up counts from active source snapshot",
)
def get_repository_tree(
    repo_id: uuid.UUID,
    sync_id: uuid.UUID | None = Query(default=None),
    dir_path: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> GitHubRepositoryTreeResponse:
    try:
        return GitHubRepositoryReadService.get_tree(
            db,
            owner_id=current_user.id,
            repo_id=repo_id,
            sync_id=sync_id,
            dir_path=dir_path,
        )
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.get(
    "/repositories/{repo_id}/files/{file_id}",
    response_model=GitHubRepositoryFileDetailResponse,
    summary="Get safe snapshot-pinned file metadata, classification, and bounded redaction findings",
)
def get_repository_file_detail(
    repo_id: uuid.UUID,
    file_id: uuid.UUID,
    sync_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> GitHubRepositoryFileDetailResponse:
    try:
        return GitHubRepositoryReadService.get_file_detail(
            db,
            owner_id=current_user.id,
            repo_id=repo_id,
            file_id=file_id,
            sync_id=sync_id,
        )
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.get(
    "/repositories/{repo_id}/files/{file_id}/content",
    response_model=GitHubRepositoryFileContentResponse,
    summary="Read snapshot-pinned, SHA-256 verified, strictly UTF-8 decoded sanitized file content",
)
def get_repository_file_content(
    repo_id: uuid.UUID,
    file_id: uuid.UUID,
    response: Response,
    sync_id: uuid.UUID | None = Query(default=None),
    max_bytes: int | None = Query(default=None, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    rate_limiter: InMemoryGitHubContentRateLimiter = Depends(
        get_github_content_rate_limiter
    ),
    storage: LocalStorageBackend = Depends(get_github_storage),
) -> GitHubRepositoryFileContentResponse:
    try:
        rate_limiter.check(current_user.id)
        settings = get_settings()
        result = GitHubRepositoryReadService.get_file_content(
            db,
            owner_id=current_user.id,
            repo_id=repo_id,
            file_id=file_id,
            storage=storage,
            content_cap_bytes=settings.github_file_content_max_bytes,
            sync_id=sync_id,
            max_bytes=max_bytes,
        )
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Pragma"] = "no-cache"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return result
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.post(
    "/repositories/{repo_id}/dependencies/analyze",
    response_model=GitHubSyncJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Enqueue a snapshot-pinned Stage 3C dependency analysis job",
)
def trigger_repository_dependency_analysis(
    repo_id: uuid.UUID,
    payload: GitHubDependencyAnalyzeTriggerRequest = Body(
        default_factory=GitHubDependencyAnalyzeTriggerRequest
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    manager: GitHubSyncJobManager = Depends(get_github_sync_job_manager),
) -> GitHubSyncJobResponse:
    try:
        repo = _get_owned_repository(db, current_user, repo_id)
        job = manager.enqueue_dependency_analysis_job(
            db,
            repository=repo,
            owner_id=current_user.id,
            force=payload.force,
        )
        return GitHubSyncJobResponse.model_validate(job)
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.get(
    "/repositories/{repo_id}/dependencies/summary",
    response_model=GitHubDependencySummaryResponse,
    summary="Get snapshot-pinned Stage 3C dependency intelligence summary",
)
def get_repository_dependency_summary(
    repo_id: uuid.UUID,
    sync_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> GitHubDependencySummaryResponse:
    try:
        return RepositoryDependencyService.get_summary(
            db,
            owner_id=current_user.id,
            repo_id=repo_id,
            sync_id=sync_id,
        )
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.get(
    "/repositories/{repo_id}/dependencies/graph",
    response_model=GitHubRepositoryDependencyGraphResponse,
    summary="Get bounded snapshot-pinned dependency relationship graph",
)
def get_repository_dependency_graph(
    repo_id: uuid.UUID,
    sync_id: uuid.UUID | None = Query(default=None),
    ecosystem: str | None = Query(default=None),
    max_nodes: int | None = Query(default=None, ge=1, le=2000),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> GitHubRepositoryDependencyGraphResponse:
    try:
        return RepositoryDependencyService.get_dependency_graph(
            db,
            owner_id=current_user.id,
            repo_id=repo_id,
            sync_id=sync_id,
            ecosystem=ecosystem,
            max_nodes=max_nodes,
        )
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.get(
    "/repositories/{repo_id}/dependencies",
    response_model=GitHubRepositoryDependencyListResponse,
    summary="List snapshot-pinned normalized dependencies with filters and pagination",
)
def list_repository_dependencies(
    repo_id: uuid.UUID,
    sync_id: uuid.UUID | None = Query(default=None),
    ecosystem: str | None = Query(default=None),
    depth: str | None = Query(default=None),
    scope: str | None = Query(default=None),
    version_source: str | None = Query(default=None),
    search: str | None = Query(default=None),
    sort_by: Literal[
        "package_name",
        "ecosystem",
        "resolved_version",
        "dependency_depth",
        "dependency_scope",
    ] = Query(default="package_name"),
    sort_order: Literal["asc", "desc"] = Query(default="asc"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> GitHubRepositoryDependencyListResponse:
    try:
        return RepositoryDependencyService.list_dependencies(
            db,
            owner_id=current_user.id,
            repo_id=repo_id,
            sync_id=sync_id,
            ecosystem=ecosystem,
            depth=depth,
            scope=scope,
            version_source=version_source,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order,
            limit=limit,
            offset=offset,
        )
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.get(
    "/repositories/{repo_id}/dependencies/{dep_id}",
    response_model=GitHubRepositoryDependencyDetailResponse,
    summary="Get snapshot-pinned dependency provenance and direct parent/child relationships",
)
def get_repository_dependency_detail(
    repo_id: uuid.UUID,
    dep_id: uuid.UUID,
    sync_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> GitHubRepositoryDependencyDetailResponse:
    try:
        return RepositoryDependencyService.get_dependency_detail(
            db,
            owner_id=current_user.id,
            repo_id=repo_id,
            dep_id=dep_id,
            sync_id=sync_id,
        )
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.post(
    "/repositories/{repo_id}/vulnerabilities/scan",
    response_model=GitHubSyncJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Enqueue a snapshot-pinned Stage 3D OSV vulnerability scan job",
)
def trigger_repository_vulnerability_scan(
    repo_id: uuid.UUID,
    payload: GitHubVulnerabilityScanTriggerRequest = Body(
        default_factory=GitHubVulnerabilityScanTriggerRequest
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    manager: GitHubSyncJobManager = Depends(get_github_sync_job_manager),
) -> GitHubSyncJobResponse:
    try:
        repo = _get_owned_repository(db, current_user, repo_id)
        job = manager.enqueue_vulnerability_scan_job(
            db,
            repository=repo,
            owner_id=current_user.id,
            force=payload.force,
            force_refresh=payload.force_refresh,
        )
        return GitHubSyncJobResponse.model_validate(job)
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.get(
    "/repositories/{repo_id}/vulnerabilities/summary",
    response_model=GitHubVulnerabilitySummaryResponse,
    summary="Get snapshot-pinned Stage 3D vulnerability severity & scan summary",
)
def get_repository_vulnerability_summary(
    repo_id: uuid.UUID,
    sync_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> GitHubVulnerabilitySummaryResponse:
    try:
        return RepositoryVulnerabilityService.get_summary(
            db,
            owner_id=current_user.id,
            repo_id=repo_id,
            sync_id=sync_id,
        )
    except GitHubError as exc:
        _raise_http_for_github_error(exc)


@router.get(
    "/repositories/{repo_id}/vulnerabilities",
    response_model=GitHubVulnerabilityListResponse,
    summary="List snapshot-pinned vulnerability findings with severity, ecosystem, package, and ID filters",
)
def list_repository_vulnerabilities(
    repo_id: uuid.UUID,
    sync_id: uuid.UUID | None = Query(default=None),
    severity: str | None = Query(default=None),
    ecosystem: str | None = Query(default=None),
    package: str | None = Query(default=None),
    vuln_id: str | None = Query(default=None),
    dependency_id: uuid.UUID | None = Query(default=None),
    sort_by: Literal[
        "severity",
        "cvss_score",
        "package_name",
        "ecosystem",
        "osv_id",
    ] = Query(default="severity"),
    sort_order: Literal["asc", "desc"] = Query(default="asc"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> GitHubVulnerabilityListResponse:
    try:
        return RepositoryVulnerabilityService.list_vulnerabilities(
            db,
            owner_id=current_user.id,
            repo_id=repo_id,
            sync_id=sync_id,
            severity=severity,
            ecosystem=ecosystem,
            package=package,
            vuln_id=vuln_id,
            dependency_id=dependency_id,
            sort_by=sort_by,
            sort_order=sort_order,
            limit=limit,
            offset=offset,
        )
    except GitHubError as exc:
        _raise_http_for_github_error(exc)
