from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.ai.schemas.responses import ModelSummary, ProviderSummary
from app.schemas.auth import UserResponse


class ProfileUpdateRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=150)
    email: EmailStr | None = None

    @field_validator("full_name")
    @classmethod
    def clean_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Full name must contain at least 2 characters.")
        return cleaned


class UserPreferencesUpdateRequest(BaseModel):
    preferred_ai_provider: str | None = Field(default=None, max_length=64)
    preferred_ai_model: str | None = Field(default=None, max_length=128)
    theme_preference: Literal["dark", "light"] | None = None
    in_app_notifications_enabled: bool | None = None
    document_status_alerts: bool | None = None
    agent_completion_alerts: bool | None = None

    @field_validator("preferred_ai_provider", "preferred_ai_model", mode="before")
    @classmethod
    def normalize_blank(cls, value: object) -> object:
        if isinstance(value, str):
            trimmed = value.strip()
            return trimmed if trimmed else None
        return value


class UserPreferencesResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    preferred_ai_provider: str | None
    preferred_ai_model: str | None
    theme_preference: Literal["dark", "light"] | str
    in_app_notifications_enabled: bool
    document_status_alerts: bool
    agent_completion_alerts: bool
    created_at: datetime
    updated_at: datetime


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)

    @field_validator("new_password")
    @classmethod
    def validate_password_strength(cls, value: str) -> str:
        if not any(ch.isalpha() for ch in value) or not any(
            ch.isdigit() for ch in value
        ):
            raise ValueError(
                "New password must contain at least one letter and one digit."
            )
        return value


class SettingsSystemInfoResponse(BaseModel):
    app_name: str
    app_version: str
    environment: str
    database_status: Literal["connected", "unavailable"]
    embedding_enabled: bool
    email_delivery_configured: bool = False
    configured_providers_count: int
    total_providers_count: int
    providers: list[ProviderSummary]
    models: list[ModelSummary]


class SettingsWorkspaceResponse(BaseModel):
    profile: UserResponse
    preferences: UserPreferencesResponse
    system_info: SettingsSystemInfoResponse
