"""RAIHA GitHub Intelligence package (lazy exports keep spawn worker startups minimal)."""

from __future__ import annotations

from importlib import import_module
from typing import Any

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "AsyncGitHubClient": ("app.github.client", "AsyncGitHubClient"),
    "AsyncOsvClient": ("app.github.osv", "AsyncOsvClient"),
    "redact_github_secrets": ("app.github.client", "redact_github_secrets"),
    "GitHubBlobCleanupManager": ("app.github.cleanup", "GitHubBlobCleanupManager"),
    "RepositoryClassificationService": (
        "app.github.classification_service",
        "RepositoryClassificationService",
    ),
    "RepositoryDependencyService": (
        "app.github.dependency_service",
        "RepositoryDependencyService",
    ),
    "RepositoryVulnerabilityService": (
        "app.github.vulnerability_service",
        "RepositoryVulnerabilityService",
    ),
    "GitHubAlreadyAnalyzedDependenciesError": (
        "app.github.exceptions",
        "GitHubAlreadyAnalyzedDependenciesError",
    ),
    "GitHubAlreadyScannedVulnerabilitiesError": (
        "app.github.exceptions",
        "GitHubAlreadyScannedVulnerabilitiesError",
    ),
    "GitHubVulnerabilityScanRequiresDependenciesError": (
        "app.github.exceptions",
        "GitHubVulnerabilityScanRequiresDependenciesError",
    ),
    "GitHubVulnerabilityFindingNotFoundError": (
        "app.github.exceptions",
        "GitHubVulnerabilityFindingNotFoundError",
    ),
    "OsvUpstreamError": ("app.github.exceptions", "OsvUpstreamError"),
    "GitHubAlreadyClassifiedError": ("app.github.exceptions", "GitHubAlreadyClassifiedError"),
    "GitHubBlobTooLargeError": ("app.github.exceptions", "GitHubBlobTooLargeError"),
    "GitHubClassificationRequiresSourcesError": (
        "app.github.exceptions",
        "GitHubClassificationRequiresSourcesError",
    ),
    "GitHubDependencyAnalysisRequiresSourcesError": (
        "app.github.exceptions",
        "GitHubDependencyAnalysisRequiresSourcesError",
    ),
    "GitHubContentRateLimitError": (
        "app.github.exceptions",
        "GitHubContentRateLimitError",
    ),
    "GitHubContentUnavailableError": (
        "app.github.exceptions",
        "GitHubContentUnavailableError",
    ),
    "GitHubDuplicateRepositoryError": ("app.github.exceptions", "GitHubDuplicateRepositoryError"),
    "GitHubDuplicateSyncJobError": ("app.github.exceptions", "GitHubDuplicateSyncJobError"),
    "GitHubEmptyRepositoryError": ("app.github.exceptions", "GitHubEmptyRepositoryError"),
    "GitHubError": ("app.github.exceptions", "GitHubError"),
    "GitHubFileContentUnavailableError": (
        "app.github.exceptions",
        "GitHubFileContentUnavailableError",
    ),
    "GitHubIntegrationNotConfiguredError": (
        "app.github.exceptions",
        "GitHubIntegrationNotConfiguredError",
    ),
    "GitHubInvalidPathError": ("app.github.exceptions", "GitHubInvalidPathError"),
    "GitHubNotConnectedError": ("app.github.exceptions", "GitHubNotConnectedError"),
    "GitHubOAuthStateError": ("app.github.exceptions", "GitHubOAuthStateError"),
    "GitHubPermissionError": ("app.github.exceptions", "GitHubPermissionError"),
    "GitHubRateLimitError": ("app.github.exceptions", "GitHubRateLimitError"),
    "GitHubReconnectRequiredError": ("app.github.exceptions", "GitHubReconnectRequiredError"),
    "GitHubRepositoryReadService": (
        "app.github.read_service",
        "GitHubRepositoryReadService",
    ),
    "InMemoryGitHubContentRateLimiter": (
        "app.github.read_service",
        "InMemoryGitHubContentRateLimiter",
    ),
    "GitHubRepositoryNotAccessibleError": (
        "app.github.exceptions",
        "GitHubRepositoryNotAccessibleError",
    ),
    "GitHubResourceNotFoundError": ("app.github.exceptions", "GitHubResourceNotFoundError"),
    "GitHubSecretRedactionError": ("app.github.exceptions", "GitHubSecretRedactionError"),
    "GitHubSnapshotChangedError": (
        "app.github.exceptions",
        "GitHubSnapshotChangedError",
    ),
    "GitHubSyncJobManager": ("app.github.job_manager", "GitHubSyncJobManager"),
    "GitHubSyncJobNotFoundError": ("app.github.exceptions", "GitHubSyncJobNotFoundError"),
    "GitHubSyncNotCancellableError": ("app.github.exceptions", "GitHubSyncNotCancellableError"),
    "GitHubUnsupportedEncodingError": (
        "app.github.exceptions",
        "GitHubUnsupportedEncodingError",
    ),
    "GitHubUpstreamError": ("app.github.exceptions", "GitHubUpstreamError"),
    "GitHubVaultError": ("app.github.exceptions", "GitHubVaultError"),
    "IsolatedSecretScannerExecutor": (
        "app.github.secret_scanner",
        "IsolatedSecretScannerExecutor",
    ),
    "RedactionVerifier": ("app.github.secret_scanner", "RedactionVerifier"),
    "GitHubRepositorySyncService": (
        "app.github.sync_service",
        "GitHubRepositorySyncService",
    ),
    "GitHubTokenVault": ("app.github.vault", "GitHubTokenVault"),
    "parse_encryption_keyring": ("app.github.vault", "parse_encryption_keyring"),
    "GitHubSyncWorker": ("app.github.worker", "GitHubSyncWorker"),
}

__all__ = sorted(_LAZY_EXPORTS.keys())


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    module = import_module(module_name)
    value = getattr(module, attr_name)
    globals()[name] = value
    return value
