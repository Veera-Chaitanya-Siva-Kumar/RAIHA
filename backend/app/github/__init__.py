"""RAIHA GitHub Intelligence package (Milestone 1: Auth, Token Vault & Discovery)."""

from app.github.client import AsyncGitHubClient, redact_github_secrets
from app.github.exceptions import (
    GitHubDuplicateRepositoryError,
    GitHubDuplicateSyncJobError,
    GitHubEmptyRepositoryError,
    GitHubError,
    GitHubIntegrationNotConfiguredError,
    GitHubNotConnectedError,
    GitHubOAuthStateError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubReconnectRequiredError,
    GitHubRepositoryNotAccessibleError,
    GitHubResourceNotFoundError,
    GitHubSyncJobNotFoundError,
    GitHubSyncNotCancellableError,
    GitHubUpstreamError,
    GitHubVaultError,
)
from app.github.job_manager import GitHubSyncJobManager
from app.github.sync_service import GitHubRepositorySyncService
from app.github.vault import GitHubTokenVault, parse_encryption_keyring
from app.github.worker import GitHubSyncWorker

__all__ = [
    "AsyncGitHubClient",
    "GitHubDuplicateRepositoryError",
    "GitHubDuplicateSyncJobError",
    "GitHubEmptyRepositoryError",
    "GitHubError",
    "GitHubIntegrationNotConfiguredError",
    "GitHubNotConnectedError",
    "GitHubOAuthStateError",
    "GitHubPermissionError",
    "GitHubRateLimitError",
    "GitHubReconnectRequiredError",
    "GitHubRepositoryNotAccessibleError",
    "GitHubRepositorySyncService",
    "GitHubResourceNotFoundError",
    "GitHubSyncJobManager",
    "GitHubSyncJobNotFoundError",
    "GitHubSyncNotCancellableError",
    "GitHubSyncWorker",
    "GitHubTokenVault",
    "GitHubUpstreamError",
    "GitHubVaultError",
    "parse_encryption_keyring",
    "redact_github_secrets",
]
