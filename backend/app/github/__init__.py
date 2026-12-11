"""RAIHA GitHub Intelligence package (Milestone 1: Auth, Token Vault & Discovery)."""

from app.github.client import AsyncGitHubClient, redact_github_secrets
from app.github.exceptions import (
    GitHubDuplicateRepositoryError,
    GitHubError,
    GitHubIntegrationNotConfiguredError,
    GitHubNotConnectedError,
    GitHubOAuthStateError,
    GitHubPermissionError,
    GitHubRateLimitError,
    GitHubReconnectRequiredError,
    GitHubResourceNotFoundError,
    GitHubUpstreamError,
    GitHubVaultError,
)
from app.github.vault import GitHubTokenVault, parse_encryption_keyring

__all__ = [
    "AsyncGitHubClient",
    "GitHubDuplicateRepositoryError",
    "GitHubError",
    "GitHubIntegrationNotConfiguredError",
    "GitHubNotConnectedError",
    "GitHubOAuthStateError",
    "GitHubPermissionError",
    "GitHubRateLimitError",
    "GitHubReconnectRequiredError",
    "GitHubResourceNotFoundError",
    "GitHubTokenVault",
    "GitHubUpstreamError",
    "GitHubVaultError",
    "parse_encryption_keyring",
    "redact_github_secrets",
]
