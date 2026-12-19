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
        "dependency_analysis",
        "full_pipeline",
    ] = "source_retrieval"


class GitHubClassifyTriggerRequest(BaseModel):
    force: bool = False


class GitHubDependencyAnalyzeTriggerRequest(BaseModel):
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


class GitHubRedactionFindingPublicItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str
    line: int
    confidence: str


class GitHubFileClassificationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    classification_status: str
    language: str | None = None
    category: str
    is_test: bool = False
    is_config: bool = False
    is_infrastructure: bool = False
    is_documentation: bool = False
    is_build: bool = False
    is_manifest: bool = False
    is_generated: bool = False
    detection_method: str
    confidence: str


class GitHubRepositoryFileItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    path: str
    git_mode: str
    blob_sha: str | None = None
    size_bytes: int
    sanitized_size_bytes: int | None = None
    is_binary: bool
    is_symlink: bool
    is_submodule: bool
    encoding: str | None = None
    retrieval_status: str
    redaction_status: str
    skip_reason: str | None = None
    error_code: str | None = None
    redactions_count: int
    classification: GitHubFileClassificationSummary | None = None


class GitHubRepositoryFileListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: uuid.UUID
    has_source_snapshot: bool
    sync_id: uuid.UUID | None = None
    commit_sha: str | None = None
    branch: str | None = None
    sync_scope: str | None = None
    classification_run_id: uuid.UUID | None = None
    classifier_version: str | None = None
    total: int
    limit: int
    offset: int
    items: list[GitHubRepositoryFileItemResponse] = Field(default_factory=list)


class GitHubTreeDirectoryItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    path: str
    files_count: int
    total_size_bytes: int
    retrieved_files_count: int
    redacted_files_count: int


class GitHubTreeFileItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    name: str
    path: str
    git_mode: str
    blob_sha: str | None = None
    size_bytes: int
    sanitized_size_bytes: int | None = None
    is_binary: bool
    is_symlink: bool
    is_submodule: bool
    retrieval_status: str
    redaction_status: str
    skip_reason: str | None = None
    error_code: str | None = None
    redactions_count: int
    classification: GitHubFileClassificationSummary | None = None


class GitHubRepositoryTreeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: uuid.UUID
    has_source_snapshot: bool
    sync_id: uuid.UUID | None = None
    commit_sha: str | None = None
    branch: str | None = None
    sync_scope: str | None = None
    classification_run_id: uuid.UUID | None = None
    classifier_version: str | None = None
    dir_path: str
    total_entries: int
    directories: list[GitHubTreeDirectoryItem] = Field(default_factory=list)
    files: list[GitHubTreeFileItem] = Field(default_factory=list)


class GitHubRepositoryFileDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: uuid.UUID
    sync_id: uuid.UUID
    commit_sha: str
    branch: str | None = None
    classification_run_id: uuid.UUID | None = None
    classifier_version: str | None = None
    id: uuid.UUID
    path: str
    git_mode: str
    blob_sha: str | None = None
    size_bytes: int
    sanitized_size_bytes: int | None = None
    sanitized_sha256: str | None = None
    is_binary: bool
    is_symlink: bool
    is_submodule: bool
    encoding: str | None = None
    retrieval_status: str
    redaction_status: str
    skip_reason: str | None = None
    error_code: str | None = None
    has_sanitized_content: bool
    redactions_count: int
    redaction_findings: list[GitHubRedactionFindingPublicItem] = Field(
        default_factory=list
    )
    redaction_findings_truncated: bool = False
    classification: GitHubFileClassificationSummary | None = None
    processed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class GitHubRepositoryFileContentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: uuid.UUID
    sync_id: uuid.UUID
    commit_sha: str
    file_id: uuid.UUID
    path: str
    encoding: str | None = None
    size_bytes: int
    sanitized_size_bytes: int | None = None
    sanitized_sha256: str | None = None
    redaction_status: str
    redactions_count: int
    language: str | None = None
    category: str | None = None
    content: str
    returned_bytes: int
    truncated: bool


class GitHubDependencySummaryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    analyzed: bool
    has_source_snapshot: bool
    repository_id: uuid.UUID
    sync_id: uuid.UUID | None = None
    commit_sha: str | None = None
    branch: str | None = None
    dependency_run_id: uuid.UUID | None = None
    analyzer_version: str | None = None
    status: str = "not_analyzed"
    has_lockfile_coverage: bool = False
    manifests_discovered_count: int = 0
    manifests_parsed_count: int = 0
    lockfiles_parsed_count: int = 0
    total_dependencies_count: int = 0
    direct_dependencies_count: int = 0
    transitive_dependencies_count: int = 0
    unknown_depth_dependencies_count: int = 0
    runtime_dependencies_count: int = 0
    dev_dependencies_count: int = 0
    resolved_dependencies_count: int = 0
    unresolved_dependencies_count: int = 0
    edges_count: int = 0
    ecosystems_detected: list[str] = Field(default_factory=list)
    ecosystem_breakdown: dict[str, int] = Field(default_factory=dict)
    partial_reasons: list[str] = Field(default_factory=list)
    analyzed_at: datetime | None = None


class GitHubRepositoryDependencyItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    ecosystem: str
    package_name: str
    normalized_name: str
    declared_requirement: str | None = None
    resolved_version: str | None = None
    version_source: str
    dependency_depth: str
    dependency_scope: str
    relationship_source: str
    manifest_file_id: uuid.UUID | None = None
    lockfile_file_id: uuid.UUID | None = None
    manifest_path: str | None = None
    lockfile_path: str | None = None
    extra_metadata: dict[str, Any] = Field(default_factory=dict)


class GitHubRepositoryDependencyListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: uuid.UUID
    has_source_snapshot: bool
    analyzed: bool
    sync_id: uuid.UUID | None = None
    commit_sha: str | None = None
    branch: str | None = None
    dependency_run_id: uuid.UUID | None = None
    analyzer_version: str | None = None
    total: int
    limit: int
    offset: int
    items: list[GitHubRepositoryDependencyItemResponse] = Field(default_factory=list)


class GitHubDependencyRelatedItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    ecosystem: str
    package_name: str
    normalized_name: str
    resolved_version: str | None = None
    dependency_depth: str
    dependency_scope: str
    relationship_type: str


class GitHubRepositoryDependencyDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: uuid.UUID
    sync_id: uuid.UUID
    commit_sha: str
    branch: str | None = None
    dependency_run_id: uuid.UUID
    analyzer_version: str
    id: uuid.UUID
    ecosystem: str
    package_name: str
    normalized_name: str
    declared_requirement: str | None = None
    resolved_version: str | None = None
    version_source: str
    dependency_depth: str
    dependency_scope: str
    relationship_source: str
    manifest_file_id: uuid.UUID | None = None
    lockfile_file_id: uuid.UUID | None = None
    manifest_path: str | None = None
    lockfile_path: str | None = None
    extra_metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    parents: list[GitHubDependencyRelatedItem] = Field(default_factory=list)
    children: list[GitHubDependencyRelatedItem] = Field(default_factory=list)


class GitHubDependencyEdgeItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parent_dependency_id: uuid.UUID
    child_dependency_id: uuid.UUID
    relationship_type: str


class GitHubRepositoryDependencyGraphResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: uuid.UUID
    has_source_snapshot: bool
    analyzed: bool
    sync_id: uuid.UUID | None = None
    commit_sha: str | None = None
    branch: str | None = None
    dependency_run_id: uuid.UUID | None = None
    analyzer_version: str | None = None
    total_nodes_in_run: int = 0
    total_edges_in_run: int = 0
    returned_nodes: int = 0
    returned_edges: int = 0
    truncated: bool = False
    nodes: list[GitHubRepositoryDependencyItemResponse] = Field(default_factory=list)
    edges: list[GitHubDependencyEdgeItem] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Stage 3D: OSV Vulnerability Intelligence Schemas
# ---------------------------------------------------------------------------


class GitHubVulnerabilityScanTriggerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    force: bool = False
    force_refresh: bool = False


class GitHubVulnerabilityReferenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str
    url: str


class GitHubVulnerabilityScanMeta(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: str
    scanner_version: str
    force_refresh: bool = False
    is_active: bool = False
    error_code: str | None = None
    error_message: str | None = None
    total_dependencies_count: int = 0
    eligible_exact_dependencies_count: int = 0
    skipped_dependencies_count: int = 0
    total_findings_count: int = 0
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime


class GitHubVulnerabilityFindingItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    scan_id: uuid.UUID
    dependency_id: uuid.UUID
    dependency_run_id: uuid.UUID
    sync_id: uuid.UUID
    commit_sha: str
    ecosystem: str
    package_name: str
    normalized_name: str
    resolved_version: str
    version_source: str
    dependency_depth: str | None = None
    dependency_scope: str | None = None
    manifest_path: str | None = None
    lockfile_path: str | None = None
    osv_id: str
    aliases: list[str] = Field(default_factory=list)
    cve_ids: list[str] = Field(default_factory=list)
    ghsa_ids: list[str] = Field(default_factory=list)
    severity: str
    cvss_score: float | None = None
    cvss_vector: str | None = None
    cvss_type: str | None = None
    summary: str | None = None
    details: str | None = None
    affected_ranges: list[dict[str, Any]] = Field(default_factory=list)
    fixed_versions: list[str] = Field(default_factory=list)
    references: list[GitHubVulnerabilityReferenceItem] = Field(default_factory=list)
    published_at: datetime | None = None
    modified_at: datetime | None = None
    created_at: datetime


class GitHubVulnerabilityListResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: uuid.UUID
    has_source_snapshot: bool
    has_dependency_run: bool
    scanned: bool
    sync_id: uuid.UUID | None = None
    dependency_run_id: uuid.UUID | None = None
    commit_sha: str | None = None
    scan_id: uuid.UUID | None = None
    scan_status: str | None = None
    scanner_version: str | None = None
    scan_started_at: datetime | None = None
    scan_completed_at: datetime | None = None
    latest_scan: GitHubVulnerabilityScanMeta | None = None
    total: int
    limit: int
    offset: int
    items: list[GitHubVulnerabilityFindingItemResponse] = Field(default_factory=list)


class GitHubVulnerabilitySeverityCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    critical: int = 0
    high: int = 0
    medium: int = 0
    low: int = 0
    unknown: int = 0


class GitHubVulnerabilitySummaryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository_id: uuid.UUID
    has_source_snapshot: bool
    has_dependency_run: bool
    scanned: bool
    sync_id: uuid.UUID | None = None
    dependency_run_id: uuid.UUID | None = None
    commit_sha: str | None = None
    scan_id: uuid.UUID | None = None
    scan_status: str | None = None
    scanner_version: str | None = None
    scan_started_at: datetime | None = None
    scan_completed_at: datetime | None = None
    latest_scan: GitHubVulnerabilityScanMeta | None = None
    total_dependencies_count: int = 0
    eligible_exact_dependencies_count: int = 0
    unique_package_versions_count: int = 0
    scanned_package_versions_count: int = 0
    skipped_dependencies_count: int = 0
    cache_hits_count: int = 0
    osv_queries_executed_count: int = 0
    total_findings_count: int = 0
    severity_counts: GitHubVulnerabilitySeverityCounts = Field(
        default_factory=GitHubVulnerabilitySeverityCounts
    )
    skip_reason_counts: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
