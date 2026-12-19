"""Authenticated Settings endpoints: profile, AI & appearance preferences, security, system info."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.ai.core.runtime import AIRuntime, get_ai_runtime
from app.api.deps import get_current_active_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.auth import UserResponse
from app.schemas.common import ErrorResponse, MessageResponse
from app.schemas.settings import (
    PasswordChangeRequest,
    ProfileUpdateRequest,
    SettingsWorkspaceResponse,
    UserPreferencesResponse,
    UserPreferencesUpdateRequest,
)
from app.services import settings_service

router = APIRouter(prefix="/settings", tags=["Settings"])


@router.get(
    "",
    response_model=SettingsWorkspaceResponse,
    responses={401: {"model": ErrorResponse, "description": "Authentication required"}},
    summary="Get authenticated user profile, persisted preferences, and system health metadata",
)
def get_settings_view(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
):
    return settings_service.get_settings_workspace(
        db, user=current_user, runtime=runtime
    )


@router.patch(
    "/profile",
    response_model=UserResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        409: {"model": ErrorResponse, "description": "Email already registered"},
    },
    summary="Update authenticated user's profile name and email",
)
def update_profile(
    payload: ProfileUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return settings_service.update_profile(db, user=current_user, payload=payload)


@router.patch(
    "/preferences",
    response_model=UserPreferencesResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid, mismatched, or unconfigured provider/model"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        404: {"model": ErrorResponse, "description": "Model not found"},
    },
    summary="Update persisted AI Core defaults, theme preference, and supported notification toggles",
)
def update_preferences(
    payload: UserPreferencesUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    runtime: AIRuntime = Depends(get_ai_runtime),
):
    return settings_service.update_preferences(
        db, user=current_user, payload=payload, runtime=runtime
    )


@router.post(
    "/security/password",
    response_model=MessageResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Incorrect current password or weak new password"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
    },
    summary="Update authenticated user's password after verifying current password",
)
def change_password(
    payload: PasswordChangeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    settings_service.change_password(db, user=current_user, payload=payload)
    return MessageResponse(message="Password updated successfully.")
