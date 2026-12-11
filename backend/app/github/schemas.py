"""Pydantic v2 schemas for RAIHA GitHub Intelligence Milestone 1 (never expose tokens)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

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
    created_at: datetime
    updated_at: datetime


class GitHubRepositoryListResponse(BaseModel):
    items: list[GitHubRepositoryResponse]
    total: int
