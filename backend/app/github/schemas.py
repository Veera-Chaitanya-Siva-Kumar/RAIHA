"""Pydantic v2 schemas for RAIHA GitHub Intelligence Milestone 1 (never expose tokens)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class GitHubOAuthStartResponse(BaseModel):
    authorize_url: str
    expires_at: datetime
    auth_provider: str = "github_app"


class GitHubConnectionResponse(BaseModel):
    connected: bool
    github_username: str | None = None
    github_user_id: int | None = None
    avatar_url: str | None = None
    auth_provider: str | None = None
    installation_id: int | None = None
    permissions: dict[str, Any] = Field(default_factory=dict)
    connected_at: datetime | None = None
    token_expires_at: datetime | None = None
    reconnect_required: bool = False
    app_install_url: str | None = None


class GitHubRemoteRepositoryItem(BaseModel):
    github_repo_id: int
    full_name: str
    owner_login: str
    name: str
    description: str | None = None
    html_url: str
    default_branch: str
    is_private: bool
    primary_language: str | None = None
    visibility: str
    already_imported: bool = False


class GitHubRemoteRepositoryListResponse(BaseModel):
    items: list[GitHubRemoteRepositoryItem]
    page: int
    per_page: int
    total: int
    has_next: bool
    installation_count: int = 0


class GitHubRepositorySelectRequest(BaseModel):
    full_name: str = Field(..., min_length=3, max_length=255)

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, value: str) -> str:
        cleaned = value.strip()
        if "/" not in cleaned:
            raise ValueError("Repository full_name must be in 'owner/repo' format.")
        parts = cleaned.split("/")
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise ValueError("Repository full_name must contain valid owner and repo name.")
        for segment in parts:
            if segment in (".", "..") or any(ch.isspace() for ch in segment):
                raise ValueError("Invalid repository path segment.")
            if not all(c.isalnum() or c in "._-" for c in segment):
                raise ValueError("Repository owner and name contain unsupported characters.")
        return cleaned


class GitHubRepositoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    github_repo_id: int
    full_name: str
    owner_login: str
    name: str
    description: str | None = None
    html_url: str
    default_branch: str
    is_private: bool
    primary_language: str | None = None
    visibility: str
    is_accessible: bool
    sync_status: str = "not_synced"
    intelligence_level: str = "none"
    last_synced_at: datetime | None = None
    last_synced_commit_sha: str | None = None
    last_sync_error_code: str | None = None
    created_at: datetime
    updated_at: datetime


class GitHubRepositoryDetailResponse(GitHubRepositoryResponse):
    active_sync_id: uuid.UUID | None = None
    last_synced_tree_sha: str | None = None
    sync_summary: dict[str, Any] = Field(default_factory=dict)


class GitHubRepositoryListResponse(BaseModel):
    items: list[GitHubRepositoryResponse]
    total: int


class GitHubSyncTriggerRequest(BaseModel):
    mode: Literal["auto", "incremental", "force_full"] = "auto"
    scope: Literal[
        "source_retrieval",
        "tree_discovery",
        "source_classification",
        "full_pipeline",
    ] = "source_retrieval"


class GitHubClassifyTriggerRequest(BaseModel):
    force: bool = False


class GitHubSyncJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    repository_id: uuid.UUID
    job_scope: str
    sync_mode: str
    status: str
    cancel_requested: bool
    attempt_count: int
    max_attempts: int
    progress_phase: str | None = None
    progress_total: int = 0
    progress_completed: int = 0
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None


class GitHubRepositorySyncStatusResponse(BaseModel):
    repository_id: uuid.UUID
    active_sync_id: uuid.UUID | None = None
    sync_status: str
    intelligence_level: str
    is_accessible: bool
    last_synced_at: datetime | None = None
    last_synced_commit_sha: str | None = None
    last_synced_tree_sha: str | None = None
    last_sync_error_code: str | None = None
    sync_summary: dict[str, Any] = Field(default_factory=dict)
    active_job: GitHubSyncJobResponse | None = None
    latest_job: GitHubSyncJobResponse | None = None


class GitHubRepositorySyncHistoryItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    repository_id: uuid.UUID
    job_id: uuid.UUID | None = None
    branch: str
    commit_sha: str | None = None
    previous_commit_sha: str | None = None
    tree_sha: str | None = None
    sync_mode: str
    sync_scope: str
    files_indexed: bool
    status: str
    tree_truncated: bool
    truncation_strategy: str | None = None
    files_discovered: int
    directories_discovered: int
    symlinks_detected: int
    submodules_detected: int
    excluded_entries_count: int
    files_retrieved: int = 0
    files_skipped: int = 0
    files_failed: int = 0
    files_quarantined: int = 0
    secrets_redacted_total: int = 0
    sanitized_bytes_persisted: int = 0
    partial_reasons: list[str] = Field(default_factory=list)
    sync_summary: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime


class GitHubSyncHistoryListResponse(BaseModel):
    items: list[GitHubRepositorySyncHistoryItem]
    total: int


class GitHubLanguageBreakdownItem(BaseModel):
    language: str
    files_count: int
    bytes: int
    percentage: float


class GitHubTechSignalItem(BaseModel):
    name: str
    category: str
    confidence: str
    evidence_count: int


class GitHubRepositoryClassificationResponse(BaseModel):
    classified: bool
    repository_id: uuid.UUID
    sync_id: uuid.UUID | None = None
    commit_sha: str | None = None
    classifier_version: str | None = None
    status: str = "not_classified"
    primary_language: str | None = None
    byte_metric_basis: str = "sanitized_utf8_bytes"
    sanitized_bytes_classified: int = 0
    language_breakdown: list[GitHubLanguageBreakdownItem] = Field(default_factory=list)
    category_breakdown: dict[str, int] = Field(default_factory=dict)
    detected_frameworks: list[GitHubTechSignalItem] = Field(default_factory=list)
    detected_runtimes: list[GitHubTechSignalItem] = Field(default_factory=list)
    detected_build_tools: list[GitHubTechSignalItem] = Field(default_factory=list)
    detected_ci_infra: list[GitHubTechSignalItem] = Field(default_factory=list)
    total_files_evaluated: int = 0
    classified_files_count: int = 0
    metadata_only_files_count: int = 0
    deliberately_skipped_count: int = 0
    blocked_or_quarantined_count: int = 0
    failed_or_unclassified_count: int = 0
    ambiguous_files_count: int = 0
    source_files_count: int = 0
    test_files_count: int = 0
    config_files_count: int = 0
    infra_files_count: int = 0
    doc_files_count: int = 0
    build_files_count: int = 0
    manifest_files_count: int = 0
    generated_files_count: int = 0
    partial_reasons: list[str] = Field(default_factory=list)
    classified_at: datetime | None = None
