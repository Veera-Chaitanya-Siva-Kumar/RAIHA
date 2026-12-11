"""Typed exceptions for RAIHA's provider-independent embedding subsystem."""

from fastapi import status

from app.ai.core.exceptions import AICoreError


class EmbeddingError(AICoreError):
    """Base exception for all embedding generation and validation errors."""

    status_code: int = status.HTTP_502_BAD_GATEWAY
    error_code: str = "EMBEDDING_ERROR"
    is_transient: bool = False
    is_permanent: bool = True


class EmbeddingDisabledError(EmbeddingError):
    status_code = status.HTTP_400_BAD_REQUEST
    error_code = "EMBEDDING_DISABLED"
    is_transient = False
    is_permanent = True


class EmbeddingConfigurationError(EmbeddingError):
    status_code = status.HTTP_400_BAD_REQUEST
    error_code = "EMBEDDING_CONFIG_ERROR"
    is_transient = False
    is_permanent = True


class EmbeddingProviderNotConfiguredError(EmbeddingError):
    """Raised when the selected embedding provider lacks API credentials or enablement."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_code = "EMBEDDING_PROVIDER_NOT_CONFIGURED"
    is_transient = False
    is_permanent = True


class EmbeddingValidationError(EmbeddingError):
    """Raised on empty inputs, dimension mismatches, count mismatches, or non-finite vectors."""

    status_code = status.HTTP_400_BAD_REQUEST
    error_code = "EMBEDDING_VALIDATION_ERROR"
    is_transient = False
    is_permanent = True


def is_transient_embedding_error(exc: Exception) -> bool:
    """Return True only when an error is explicitly classified as transient."""
    return isinstance(exc, AICoreError) and bool(exc.is_transient) and not bool(
        exc.is_permanent
    )
