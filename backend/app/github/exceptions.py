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


class GitHubSnapshotChangedError(GitHubError):
    def __init__(
        self,
        *,
        active_sync_id: object | None = None,
        message: str | None = None,
    ) -> None:
        self.active_sync_id = active_sync_id
        if message is None:
            if active_sync_id is not None:
                message = (
                    "Repository snapshot changed since requested sync_id "
                    f"(GITHUB_SNAPSHOT_CHANGED). active_sync_id={active_sync_id}"
                )
            else:
                message = (
                    "Repository snapshot changed or is no longer active "
                    "(GITHUB_SNAPSHOT_CHANGED)."
                )
        super().__init__(
            message,
            status_code=409,
            code="GITHUB_SNAPSHOT_CHANGED",
        )


class GitHubInvalidPathError(GitHubError):
    def __init__(
        self,
        message: str = (
            "Invalid repository path or search filter (GITHUB_INVALID_PATH)."
        ),
    ) -> None:
        super().__init__(
            message,
            status_code=422,
            code="GITHUB_INVALID_PATH",
        )


class GitHubFileContentUnavailableError(GitHubError):
    def __init__(
        self,
        message: str = (
            "Sanitized file content is unavailable for this repository entry "
            "(GITHUB_FILE_CONTENT_UNAVAILABLE)."
        ),
    ) -> None:
        super().__init__(
            message,
            status_code=422,
            code="GITHUB_FILE_CONTENT_UNAVAILABLE",
        )


class GitHubContentUnavailableError(GitHubError):
    def __init__(
        self,
        message: str = (
            "Sanitized file content could not be verified or retrieved from storage "
            "(GITHUB_CONTENT_UNAVAILABLE)."
        ),
    ) -> None:
        super().__init__(
            message,
            status_code=409,
            code="GITHUB_CONTENT_UNAVAILABLE",
        )


class GitHubUnsupportedEncodingError(GitHubError):
    def __init__(
        self,
        message: str = (
            "Stored sanitized content could not be decoded as strict UTF-8 "
            "(GITHUB_UNSUPPORTED_ENCODING)."
        ),
    ) -> None:
        super().__init__(
            message,
            status_code=415,
            code="GITHUB_UNSUPPORTED_ENCODING",
        )


class GitHubContentRateLimitError(GitHubRateLimitError):
    def __init__(
        self,
        *,
        retry_after_seconds: int,
        message: str = (
            "GitHub file content rate limit exceeded. Please wait briefly before retrying "
            "(GITHUB_CONTENT_RATE_LIMITED)."
        ),
    ) -> None:
        super().__init__(message, retry_after_seconds=retry_after_seconds)
        self.code = "GITHUB_CONTENT_RATE_LIMITED"


class GitHubDependencyAnalysisRequiresSourcesError(GitHubError):
    def __init__(
        self,
        message: str = (
            "Dependency analysis requires an active Stage 2B source snapshot "
            "(GITHUB_DEPENDENCY_REQUIRES_SOURCES)."
        ),
    ) -> None:
        super().__init__(
            message,
            status_code=409,
            code="GITHUB_DEPENDENCY_REQUIRES_SOURCES",
        )


class GitHubAlreadyAnalyzedDependenciesError(GitHubError):
    def __init__(
        self,
        message: str = (
            "Active snapshot dependencies are already analyzed for this analyzer version "
            "(GITHUB_DEPENDENCIES_ALREADY_ANALYZED). Set force=true to re-analyze."
        ),
    ) -> None:
        super().__init__(
            message,
            status_code=409,
            code="GITHUB_DEPENDENCIES_ALREADY_ANALYZED",
        )


class GitHubVulnerabilityScanRequiresDependenciesError(GitHubError):
    def __init__(
        self,
        message: str = (
            "Vulnerability scanning requires a completed Stage 3C dependency analysis run "
            "on the active repository snapshot (GITHUB_VULN_REQUIRES_DEPENDENCIES)."
        ),
    ) -> None:
        super().__init__(
            message,
            status_code=409,
            code="GITHUB_VULN_REQUIRES_DEPENDENCIES",
        )


class GitHubAlreadyScannedVulnerabilitiesError(GitHubError):
    def __init__(
        self,
        message: str = (
            "Active dependency snapshot already has a completed vulnerability scan for this "
            "scanner version (GITHUB_VULN_ALREADY_SCANNED). Set force=true or force_refresh=true to re-scan."
        ),
    ) -> None:
        super().__init__(
            message,
            status_code=409,
            code="GITHUB_VULN_ALREADY_SCANNED",
        )


class GitHubVulnerabilityFindingNotFoundError(GitHubError):
    def __init__(
        self,
        message: str = (
            "Repository vulnerability finding was not found "
            "(GITHUB_VULN_FINDING_NOT_FOUND)."
        ),
    ) -> None:
        super().__init__(
            message,
            status_code=404,
            code="GITHUB_VULN_FINDING_NOT_FOUND",
        )


class OsvUpstreamError(GitHubError):
    """Typed upstream failure from api.osv.dev (rate-limit, timeout, 5xx, malformed)."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 502,
        code: str = "OSV_UPSTREAM_ERROR",
        retry_after_seconds: int | None = None,
        retryable: bool = False,
    ) -> None:
        self.retry_after_seconds = retry_after_seconds
        self.retryable = retryable
        super().__init__(message, status_code=status_code, code=code)
