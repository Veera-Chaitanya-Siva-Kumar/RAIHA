"""Typed domain exceptions for RAIHA GitHub Intelligence (never expose credentials)."""

from __future__ import annotations


class GitHubError(Exception):
    """Base error for GitHub Intelligence operations."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 500,
        code: str = "GITHUB_ERROR",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


class GitHubIntegrationNotConfiguredError(GitHubError):
    def __init__(self, message: str = "GitHub App integration is not configured on the server.") -> None:
        super().__init__(message, status_code=503, code="GITHUB_NOT_CONFIGURED")


class GitHubVaultError(GitHubError):
    def __init__(
        self,
        message: str = "GitHub token vault encryption or decryption failed.",
        *,
        status_code: int = 500,
    ) -> None:
        super().__init__(message, status_code=status_code, code="GITHUB_VAULT_ERROR")


class GitHubOAuthStateError(GitHubError):
    def __init__(
        self,
        message: str = "Invalid or expired GitHub authorization state.",
        *,
        reason: str = "invalid_state",
    ) -> None:
        super().__init__(message, status_code=400, code="GITHUB_OAUTH_STATE_INVALID")
        self.reason = reason


class GitHubNotConnectedError(GitHubError):
    def __init__(self, message: str = "No active GitHub account is connected.") -> None:
        super().__init__(message, status_code=409, code="GITHUB_NOT_CONNECTED")


class GitHubReconnectRequiredError(GitHubError):
    def __init__(
        self,
        message: str = "GitHub authorization has expired or been revoked. Please reconnect GitHub.",
    ) -> None:
        super().__init__(message, status_code=401, code="GITHUB_RECONNECT_REQUIRED")


class GitHubRateLimitError(GitHubError):
    def __init__(
        self,
        message: str = "GitHub API rate limit exceeded. Please wait briefly and try again.",
        *,
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__(message, status_code=429, code="GITHUB_RATE_LIMITED")
        self.retry_after_seconds = retry_after_seconds


class GitHubUpstreamError(GitHubError):
    def __init__(
        self,
        message: str = "GitHub service returned an upstream error.",
        *,
        status_code: int = 502,
        code: str = "GITHUB_UPSTREAM_ERROR",
    ) -> None:
        super().__init__(message, status_code=status_code, code=code)


class GitHubPermissionError(GitHubError):
    def __init__(
        self,
        message: str = "GitHub authorization lacks permission to access this resource.",
    ) -> None:
        super().__init__(message, status_code=403, code="GITHUB_FORBIDDEN")


class GitHubResourceNotFoundError(GitHubError):
    def __init__(self, message: str = "Requested GitHub repository was not found.") -> None:
        super().__init__(message, status_code=404, code="GITHUB_NOT_FOUND")


class GitHubDuplicateRepositoryError(GitHubError):
    def __init__(self, message: str = "This GitHub repository is already registered.") -> None:
        super().__init__(message, status_code=409, code="GITHUB_DUPLICATE_REPOSITORY")


class GitHubEmptyRepositoryError(GitHubError):
    def __init__(self, message: str = "GitHub repository is empty.") -> None:
        super().__init__(message, status_code=409, code="GITHUB_EMPTY_REPOSITORY")


class GitHubDuplicateSyncJobError(GitHubError):
    def __init__(
        self, message: str = "A synchronization job is already queued or running for this repository."
    ) -> None:
        super().__init__(message, status_code=409, code="GITHUB_SYNC_ALREADY_ACTIVE")


class GitHubRepositoryNotAccessibleError(GitHubError):
    def __init__(
        self,
        message: str = "Repository is not currently accessible. Please reconnect GitHub and verify App installation.",
    ) -> None:
        super().__init__(message, status_code=409, code="GITHUB_REPOSITORY_NOT_ACCESSIBLE")


class GitHubSyncNotCancellableError(GitHubError):
    def __init__(
        self, message: str = "No queued or active synchronization job exists to cancel."
    ) -> None:
        super().__init__(message, status_code=409, code="GITHUB_SYNC_NOT_CANCELLABLE")


class GitHubSyncJobNotFoundError(GitHubError):
    def __init__(self, message: str = "GitHub synchronization job was not found.") -> None:
        super().__init__(message, status_code=404, code="GITHUB_SYNC_JOB_NOT_FOUND")


class GitHubBlobTooLargeError(GitHubError):
    def __init__(self, message: str = "GitHub blob exceeded maximum permitted byte limit.") -> None:
        super().__init__(message, status_code=413, code="GITHUB_BLOB_TOO_LARGE")


class GitHubSecretRedactionError(GitHubError):
    def __init__(self, message: str = "Secret scanning or redaction failed closed.") -> None:
        super().__init__(message, status_code=500, code="GITHUB_SECRET_REDACTION_FAILED")


class GitHubClassificationRequiresSourcesError(GitHubError):
    def __init__(
        self,
        message: str = (
            "Repository classification requires an active Stage 2B source snapshot "
            "(GITHUB_CLASSIFICATION_REQUIRES_SOURCES)."
        ),
    ) -> None:
        super().__init__(
            message,
            status_code=409,
            code="GITHUB_CLASSIFICATION_REQUIRES_SOURCES",
        )


class GitHubAlreadyClassifiedError(GitHubError):
    def __init__(
        self,
        message: str = (
            "Active snapshot is already classified for this classifier version "
            "(GITHUB_ALREADY_CLASSIFIED). Set force=true to reclassify."
        ),
    ) -> None:
        super().__init__(
            message,
            status_code=409,
            code="GITHUB_ALREADY_CLASSIFIED",
        )
