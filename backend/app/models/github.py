"""SQLAlchemy models for GitHub Intelligence Milestone 1 (OAuth State, Connections, Repositories)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class GitHubOAuthState(Base):
    """Single-use, expiring OAuth/PKCE authorization state bound strictly to a RAIHA user."""

    __tablename__ = "github_oauth_states"
    __table_args__ = (
        Index("ix_github_oauth_states_user_expires", "user_id", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    state_hash: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    code_verifier_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    user = relationship("User", back_populates="github_oauth_states")


class GitHubConnection(Base):
    """Encrypted per-user GitHub App authorization connection (never returns credentials)."""

    __tablename__ = "github_connections"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        index=True,
    )
    github_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    github_username: Mapped[str] = mapped_column(String(150), nullable=False)
    avatar_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    auth_provider: Mapped[str] = mapped_column(
        String(32), nullable=False, default="github_app", server_default="github_app"
    )
    encrypted_access_token: Mapped[str] = mapped_column(Text, nullable=False)
    encrypted_refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    refresh_token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    permissions_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    installation_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    reconnect_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    user = relationship("User", back_populates="github_connection")
    repositories = relationship(
        "GitHubRepository", back_populates="connection", passive_deletes=True
    )


class GitHubRepository(Base):
    """Registered GitHub repository owned by a RAIHA user with commit-scoped active snapshot pointer."""

    __tablename__ = "github_repositories"
    __table_args__ = (
        UniqueConstraint("owner_id", "github_repo_id", name="uq_github_repos_owner_repo"),
        UniqueConstraint("id", "owner_id", name="uq_github_repos_id_owner"),
        ForeignKeyConstraint(
            ["active_sync_id", "id"],
            ["github_repository_syncs.id", "github_repository_syncs.repository_id"],
            name="fk_github_repos_active_sync_same_repo",
            use_alter=True,
            ondelete="NO ACTION",
        ),
        Index("ix_github_repositories_owner_created", "owner_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    connection_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("github_connections.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    github_repo_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    owner_login: Mapped[str] = mapped_column(String(150), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    html_url: Mapped[str] = mapped_column(String(512), nullable=False)
    default_branch: Mapped[str] = mapped_column(
        String(150), nullable=False, default="main", server_default="main"
    )
    is_private: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    primary_language: Mapped[str | None] = mapped_column(String(100), nullable=True)
    visibility: Mapped[str] = mapped_column(
        String(32), nullable=False, default="public", server_default="public"
    )
    is_accessible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    sync_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="not_synced",
        server_default="not_synced",
        index=True,
    )
    intelligence_level: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="none",
        server_default="none",
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_synced_commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_synced_tree_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_sync_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sync_summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    sync_rules: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    active_sync_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    owner = relationship("User", back_populates="github_repositories")
    connection = relationship("GitHubConnection", back_populates="repositories")
    active_sync = relationship(
        "GitHubRepositorySync",
        foreign_keys=[active_sync_id],
        post_update=True,
    )
    sync_jobs = relationship(
        "GitHubSyncJob",
        back_populates="repository",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="GitHubSyncJob.created_at.desc()",
    )
    sync_history = relationship(
        "GitHubRepositorySync",
        back_populates="repository",
        foreign_keys="[GitHubRepositorySync.repository_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="GitHubRepositorySync.created_at.desc()",
    )


class GitHubSyncJob(Base):
    """Durable PostgreSQL-backed synchronization job for GitHub repositories."""

    __tablename__ = "github_sync_jobs"
    __table_args__ = (
        Index(
            "uq_github_active_sync_job",
            "repository_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'processing')"),
        ),
        Index(
            "ix_github_sync_jobs_claimable",
            "status",
            "next_retry_at",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("github_repositories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    job_scope: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="tree_discovery",
        server_default="tree_discovery",
    )
    sync_mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default="auto", server_default="auto"
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="queued", server_default="queued", index=True
    )
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default="3"
    )
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    progress_phase: Mapped[str | None] = mapped_column(String(48), nullable=True)
    progress_total: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    progress_completed: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    repository = relationship("GitHubRepository", back_populates="sync_jobs")


class GitHubRepositorySync(Base):
    """Immutable commit-scoped synchronization checkpoint & staging/active snapshot record."""

    __tablename__ = "github_repository_syncs"
    __table_args__ = (
        UniqueConstraint("id", "repository_id", name="uq_github_repo_syncs_id_repo"),
        UniqueConstraint(
            "id", "repository_id", "owner_id", name="uq_github_repo_syncs_id_repo_owner"
        ),
        ForeignKeyConstraint(
            ["repository_id", "owner_id"],
            ["github_repositories.id", "github_repositories.owner_id"],
            name="fk_github_repo_syncs_repo_owner",
            ondelete="CASCADE",
        ),
        Index(
            "uq_github_repo_staging_sync",
            "repository_id",
            unique=True,
            postgresql_where=text("status = 'staging'"),
        ),
        Index("ix_github_repo_syncs_repo_created", "repository_id", "created_at"),
        Index("ix_github_repo_syncs_owner_created", "owner_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("github_repositories.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("github_sync_jobs.id", ondelete="SET NULL"),
        unique=True,
        nullable=True,
    )
    branch: Mapped[str] = mapped_column(String(150), nullable=False)
    commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    previous_commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tree_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sync_mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default="auto", server_default="auto"
    )
    sync_scope: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="tree_discovery",
        server_default="tree_discovery",
    )
    files_indexed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    tree_truncated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    truncation_strategy: Mapped[str | None] = mapped_column(String(32), nullable=True)
    files_discovered: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    directories_discovered: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    symlinks_detected: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    submodules_detected: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    excluded_entries_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    files_retrieved: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    files_skipped: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    files_failed: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    files_quarantined: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    secrets_redacted_total: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    sanitized_bytes_persisted: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    partial_reasons: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    sync_summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    repository = relationship(
        "GitHubRepository",
        back_populates="sync_history",
        foreign_keys=[repository_id],
    )
    staged_files = relationship(
        "GitHubRepositoryFile",
        back_populates="sync_snapshot",
        foreign_keys="[GitHubRepositoryFile.sync_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    classification_runs = relationship(
        "GitHubRepositoryClassificationRun",
        back_populates="sync_snapshot",
        foreign_keys="[GitHubRepositoryClassificationRun.sync_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    dependency_runs = relationship(
        "GitHubRepositoryDependencyRun",
        back_populates="sync_snapshot",
        foreign_keys="[GitHubRepositoryDependencyRun.sync_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class GitHubRepositoryFile(Base):
    """Commit- & sync-scoped repository file record referencing ONLY verified sanitized storage."""

    __tablename__ = "github_repository_files"
    __table_args__ = (
        UniqueConstraint("sync_id", "path", name="uq_github_repo_files_sync_path"),
        UniqueConstraint(
            "id",
            "sync_id",
            "repository_id",
            "owner_id",
            name="uq_github_repo_files_id_sync_repo_owner",
        ),
        ForeignKeyConstraint(
            ["sync_id", "repository_id", "owner_id"],
            [
                "github_repository_syncs.id",
                "github_repository_syncs.repository_id",
                "github_repository_syncs.owner_id",
            ],
            name="fk_github_repo_files_sync_repo_owner",
            ondelete="CASCADE",
        ),
        Index("ix_github_repo_files_sync_status", "sync_id", "retrieval_status"),
        Index("ix_github_repo_files_repo_sync", "repository_id", "sync_id"),
        Index("ix_github_repo_files_storage_key", "sanitized_storage_key"),
        Index("ix_github_repo_files_owner_repo", "owner_id", "repository_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    sync_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    repository_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    path: Mapped[str] = mapped_column(String(1024), nullable=False)
    git_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    blob_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    size_bytes: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    sanitized_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    is_binary: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_symlink: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_submodule: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    encoding: Mapped[str | None] = mapped_column(String(32), nullable=True)
    retrieval_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", server_default="pending"
    )
    redaction_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="not_applicable", server_default="not_applicable"
    )
    skip_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sanitized_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    sanitized_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    redactions_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    redaction_findings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    sync_snapshot = relationship(
        "GitHubRepositorySync",
        back_populates="staged_files",
        foreign_keys=[sync_id],
    )


class GitHubBlobCleanupTask(Base):
    """Durable cleanup queue for obsolete or unreferenced sanitized storage artifacts."""

    __tablename__ = "github_blob_cleanup_tasks"
    __table_args__ = (
        Index(
            "ix_github_blob_cleanup_due",
            "status",
            "next_retry_at",
            "created_at",
        ),
        Index("ix_github_blob_cleanup_storage_key", "storage_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    repository_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    reason: Mapped[str] = mapped_column(String(48), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", server_default="pending"
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class GitHubRepositoryClassificationRun(Base):
    """Snapshot- & version-scoped Stage 2C classification run and repository summary."""

    __tablename__ = "github_repository_classification_runs"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "sync_id",
            "repository_id",
            "owner_id",
            name="uq_gh_class_runs_id_sync_repo_owner",
        ),
        ForeignKeyConstraint(
            ["sync_id", "repository_id", "owner_id"],
            [
                "github_repository_syncs.id",
                "github_repository_syncs.repository_id",
                "github_repository_syncs.owner_id",
            ],
            name="fk_gh_class_runs_sync_repo_owner",
            ondelete="CASCADE",
        ),
        Index(
            "uq_gh_class_active_per_sync",
            "sync_id",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
        Index(
            "uq_gh_class_staging_per_sync",
            "sync_id",
            unique=True,
            postgresql_where=text("status = 'staging'"),
        ),
        Index("ix_gh_class_runs_sync_created", "sync_id", "created_at"),
        Index("ix_gh_class_runs_repo_owner", "repository_id", "owner_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    sync_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    repository_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    classifier_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="staging", server_default="staging"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    total_files_evaluated: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    classified_files_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    metadata_only_files_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    deliberately_skipped_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    blocked_or_quarantined_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    failed_or_unclassified_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    ambiguous_files_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    source_files_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    test_files_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    config_files_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    infra_files_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    doc_files_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    build_files_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    manifest_files_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    generated_files_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    primary_language: Mapped[str | None] = mapped_column(String(64), nullable=True)
    byte_metric_basis: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="sanitized_utf8_bytes",
        server_default="sanitized_utf8_bytes",
    )
    sanitized_bytes_classified: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )

    language_breakdown: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    category_breakdown: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    detected_frameworks: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    detected_runtimes: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    detected_build_tools: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    detected_ci_infra: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    partial_reasons: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )

    sync_snapshot = relationship(
        "GitHubRepositorySync",
        back_populates="classification_runs",
        foreign_keys=[sync_id],
    )
    file_classifications = relationship(
        "GitHubRepositoryFileClassification",
        back_populates="classification_run",
        foreign_keys="[GitHubRepositoryFileClassification.classification_run_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class GitHubRepositoryFileClassification(Base):
    """Per-file Stage 2C classification strictly bound to run + file within same snapshot/repo/owner."""

    __tablename__ = "github_repository_file_classifications"
    __table_args__ = (
        ForeignKeyConstraint(
            ["classification_run_id", "sync_id", "repository_id", "owner_id"],
            [
                "github_repository_classification_runs.id",
                "github_repository_classification_runs.sync_id",
                "github_repository_classification_runs.repository_id",
                "github_repository_classification_runs.owner_id",
            ],
            name="fk_gh_file_class_run_sync_repo_owner",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["file_id", "sync_id", "repository_id", "owner_id"],
            [
                "github_repository_files.id",
                "github_repository_files.sync_id",
                "github_repository_files.repository_id",
                "github_repository_files.owner_id",
            ],
            name="fk_gh_file_class_file_sync_repo_owner",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "classification_run_id",
            "file_id",
            name="uq_gh_file_class_run_file",
        ),
        Index(
            "ix_gh_file_class_run_lang",
            "classification_run_id",
            "primary_language",
        ),
        Index(
            "ix_gh_file_class_run_cat",
            "classification_run_id",
            "file_category",
        ),
        Index(
            "ix_gh_file_class_owner_repo",
            "owner_id",
            "repository_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    classification_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    file_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    sync_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    repository_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    path: Mapped[str] = mapped_column(String(1024), nullable=False)
    classification_status: Mapped[str] = mapped_column(String(32), nullable=False)
    primary_language: Mapped[str | None] = mapped_column(String(64), nullable=True)
    file_category: Mapped[str] = mapped_column(String(32), nullable=False)

    is_test: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_config: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_infrastructure: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_documentation: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_build: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_manifest: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_generated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    detection_method: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[str] = mapped_column(String(16), nullable=False)
    classifier_version: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    classification_run = relationship(
        "GitHubRepositoryClassificationRun",
        back_populates="file_classifications",
        foreign_keys=[classification_run_id],
    )
    repository_file = relationship(
        "GitHubRepositoryFile",
        foreign_keys=[file_id],
    )


class GitHubRepositoryDependencyRun(Base):
    """Snapshot- & version-scoped Milestone 3 dependency discovery run and aggregates."""

    __tablename__ = "github_repository_dependency_runs"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "sync_id",
            "repository_id",
            "owner_id",
            name="uq_gh_dep_runs_id_sync_repo_owner",
        ),
        ForeignKeyConstraint(
            ["sync_id", "repository_id", "owner_id"],
            [
                "github_repository_syncs.id",
                "github_repository_syncs.repository_id",
                "github_repository_syncs.owner_id",
            ],
            name="fk_gh_dep_runs_sync_repo_owner",
            ondelete="CASCADE",
        ),
        Index(
            "uq_gh_dep_active_per_sync",
            "sync_id",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
        Index(
            "uq_gh_dep_staging_per_sync",
            "sync_id",
            unique=True,
            postgresql_where=text("status = 'staging'"),
        ),
        Index("ix_gh_dep_runs_sync_created", "sync_id", "created_at"),
        Index("ix_gh_dep_runs_repo_owner", "repository_id", "owner_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    sync_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    repository_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    analyzer_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="staging", server_default="staging"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    manifests_discovered_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    manifests_parsed_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    lockfiles_parsed_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    total_dependencies_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    direct_dependencies_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    transitive_dependencies_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    unknown_depth_dependencies_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    runtime_dependencies_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    dev_dependencies_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    resolved_dependencies_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    unresolved_dependencies_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    edges_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    has_lockfile_coverage: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    ecosystems_detected: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    partial_reasons: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )

    sync_snapshot = relationship(
        "GitHubRepositorySync",
        back_populates="dependency_runs",
        foreign_keys=[sync_id],
    )
    dependencies = relationship(
        "GitHubRepositoryDependency",
        back_populates="dependency_run",
        foreign_keys="[GitHubRepositoryDependency.dependency_run_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    edges = relationship(
        "GitHubRepositoryDependencyEdge",
        back_populates="dependency_run",
        foreign_keys="[GitHubRepositoryDependencyEdge.dependency_run_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class GitHubRepositoryDependency(Base):
    """Snapshot-pinned repository package dependency with version & depth provenance."""

    __tablename__ = "github_repository_dependencies"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "dependency_run_id",
            "sync_id",
            "repository_id",
            "owner_id",
            name="uq_gh_deps_id_run_sync_repo_owner",
        ),
        UniqueConstraint(
            "dependency_run_id",
            "dependency_key",
            name="uq_gh_deps_run_key",
        ),
        ForeignKeyConstraint(
            ["dependency_run_id", "sync_id", "repository_id", "owner_id"],
            [
                "github_repository_dependency_runs.id",
                "github_repository_dependency_runs.sync_id",
                "github_repository_dependency_runs.repository_id",
                "github_repository_dependency_runs.owner_id",
            ],
            name="fk_gh_deps_run_sync_repo_owner",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["manifest_file_id", "sync_id", "repository_id", "owner_id"],
            [
                "github_repository_files.id",
                "github_repository_files.sync_id",
                "github_repository_files.repository_id",
                "github_repository_files.owner_id",
            ],
            name="fk_gh_deps_manifest_file_sync_repo_owner",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["lockfile_file_id", "sync_id", "repository_id", "owner_id"],
            [
                "github_repository_files.id",
                "github_repository_files.sync_id",
                "github_repository_files.repository_id",
                "github_repository_files.owner_id",
            ],
            name="fk_gh_deps_lockfile_file_sync_repo_owner",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "manifest_file_id IS NOT NULL OR lockfile_file_id IS NOT NULL",
            name="ck_gh_deps_has_source_file",
        ),
        Index(
            "ix_gh_deps_run_ecosystem",
            "dependency_run_id",
            "ecosystem",
        ),
        Index(
            "ix_gh_deps_run_depth_scope",
            "dependency_run_id",
            "dependency_depth",
            "dependency_scope",
        ),
        Index(
            "ix_gh_deps_run_norm_name",
            "dependency_run_id",
            "normalized_name",
        ),
        Index(
            "ix_gh_deps_owner_repo",
            "owner_id",
            "repository_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    dependency_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    sync_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    repository_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    manifest_file_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    lockfile_file_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )

    ecosystem: Mapped[str] = mapped_column(String(32), nullable=False)
    package_name: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(255), nullable=False)
    declared_requirement: Mapped[str | None] = mapped_column(String(255), nullable=True)
    resolved_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    version_source: Mapped[str] = mapped_column(String(32), nullable=False)
    dependency_depth: Mapped[str] = mapped_column(
        String(16), nullable=False, default="unknown", server_default="unknown"
    )
    dependency_scope: Mapped[str] = mapped_column(
        String(16), nullable=False, default="unknown", server_default="unknown"
    )
    relationship_source: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unavailable", server_default="unavailable"
    )
    manifest_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    lockfile_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    dependency_key: Mapped[str] = mapped_column(String(512), nullable=False)
    extra_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    dependency_run = relationship(
        "GitHubRepositoryDependencyRun",
        back_populates="dependencies",
        foreign_keys=[dependency_run_id],
    )
    manifest_file = relationship(
        "GitHubRepositoryFile",
        foreign_keys=[manifest_file_id],
    )
    lockfile_file = relationship(
        "GitHubRepositoryFile",
        foreign_keys=[lockfile_file_id],
    )


class GitHubRepositoryDependencyEdge(Base):
    """Directed parent -> child dependency edge strictly isolated to run/snapshot/repo/owner."""

    __tablename__ = "github_repository_dependency_edges"
    __table_args__ = (
        ForeignKeyConstraint(
            ["dependency_run_id", "sync_id", "repository_id", "owner_id"],
            [
                "github_repository_dependency_runs.id",
                "github_repository_dependency_runs.sync_id",
                "github_repository_dependency_runs.repository_id",
                "github_repository_dependency_runs.owner_id",
            ],
            name="fk_gh_dep_edges_run_sync_repo_owner",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            [
                "parent_dependency_id",
                "dependency_run_id",
                "sync_id",
                "repository_id",
                "owner_id",
            ],
            [
                "github_repository_dependencies.id",
                "github_repository_dependencies.dependency_run_id",
                "github_repository_dependencies.sync_id",
                "github_repository_dependencies.repository_id",
                "github_repository_dependencies.owner_id",
            ],
            name="fk_gh_dep_edges_parent_run_sync_repo_owner",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            [
                "child_dependency_id",
                "dependency_run_id",
                "sync_id",
                "repository_id",
                "owner_id",
            ],
            [
                "github_repository_dependencies.id",
                "github_repository_dependencies.dependency_run_id",
                "github_repository_dependencies.sync_id",
                "github_repository_dependencies.repository_id",
                "github_repository_dependencies.owner_id",
            ],
            name="fk_gh_dep_edges_child_run_sync_repo_owner",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "dependency_run_id",
            "parent_dependency_id",
            "child_dependency_id",
            "relationship_type",
            name="uq_gh_dep_edges_run_parent_child_type",
        ),
        CheckConstraint(
            "parent_dependency_id <> child_dependency_id",
            name="ck_gh_dep_edges_no_self_loop",
        ),
        Index(
            "ix_gh_dep_edges_run_parent",
            "dependency_run_id",
            "parent_dependency_id",
        ),
        Index(
            "ix_gh_dep_edges_run_child",
            "dependency_run_id",
            "child_dependency_id",
        ),
        Index(
            "ix_gh_dep_edges_owner_repo",
            "owner_id",
            "repository_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    dependency_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    sync_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    repository_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    parent_dependency_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    child_dependency_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    relationship_type: Mapped[str] = mapped_column(
        String(24), nullable=False, default="requires", server_default="requires"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    dependency_run = relationship(
        "GitHubRepositoryDependencyRun",
        back_populates="edges",
        foreign_keys=[dependency_run_id],
    )
    parent_dependency = relationship(
        "GitHubRepositoryDependency",
        foreign_keys=[parent_dependency_id],
    )
    child_dependency = relationship(
        "GitHubRepositoryDependency",
        foreign_keys=[child_dependency_id],
    )


class OsvAdvisory(Base):
    """Normalized OSV advisory catalog cache shared safely across package lookups."""

    __tablename__ = "osv_advisories"
    __table_args__ = (
        Index("ix_osv_advisories_severity", "severity"),
        Index("ix_osv_advisories_expires", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    osv_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    aliases: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    cve_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    ghsa_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    summary: Mapped[str | None] = mapped_column(String(512), nullable=True)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    severity: Mapped[str] = mapped_column(
        String(16), nullable=False, default="UNKNOWN", server_default="UNKNOWN"
    )
    cvss_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    cvss_vector: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cvss_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    affected_ranges: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    fixed_versions: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    references: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    modified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class OsvPackageVersionCache(Base):
    """TTL cache mapping (OSV ecosystem, package name, exact version) to OSV advisory IDs."""

    __tablename__ = "osv_package_version_cache"
    __table_args__ = (
        UniqueConstraint(
            "ecosystem",
            "package_name",
            "version",
            name="uq_osv_pkg_ver_cache_key",
        ),
        Index("ix_osv_pkg_ver_cache_expires", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    ecosystem: Mapped[str] = mapped_column(String(32), nullable=False)
    package_name: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[str] = mapped_column(String(128), nullable=False)
    advisories_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    advisory_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    last_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="ok", server_default="ok"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    advisory_links = relationship(
        "OsvPackageVersionAdvisory",
        back_populates="package_version_cache",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class OsvPackageVersionAdvisory(Base):
    """Normalized package-version cache entry to OSV advisory relationship."""

    __tablename__ = "osv_package_version_advisories"
    __table_args__ = (
        UniqueConstraint(
            "package_version_cache_id",
            "advisory_id",
            name="uq_osv_pkg_ver_adv_pair",
        ),
        Index("ix_osv_pkg_ver_adv_cache", "package_version_cache_id"),
        Index("ix_osv_pkg_ver_adv_advisory", "advisory_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    package_version_cache_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("osv_package_version_cache.id", ondelete="CASCADE"),
        nullable=False,
    )
    advisory_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("osv_advisories.id", ondelete="CASCADE"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    package_version_cache = relationship(
        "OsvPackageVersionCache",
        back_populates="advisory_links",
        foreign_keys=[package_version_cache_id],
    )
    advisory = relationship(
        "OsvAdvisory",
        foreign_keys=[advisory_id],
    )


class GitHubRepositoryVulnerabilityScan(Base):
    """Snapshot- & dependency-run-pinned Stage 3D OSV vulnerability scan record."""

    __tablename__ = "github_repository_vulnerability_scans"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "dependency_run_id",
            "sync_id",
            "repository_id",
            "owner_id",
            name="uq_gh_vuln_scans_id_dep_sync_repo_owner",
        ),
        ForeignKeyConstraint(
            ["dependency_run_id", "sync_id", "repository_id", "owner_id"],
            [
                "github_repository_dependency_runs.id",
                "github_repository_dependency_runs.sync_id",
                "github_repository_dependency_runs.repository_id",
                "github_repository_dependency_runs.owner_id",
            ],
            name="fk_gh_vuln_scans_dep_run",
            ondelete="CASCADE",
        ),
        Index(
            "uq_gh_vuln_active_per_sync",
            "sync_id",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
        Index(
            "uq_gh_vuln_running_per_sync",
            "sync_id",
            unique=True,
            postgresql_where=text("status IN ('running', 'retrying')"),
        ),
        Index("ix_gh_vuln_scans_sync_created", "sync_id", "created_at"),
        Index("ix_gh_vuln_scans_repo_owner", "repository_id", "owner_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    dependency_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    sync_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    repository_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    scanner_version: Mapped[str] = mapped_column(String(32), nullable=False)
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="queued", server_default="queued"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    force_refresh: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)

    total_dependencies_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    eligible_exact_dependencies_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    unique_package_versions_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    scanned_package_versions_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    skipped_dependencies_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    cache_hits_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    osv_queries_executed_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    total_findings_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    critical_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    high_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    medium_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    low_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    unknown_severity_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    warnings: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    skip_reason_counts: Mapped[dict[str, int]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    findings = relationship(
        "GitHubRepositoryVulnerabilityFinding",
        back_populates="scan",
        foreign_keys="[GitHubRepositoryVulnerabilityFinding.scan_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    skipped_dependencies = relationship(
        "GitHubRepositoryVulnerabilitySkipped",
        back_populates="scan",
        foreign_keys="[GitHubRepositoryVulnerabilitySkipped.scan_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class GitHubRepositoryVulnerabilityFinding(Base):
    """Snapshot- & dependency-pinned vulnerability finding linked to normalized OSV data."""

    __tablename__ = "github_repository_vulnerability_findings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["scan_id", "dependency_run_id", "sync_id", "repository_id", "owner_id"],
            [
                "github_repository_vulnerability_scans.id",
                "github_repository_vulnerability_scans.dependency_run_id",
                "github_repository_vulnerability_scans.sync_id",
                "github_repository_vulnerability_scans.repository_id",
                "github_repository_vulnerability_scans.owner_id",
            ],
            name="fk_gh_vuln_findings_scan",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            [
                "dependency_id",
                "dependency_run_id",
                "sync_id",
                "repository_id",
                "owner_id",
            ],
            [
                "github_repository_dependencies.id",
                "github_repository_dependencies.dependency_run_id",
                "github_repository_dependencies.sync_id",
                "github_repository_dependencies.repository_id",
                "github_repository_dependencies.owner_id",
            ],
            name="fk_gh_vuln_findings_dep",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "scan_id",
            "dependency_id",
            "osv_id",
            name="uq_gh_vuln_findings_scan_dep_osv",
        ),
        Index("ix_gh_vuln_findings_scan_sev", "scan_id", "severity"),
        Index("ix_gh_vuln_findings_scan_eco", "scan_id", "ecosystem"),
        Index("ix_gh_vuln_findings_scan_pkg", "scan_id", "normalized_name"),
        Index("ix_gh_vuln_findings_scan_osv", "scan_id", "osv_id"),
        Index("ix_gh_vuln_findings_owner_repo", "owner_id", "repository_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    scan_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dependency_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    sync_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    repository_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    dependency_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    advisory_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("osv_advisories.id", ondelete="SET NULL"),
        nullable=True,
    )
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    ecosystem: Mapped[str] = mapped_column(String(32), nullable=False)
    package_name: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(255), nullable=False)
    resolved_version: Mapped[str] = mapped_column(String(128), nullable=False)
    version_source: Mapped[str] = mapped_column(String(32), nullable=False)
    osv_id: Mapped[str] = mapped_column(String(128), nullable=False)
    aliases: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    cve_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    ghsa_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    severity: Mapped[str] = mapped_column(
        String(16), nullable=False, default="UNKNOWN", server_default="UNKNOWN"
    )
    cvss_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    cvss_vector: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cvss_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    summary: Mapped[str | None] = mapped_column(String(512), nullable=True)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    affected_ranges: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    fixed_versions: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    references: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    modified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    scan = relationship(
        "GitHubRepositoryVulnerabilityScan",
        back_populates="findings",
        foreign_keys=[scan_id],
    )
    dependency = relationship(
        "GitHubRepositoryDependency",
        foreign_keys=[dependency_id],
    )
    advisory = relationship(
        "OsvAdvisory",
        foreign_keys=[advisory_id],
    )


class GitHubRepositoryVulnerabilitySkipped(Base):
    """Unresolved/unpinned dependency explicitly skipped from exact OSV vulnerability matching."""

    __tablename__ = "github_repository_vulnerability_skipped"
    __table_args__ = (
        ForeignKeyConstraint(
            ["scan_id", "dependency_run_id", "sync_id", "repository_id", "owner_id"],
            [
                "github_repository_vulnerability_scans.id",
                "github_repository_vulnerability_scans.dependency_run_id",
                "github_repository_vulnerability_scans.sync_id",
                "github_repository_vulnerability_scans.repository_id",
                "github_repository_vulnerability_scans.owner_id",
            ],
            name="fk_gh_vuln_skipped_scan",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            [
                "dependency_id",
                "dependency_run_id",
                "sync_id",
                "repository_id",
                "owner_id",
            ],
            [
                "github_repository_dependencies.id",
                "github_repository_dependencies.dependency_run_id",
                "github_repository_dependencies.sync_id",
                "github_repository_dependencies.repository_id",
                "github_repository_dependencies.owner_id",
            ],
            name="fk_gh_vuln_skipped_dep",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "scan_id",
            "dependency_id",
            name="uq_gh_vuln_skipped_scan_dep",
        ),
        Index("ix_gh_vuln_skipped_scan_reason", "scan_id", "skip_reason"),
        Index("ix_gh_vuln_skipped_owner_repo", "owner_id", "repository_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    scan_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dependency_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    sync_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    repository_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    dependency_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    ecosystem: Mapped[str] = mapped_column(String(32), nullable=False)
    package_name: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(255), nullable=False)
    declared_requirement: Mapped[str | None] = mapped_column(String(255), nullable=True)
    resolved_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    version_source: Mapped[str] = mapped_column(String(32), nullable=False)
    skip_reason: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    scan = relationship(
        "GitHubRepositoryVulnerabilityScan",
        back_populates="skipped_dependencies",
        foreign_keys=[scan_id],
    )
    dependency = relationship(
        "GitHubRepositoryDependency",
        foreign_keys=[dependency_id],
    )
