"""RAIHA GitHub Intelligence package (lazy exports keep spawn worker startups minimal)."""

from __future__ import annotations

from importlib import import_module
from typing import Any

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "AsyncGitHubClient": ("app.github.client", "AsyncGitHubClient"),
    "redact_github_secrets": ("app.github.client", "redact_github_secrets"),
    "GitHubBlobCleanupManager": ("app.github.cleanup", "GitHubBlobCleanupManager"),
    "RepositoryClassificationService": (
        "app.github.classification_service",
        "RepositoryClassificationService",
    ),
    "GitHubAlreadyClassifiedError": ("app.github.exceptions", "GitHubAlreadyClassifiedError"),
    "GitHubBlobTooLargeError": ("app.github.exceptions", "GitHubBlobTooLargeError"),
    "GitHubClassificationRequiresSourcesError": (
        "app.github.exceptions",
        "GitHubClassificationRequiresSourcesError",
    ),
    "GitHubDuplicateRepositoryError": ("app.github.exceptions", "GitHubDuplicateRepositoryError"),
    "GitHubDuplicateSyncJobError": ("app.github.exceptions", "GitHubDuplicateSyncJobError"),
    "GitHubEmptyRepositoryError": ("app.github.exceptions", "GitHubEmptyRepositoryError"),
    "GitHubError": ("app.github.exceptions", "GitHubError"),
    "GitHubIntegrationNotConfiguredError": (
        "app.github.exceptions",
        "GitHubIntegrationNotConfiguredError",
    ),
    "GitHubNotConnectedError": ("app.github.exceptions", "GitHubNotConnectedError"),
    "GitHubOAuthStateError": ("app.github.exceptions", "GitHubOAuthStateError"),
    "GitHubPermissionError": ("app.github.exceptions", "GitHubPermissionError"),
    "GitHubRateLimitError": ("app.github.exceptions", "GitHubRateLimitError"),
    "GitHubReconnectRequiredError": ("app.github.exceptions", "GitHubReconnectRequiredError"),
    "GitHubRepositoryNotAccessibleError": (
        "app.github.exceptions",
        "GitHubRepositoryNotAccessibleError",
    ),
    "GitHubResourceNotFoundError": ("app.github.exceptions", "GitHubResourceNotFoundError"),
    "GitHubSecretRedactionError": ("app.github.exceptions", "GitHubSecretRedactionError"),
    "GitHubSyncJobManager": ("app.github.job_manager", "GitHubSyncJobManager"),
    "GitHubSyncJobNotFoundError": ("app.github.exceptions", "GitHubSyncJobNotFoundError"),
    "GitHubSyncNotCancellableError": ("app.github.exceptions", "GitHubSyncNotCancellableError"),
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
