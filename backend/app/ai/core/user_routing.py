"""Shared per-user Settings provider/model resolution & availability validation."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.core.exceptions import AICoreError
from app.ai.core.runtime import AIRuntime
from app.models.settings import UserSettings
from app.models.user import User


def validate_provider_model_pair(
    runtime: AIRuntime,
    *,
    provider: str | None,
    model: str | None,
    require_configured: bool = False,
) -> tuple[str | None, str | None]:
    """Validate provider/model registration, consistency, and optional server readiness."""
    norm_provider = provider.strip().lower() if provider and provider.strip() else None
    norm_model = model.strip() if model and model.strip() else None

    if norm_provider and not runtime.provider_registry.has(norm_provider):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown AI provider '{norm_provider}'.",
        )

    if norm_model:
        try:
            model_entry = runtime.model_registry.get(norm_model, require_enabled=True)
        except AICoreError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

        if norm_provider and model_entry.provider.lower() != norm_provider:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Model '{norm_model}' belongs to provider '{model_entry.provider}', "
                    f"not '{norm_provider}'."
                ),
            )
        if not norm_provider:
            norm_provider = model_entry.provider

    if require_configured and norm_provider is not None:
        provider_impl = runtime.provider_registry.get(norm_provider)
        if not provider_impl.is_configured():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"AI provider '{norm_provider}' is not configured or unavailable on this server.",
            )

    return norm_provider, norm_model


def resolve_effective_ai_routing(
    db: Session,
    *,
    user: User,
    runtime: AIRuntime,
    explicit_provider: str | None = None,
    explicit_model: str | None = None,
    validate_availability: bool = True,
) -> tuple[str | None, str | None]:
    """Resolve effective (provider, model) using explicit overrides -> UserSettings -> runtime defaults."""
    if (explicit_provider and explicit_provider.strip()) or (
        explicit_model and explicit_model.strip()
    ):
        return validate_provider_model_pair(
            runtime,
            provider=explicit_provider,
            model=explicit_model,
            require_configured=validate_availability,
        )

    prefs = db.scalar(select(UserSettings).where(UserSettings.user_id == user.id))
    if prefs is not None and (prefs.preferred_ai_provider or prefs.preferred_ai_model):
        return validate_provider_model_pair(
            runtime,
            provider=prefs.preferred_ai_provider,
            model=prefs.preferred_ai_model,
            require_configured=validate_availability,
        )

    return None, None
