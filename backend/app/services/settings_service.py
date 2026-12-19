from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.core.runtime import AIRuntime
from app.core.config import get_settings
from app.core.database import check_database_connectivity
from app.core.security import hash_password, verify_password
from app.models.settings import UserSettings
from app.models.user import User
from app.schemas.auth import UserResponse
from app.schemas.settings import (
    PasswordChangeRequest,
    ProfileUpdateRequest,
    SettingsSystemInfoResponse,
    SettingsWorkspaceResponse,
    UserPreferencesResponse,
    UserPreferencesUpdateRequest,
)
from app.services.agent_service import validate_provider_and_model


def get_or_create_user_settings(db: Session, *, user: User) -> UserSettings:
    record = db.scalar(select(UserSettings).where(UserSettings.user_id == user.id))
    if record is not None:
        return record

    record = UserSettings(user_id=user.id)
    db.add(record)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(UserSettings).where(UserSettings.user_id == user.id)
        )
        if existing is not None:
            return existing
        raise
    db.refresh(record)
    return record


def get_settings_workspace(
    db: Session,
    *,
    user: User,
    runtime: AIRuntime,
) -> SettingsWorkspaceResponse:
    cfg = get_settings()
    prefs = get_or_create_user_settings(db, user=user)
    providers = runtime.provider_registry.list_summaries()
    models = runtime.model_registry.list_summaries(runtime.provider_registry)
    db_ok = check_database_connectivity(db)

    return SettingsWorkspaceResponse(
        profile=UserResponse.model_validate(user),
        preferences=UserPreferencesResponse.model_validate(prefs),
        system_info=SettingsSystemInfoResponse(
            app_name=cfg.app_name,
            app_version=cfg.app_version,
            environment=cfg.environment,
            database_status="connected" if db_ok else "unavailable",
            embedding_enabled=bool(cfg.embedding_enabled),
            email_delivery_configured=False,
            configured_providers_count=sum(1 for p in providers if p.configured),
            total_providers_count=len(providers),
            providers=providers,
            models=models,
        ),
    )


def update_profile(
    db: Session,
    *,
    user: User,
    payload: ProfileUpdateRequest,
) -> UserResponse:
    fields_set = payload.model_fields_set
    if "full_name" in fields_set and payload.full_name is not None:
        user.full_name = payload.full_name

    if "email" in fields_set and payload.email is not None:
        normalized_email = str(payload.email).strip().lower()
        if normalized_email != user.email.strip().lower():
            existing = db.scalar(
                select(User).where(
                    User.email == normalized_email,
                    User.id != user.id,
                )
            )
            if existing is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="An account with this email address already exists.",
                )
            user.email = normalized_email

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email address already exists.",
        ) from exc
    db.refresh(user)
    return UserResponse.model_validate(user)


def update_preferences(
    db: Session,
    *,
    user: User,
    payload: UserPreferencesUpdateRequest,
    runtime: AIRuntime,
) -> UserPreferencesResponse:
    prefs = get_or_create_user_settings(db, user=user)
    fields_set = payload.model_fields_set

    ai_touched = (
        "preferred_ai_provider" in fields_set
        or "preferred_ai_model" in fields_set
    )
    if ai_touched:
        cand_provider = (
            payload.preferred_ai_provider
            if "preferred_ai_provider" in fields_set
            else prefs.preferred_ai_provider
        )
        cand_model = (
            payload.preferred_ai_model
            if "preferred_ai_model" in fields_set
            else prefs.preferred_ai_model
        )
        if (
            "preferred_ai_provider" in fields_set
            and "preferred_ai_model" not in fields_set
            and cand_provider is None
        ):
            cand_model = None

        norm_provider, norm_model = validate_provider_and_model(
            runtime,
            provider=cand_provider,
            model=cand_model,
        )
        if norm_provider is not None:
            provider_impl = runtime.provider_registry.get(norm_provider)
            if not provider_impl.is_configured():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"AI provider '{norm_provider}' is not configured on this server.",
                )

        prefs.preferred_ai_provider = norm_provider
        prefs.preferred_ai_model = norm_model

    if "theme_preference" in fields_set and payload.theme_preference is not None:
        prefs.theme_preference = payload.theme_preference
    if (
        "in_app_notifications_enabled" in fields_set
        and payload.in_app_notifications_enabled is not None
    ):
        prefs.in_app_notifications_enabled = payload.in_app_notifications_enabled
    if (
        "document_status_alerts" in fields_set
        and payload.document_status_alerts is not None
    ):
        prefs.document_status_alerts = payload.document_status_alerts
    if (
        "agent_completion_alerts" in fields_set
        and payload.agent_completion_alerts is not None
    ):
        prefs.agent_completion_alerts = payload.agent_completion_alerts

    db.commit()
    db.refresh(prefs)
    return UserPreferencesResponse.model_validate(prefs)


def change_password(
    db: Session,
    *,
    user: User,
    payload: PasswordChangeRequest,
) -> None:
    if not verify_password(payload.current_password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect.",
        )

    if payload.current_password == payload.new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be different from your current password.",
        )

    user.hashed_password = hash_password(payload.new_password)
    db.commit()
