from fastapi import status


class AICoreError(Exception):
    """Base exception for all normalized RAIHA AI Core failures."""

    status_code: int = status.HTTP_502_BAD_GATEWAY
    error_code: str = "AI_CORE_ERROR"
    is_transient: bool = False
    is_permanent: bool = False

    def __init__(
        self,
        message: str,
        *,
        provider: str | None = None,
        model: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.model = model


class ProviderNotConfiguredError(AICoreError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_code = "PROVIDER_NOT_CONFIGURED"
    is_transient = True


class ProviderUnavailableError(AICoreError):
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_code = "PROVIDER_UNAVAILABLE"
    is_transient = True


class ProviderTimeoutError(AICoreError):
    status_code = status.HTTP_504_GATEWAY_TIMEOUT
    error_code = "PROVIDER_TIMEOUT"
    is_transient = True


class ProviderRateLimitError(AICoreError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    error_code = "PROVIDER_RATE_LIMITED"
    is_transient = True


class ProviderAuthenticationError(AICoreError):
    status_code = status.HTTP_502_BAD_GATEWAY
    error_code = "PROVIDER_AUTHENTICATION_FAILED"
    is_permanent = True


class UnsupportedCapabilityError(AICoreError):
    status_code = status.HTTP_400_BAD_REQUEST
    error_code = "UNSUPPORTED_CAPABILITY"
    is_permanent = True


class InvalidAIRequestError(AICoreError):
    status_code = status.HTTP_400_BAD_REQUEST
    error_code = "INVALID_AI_REQUEST"
    is_permanent = True


class ModelNotFoundError(AICoreError):
    status_code = status.HTTP_404_NOT_FOUND
    error_code = "MODEL_NOT_FOUND"
    is_permanent = True


class ModelDisabledError(AICoreError):
    status_code = status.HTTP_400_BAD_REQUEST
    error_code = "MODEL_DISABLED"
    is_permanent = True


class AIRateLimitExceededError(AICoreError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    error_code = "AI_RATE_LIMIT_EXCEEDED"
    is_permanent = True
