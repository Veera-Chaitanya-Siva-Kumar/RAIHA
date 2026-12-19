"""Business logic for RAIHA GitHub Intelligence Milestone 1.

Handles GitHub App PKCE user-to-server OAuth, single-use state tracking,
AES-256-GCM token vault encryption/refresh/revocation, installation repository
discovery, and user-owned repository registration.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, TypeVar
from urllib.parse import urlencode, urlparse, urlunparse

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.github.client import (
    AsyncGitHubClient,
    GitHubRemoteRepoRecord,
    GitHubTokenExchangeResult,
    redact_github_secrets,
)
from app.github.exceptions import (
    GitHubDuplicateRepositoryError,
    GitHubError,
    GitHubIntegrationNotConfiguredError,
    GitHubNotConnectedError,
    GitHubOAuthStateError,
    GitHubPermissionError,
    GitHubReconnectRequiredError,
    GitHubResourceNotFoundError,
    GitHubVaultError,
)
from app.github.schemas import (
    GitHubConnectionResponse,
    GitHubOAuthStartResponse,
    GitHubRemoteRepositoryItem,
    GitHubRemoteRepositoryListResponse,
    GitHubRepositoryListResponse,
    GitHubRepositoryResponse,
)
from app.github.cleanup import GitHubBlobCleanupManager
from app.github.vault import GitHubTokenVault
from app.models.github import (
    GitHubConnection,
    GitHubOAuthState,
    GitHubRepository,
    GitHubRepositoryFile,
)
from app.models.user import User

logger = logging.getLogger("raiha.github.service")

_T = TypeVar("_T")
_TOKEN_REFRESH_MARGIN = timedelta(seconds=120)
_SAFE_REASON_RE = re.compile(r"[^a-z0-9_]+")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _sanitize_reason(reason: str) -> str:
    cleaned = _SAFE_REASON_RE.sub("_", reason.lower()).strip("_")
    return cleaned[:64] or "oauth_failed"


class GitHubIntegrationService:
    """Service layer for GitHub App authentication, token vault, and repository selection."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        client: AsyncGitHubClient | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.client = client or AsyncGitHubClient(
            api_base_url=self.settings.github_api_base_url,
            oauth_base_url=self.settings.github_oauth_base_url,
            timeout_seconds=self.settings.github_request_timeout_seconds,
            http_max_retries=self.settings.github_sync_http_max_retries,
            http_retry_base_seconds=self.settings.github_sync_http_retry_base_seconds,
            http_retry_max_sleep_seconds=self.settings.github_sync_http_retry_max_sleep_seconds,
        )

    def _require_oauth_configured(self) -> tuple[str, str, GitHubTokenVault]:
        client_id = self.settings.github_app_client_id
        secret = (
            self.settings.github_app_client_secret.get_secret_value()
            if self.settings.github_app_client_secret is not None
            else None
        )
        vault_raw = (
            self.settings.github_token_encryption_key.get_secret_value()
            if self.settings.github_token_encryption_key is not None
            else None
        )
        if not client_id or not secret or not vault_raw:
            raise GitHubIntegrationNotConfiguredError()
        return client_id, secret, GitHubTokenVault(vault_raw)

    def _build_app_install_url(self) -> str | None:
        slug = self.settings.github_app_slug
        if not slug:
            return None
        base = self.settings.github_oauth_base_url.rstrip("/")
        return f"{base}/apps/{slug}/installations/new"

    def build_trusted_frontend_redirect_url(
        self,
        *,
        status_value: str,
        reason: str | None = None,
    ) -> str:
        """Build an allowlisted redirect back to RAIHA's GitHub Analysis UI."""
        raw_target = self.settings.github_frontend_redirect_url.strip()
        parsed = urlparse(raw_target)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise GitHubError(
                "Configured GITHUB_FRONTEND_REDIRECT_URL is invalid.",
                status_code=500,
                code="GITHUB_REDIRECT_MISCONFIGURED",
            )
        if parsed.username or parsed.password:
            raise GitHubError(
                "Configured GITHUB_FRONTEND_REDIRECT_URL must not contain credentials.",
                status_code=500,
                code="GITHUB_REDIRECT_MISCONFIGURED",
            )

        origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
        allowed_origins = {o.rstrip("/") for o in self.settings.cors_origin_list}
        hostname = (parsed.hostname or "").lower()
        if origin not in allowed_origins and hostname not in {"localhost", "127.0.0.1"}:
            raise GitHubError(
                "Configured GITHUB_FRONTEND_REDIRECT_URL origin is not allowlisted in CORS_ORIGINS.",
                status_code=500,
                code="GITHUB_REDIRECT_UNTRUSTED",
            )

        safe_status = "connected" if status_value == "connected" else "error"
        query_params: dict[str, str] = {"github_status": safe_status}
        if safe_status == "error" and reason:
            query_params["reason"] = _sanitize_reason(reason)

        safe_path = parsed.path or "/github-analysis"
        return urlunparse(
            (parsed.scheme, parsed.netloc, safe_path, "", urlencode(query_params), "")
        )

    def oauth_start(self, db: Session, current_user: User) -> GitHubOAuthStartResponse:
        """Create a single-use PKCE/state authorization challenge and return GitHub App URL."""
        client_id, _, vault = self._require_oauth_configured()

        now = _utcnow()
        expires_at = now + timedelta(seconds=self.settings.github_oauth_state_ttl_seconds)
        raw_state = secrets.token_urlsafe(32)
        state_hash = _sha256_hex(raw_state)
        code_verifier = secrets.token_urlsafe(48)
        code_challenge = _pkce_challenge(code_verifier)

        encrypted_verifier = vault.encrypt(
            code_verifier,
            user_id=current_user.id,
            purpose="oauth_pkce_verifier",
        )

        # Prune stale unconsumed OAuth challenges for this user to keep the table compact.
        db.execute(
            delete(GitHubOAuthState).where(
                GitHubOAuthState.user_id == current_user.id,
                GitHubOAuthState.expires_at < now,
            )
        )

        db.add(
            GitHubOAuthState(
                user_id=current_user.id,
                state_hash=state_hash,
                code_verifier_encrypted=encrypted_verifier,
                expires_at=expires_at,
            )
        )
        db.commit()

        query = urlencode(
            {
                "client_id": client_id,
                "redirect_uri": self.settings.github_app_callback_url,
                "state": raw_state,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        oauth_base = self.settings.github_oauth_base_url.rstrip("/")
        return GitHubOAuthStartResponse(
            authorize_url=f"{oauth_base}/login/oauth/authorize?{query}",
            expires_at=expires_at,
            auth_provider="github_app",
        )

    async def oauth_callback(
        self,
        db: Session,
        *,
        code: str | None,
        state: str | None,
        error: str | None = None,
        installation_id: int | None = None,
    ) -> GitHubConnectionResponse:
        """Validate/consume OAuth state atomically, exchange code, and store encrypted tokens."""
        client_id, client_secret, vault = self._require_oauth_configured()

        if not state or not state.strip():
            raise GitHubOAuthStateError(
                "Missing GitHub authorization state parameter.",
                reason="missing_state",
            )

        now = _utcnow()
        state_hash = _sha256_hex(state.strip())
        claimed_id = db.execute(
            update(GitHubOAuthState)
            .where(
                GitHubOAuthState.state_hash == state_hash,
                GitHubOAuthState.consumed_at.is_(None),
                GitHubOAuthState.expires_at > now,
            )
            .values(consumed_at=now)
            .returning(GitHubOAuthState.id)
        ).scalar_one_or_none()

        if claimed_id is None:
            db.rollback()
            raise GitHubOAuthStateError(
                "GitHub authorization state is invalid, expired, or already used.",
                reason="invalid_or_expired_state",
            )

        # Persist state consumption immediately so replays are impossible even on downstream failure.
        db.commit()
        oauth_state = db.get(GitHubOAuthState, claimed_id)
        if oauth_state is None:
            raise GitHubOAuthStateError(reason="invalid_state")

        if error:
            raise GitHubOAuthStateError(
                "GitHub authorization was cancelled or denied.",
                reason=error,
            )

        if not code or not code.strip():
            raise GitHubOAuthStateError(
                "Missing GitHub authorization code.",
                reason="missing_code",
            )

        code_verifier = vault.decrypt(
            oauth_state.code_verifier_encrypted,
            user_id=oauth_state.user_id,
            purpose="oauth_pkce_verifier",
        )

        token_result = await self.client.exchange_code_for_tokens(
            client_id=client_id,
            client_secret=client_secret,
            code=code.strip(),
            redirect_uri=self.settings.github_app_callback_url,
            code_verifier=code_verifier,
        )

        profile = await self.client.get_authenticated_user(
            access_token=token_result.access_token
        )

        resolved_installation_id = installation_id
        permissions_metadata: dict[str, object] = {}
        try:
            installations = await self.client.list_user_installations(
                access_token=token_result.access_token
            )
            if installations:
                chosen = next(
                    (
                        inst
                        for inst in installations
                        if resolved_installation_id is not None
                        and inst.installation_id == resolved_installation_id
                    ),
                    installations[0],
                )
                resolved_installation_id = chosen.installation_id
                permissions_metadata = {
                    **chosen.permissions,
                    "installation_count": len(installations),
                }
        except GitHubError as exc:
            logger.info(
                "GitHub installation discovery deferred during OAuth callback: %s",
                redact_github_secrets(exc.code),
            )

        connection = self._persist_connection_tokens(
            db=db,
            vault=vault,
            user_id=oauth_state.user_id,
            github_user_id=profile.github_user_id,
            github_username=profile.github_username,
            avatar_url=profile.avatar_url,
            token_result=token_result,
            installation_id=resolved_installation_id,
            permissions_metadata=permissions_metadata,
        )
        return self._to_connection_response(connection)

    def _persist_connection_tokens(
        self,
        *,
        db: Session,
        vault: GitHubTokenVault,
        user_id: uuid.UUID,
        github_user_id: int,
        github_username: str,
        avatar_url: str | None,
        token_result: GitHubTokenExchangeResult,
        installation_id: int | None,
        permissions_metadata: dict[str, object],
    ) -> GitHubConnection:
        now = _utcnow()
        encrypted_access = vault.encrypt(
            token_result.access_token,
            user_id=user_id,
            purpose="github_access_token",
        )
        encrypted_refresh = (
            vault.encrypt(
                token_result.refresh_token,
                user_id=user_id,
                purpose="github_refresh_token",
            )
            if token_result.refresh_token
            else None
        )
        token_expires_at = (
            now + timedelta(seconds=token_result.expires_in)
            if token_result.expires_in is not None
            else None
        )
        refresh_expires_at = (
            now + timedelta(seconds=token_result.refresh_token_expires_in)
            if token_result.refresh_token_expires_in is not None
            else None
        )

        connection = db.execute(
            select(GitHubConnection).where(GitHubConnection.user_id == user_id)
        ).scalar_one_or_none()

        if connection is None:
            connection = GitHubConnection(
                user_id=user_id,
                github_user_id=github_user_id,
                github_username=github_username,
                avatar_url=avatar_url,
                auth_provider="github_app",
                encrypted_access_token=encrypted_access,
                encrypted_refresh_token=encrypted_refresh,
                token_expires_at=token_expires_at,
                refresh_token_expires_at=refresh_expires_at,
                permissions_metadata=permissions_metadata,
                installation_id=installation_id,
                is_active=True,
                reconnect_required=False,
                last_error_code=None,
            )
            db.add(connection)
        else:
            account_changed = (
                connection.github_user_id is not None
                and connection.github_user_id != github_user_id
            )
            connection.github_user_id = github_user_id
            connection.github_username = github_username
            connection.avatar_url = avatar_url
            connection.auth_provider = "github_app"
            connection.encrypted_access_token = encrypted_access
            connection.encrypted_refresh_token = encrypted_refresh
            connection.token_expires_at = token_expires_at
            connection.refresh_token_expires_at = refresh_expires_at
            connection.permissions_metadata = permissions_metadata
            connection.installation_id = installation_id
            connection.is_active = True
            connection.reconnect_required = False
            connection.last_error_code = None

            if account_changed:
                db.execute(
                    update(GitHubRepository)
                    .where(GitHubRepository.owner_id == user_id)
                    .values(is_accessible=False)
                )

        db.commit()
        db.refresh(connection)
        return connection

    def _to_connection_response(
        self, connection: GitHubConnection | None
    ) -> GitHubConnectionResponse:
        install_url = self._build_app_install_url()
        if connection is None:
            return GitHubConnectionResponse(
                connected=False,
                app_install_url=install_url,
            )

        if not connection.is_active or not connection.encrypted_access_token:
            return GitHubConnectionResponse(
                connected=False,
                github_username=connection.github_username if connection.reconnect_required else None,
                github_user_id=connection.github_user_id if connection.reconnect_required else None,
                auth_provider=connection.auth_provider if connection.reconnect_required else None,
                reconnect_required=connection.reconnect_required,
                app_install_url=install_url,
            )

        return GitHubConnectionResponse(
            connected=True,
            github_username=connection.github_username,
            github_user_id=connection.github_user_id,
            avatar_url=connection.avatar_url,
            auth_provider=connection.auth_provider,
            installation_id=connection.installation_id,
            permissions=dict(connection.permissions_metadata or {}),
            connected_at=connection.updated_at or connection.created_at,
            token_expires_at=connection.token_expires_at,
            reconnect_required=connection.reconnect_required,
            app_install_url=install_url,
        )

    def get_connection_status(
        self, db: Session, current_user: User
    ) -> GitHubConnectionResponse:
        connection = db.execute(
            select(GitHubConnection).where(GitHubConnection.user_id == current_user.id)
        ).scalar_one_or_none()
        return self._to_connection_response(connection)

    async def _refresh_connection_tokens(
        self,
        db: Session,
        connection: GitHubConnection,
        vault: GitHubTokenVault,
        client_id: str,
        client_secret: str,
    ) -> str:
        now = _utcnow()
        if (
            not connection.encrypted_refresh_token
            or (
                connection.refresh_token_expires_at is not None
                and connection.refresh_token_expires_at <= now
            )
        ):
            self._mark_reconnect_required(db, connection, code="refresh_token_unavailable")
            raise GitHubReconnectRequiredError()

        try:
            refresh_token = vault.decrypt(
                connection.encrypted_refresh_token,
                user_id=connection.user_id,
                purpose="github_refresh_token",
            )
            refreshed = await self.client.refresh_user_access_token(
                client_id=client_id,
                client_secret=client_secret,
                refresh_token=refresh_token,
            )
        except GitHubReconnectRequiredError:
            self._mark_reconnect_required(db, connection, code="refresh_rejected")
            raise
        except GitHubVaultError:
            self._mark_reconnect_required(db, connection, code="vault_decrypt_failed")
            raise GitHubReconnectRequiredError(
                "Stored GitHub credentials could not be unlocked. Please reconnect GitHub."
            )

        connection.encrypted_access_token = vault.encrypt(
            refreshed.access_token,
            user_id=connection.user_id,
            purpose="github_access_token",
        )
        if refreshed.refresh_token:
            connection.encrypted_refresh_token = vault.encrypt(
                refreshed.refresh_token,
                user_id=connection.user_id,
                purpose="github_refresh_token",
            )
        if refreshed.expires_in is not None:
            connection.token_expires_at = now + timedelta(seconds=refreshed.expires_in)
        if refreshed.refresh_token_expires_in is not None:
            connection.refresh_token_expires_at = now + timedelta(
                seconds=refreshed.refresh_token_expires_in
            )
        connection.reconnect_required = False
        connection.is_active = True
        connection.last_error_code = None
        db.commit()
        return refreshed.access_token

    @staticmethod
    def _mark_reconnect_required(
        db: Session, connection: GitHubConnection, *, code: str
    ) -> None:
        connection.is_active = False
        connection.reconnect_required = True
        connection.last_error_code = code[:64]
        # Store empty marker rather than NULL because encrypted_access_token is NOT NULL;
        # is_active=False and non-empty check prevent it from ever being used.
        connection.encrypted_access_token = ""
        connection.encrypted_refresh_token = None
        db.commit()

    def _require_connection(
        self, db: Session, user_id: uuid.UUID
    ) -> GitHubConnection:
        connection = db.execute(
            select(GitHubConnection).where(GitHubConnection.user_id == user_id)
        ).scalar_one_or_none()
        if connection is None:
            raise GitHubNotConnectedError()
        if connection.reconnect_required:
            raise GitHubReconnectRequiredError()
        if not connection.is_active or not connection.encrypted_access_token:
            raise GitHubNotConnectedError()
        return connection

    async def _run_with_valid_token(
        self,
        db: Session,
        user_id: uuid.UUID,
        operation: Callable[[GitHubConnection, str], Awaitable[_T]],
    ) -> _T:
        client_id, client_secret, vault = self._require_oauth_configured()
        connection = self._require_connection(db, user_id)
        now = _utcnow()

        needs_proactive_refresh = (
            connection.token_expires_at is not None
            and connection.token_expires_at <= now + _TOKEN_REFRESH_MARGIN
        )
        refreshed_already = False
        if needs_proactive_refresh:
            access_token = await self._refresh_connection_tokens(
                db, connection, vault, client_id, client_secret
            )
            refreshed_already = True
        else:
            try:
                access_token = vault.decrypt(
                    connection.encrypted_access_token or "",
                    user_id=user_id,
                    purpose="github_access_token",
                )
            except GitHubVaultError:
                self._mark_reconnect_required(db, connection, code="vault_decrypt_failed")
                raise GitHubReconnectRequiredError(
                    "Stored GitHub credentials could not be unlocked. Please reconnect GitHub."
                )

        try:
            return await operation(connection, access_token)
        except GitHubReconnectRequiredError:
            if refreshed_already or not connection.encrypted_refresh_token:
                self._mark_reconnect_required(db, connection, code="unauthorized")
                raise
            fresh_token = await self._refresh_connection_tokens(
                db, connection, vault, client_id, client_secret
            )
            return await operation(connection, fresh_token)

    async def _refresh_token_serialized(
        self,
        session_factory: sessionmaker[Session],
        user_id: uuid.UUID,
        *,
        stale_cipher: str | None = None,
    ) -> str:
        """Serialize single-use refresh-token rotation using row-level locking + double-check."""
        client_id, client_secret, vault = self._require_oauth_configured()
        with session_factory() as db:
            connection = (
                db.execute(
                    select(GitHubConnection)
                    .where(GitHubConnection.user_id == user_id)
                    .with_for_update()
                )
                .scalar_one_or_none()
            )
            if connection is None:
                raise GitHubNotConnectedError()
            if connection.reconnect_required:
                raise GitHubReconnectRequiredError()
            if not connection.is_active or not connection.encrypted_access_token:
                raise GitHubNotConnectedError()

            now = _utcnow()
            is_fresh = (
                connection.token_expires_at is None
                or connection.token_expires_at > now + _TOKEN_REFRESH_MARGIN
            )
            if stale_cipher is not None and connection.encrypted_access_token != stale_cipher and is_fresh:
                try:
                    return vault.decrypt(
                        connection.encrypted_access_token,
                        user_id=user_id,
                        purpose="github_access_token",
                    )
                except GitHubVaultError:
                    self._mark_reconnect_required(db, connection, code="vault_decrypt_failed")
                    raise GitHubReconnectRequiredError(
                        "Stored GitHub credentials could not be unlocked. Please reconnect GitHub."
                    )

            return await self._refresh_connection_tokens(
                db, connection, vault, client_id, client_secret
            )

    async def run_with_token_session_factory(
        self,
        session_factory: sessionmaker[Session],
        user_id: uuid.UUID,
        operation: Callable[[str], Awaitable[_T]],
    ) -> _T:
        """Execute a GitHub API operation without holding a DB session open across I/O."""
        _, _, vault = self._require_oauth_configured()
        stale_cipher: str | None = None
        needs_proactive_refresh = False
        access_token: str | None = None

        with session_factory() as db:
            connection = self._require_connection(db, user_id)
            now = _utcnow()
            stale_cipher = connection.encrypted_access_token
            needs_proactive_refresh = (
                connection.token_expires_at is not None
                and connection.token_expires_at <= now + _TOKEN_REFRESH_MARGIN
            )
            if not needs_proactive_refresh:
                try:
                    access_token = vault.decrypt(
                        stale_cipher,
                        user_id=user_id,
                        purpose="github_access_token",
                    )
                except GitHubVaultError:
                    self._mark_reconnect_required(db, connection, code="vault_decrypt_failed")
                    raise GitHubReconnectRequiredError(
                        "Stored GitHub credentials could not be unlocked. Please reconnect GitHub."
                    )

        if needs_proactive_refresh or access_token is None:
            access_token = await self._refresh_token_serialized(
                session_factory, user_id, stale_cipher=stale_cipher
            )
            refreshed_already = True
        else:
            refreshed_already = False

        try:
            return await operation(access_token)
        except GitHubReconnectRequiredError:
            if refreshed_already:
                with session_factory() as db:
                    conn = db.execute(
                        select(GitHubConnection).where(GitHubConnection.user_id == user_id)
                    ).scalar_one_or_none()
                    if conn is not None:
                        self._mark_reconnect_required(db, conn, code="unauthorized")
                raise
            fresh_token = await self._refresh_token_serialized(
                session_factory, user_id, stale_cipher=stale_cipher
            )
            return await operation(fresh_token)

    async def disconnect(self, db: Session, current_user: User) -> None:
        """Best-effort remote token revocation followed by complete local credential purge."""
        connection = db.execute(
            select(GitHubConnection).where(GitHubConnection.user_id == current_user.id)
        ).scalar_one_or_none()

        if connection is not None and connection.encrypted_access_token:
            client_id = self.settings.github_app_client_id
            secret = (
                self.settings.github_app_client_secret.get_secret_value()
                if self.settings.github_app_client_secret is not None
                else None
            )
            vault_raw = (
                self.settings.github_token_encryption_key.get_secret_value()
                if self.settings.github_token_encryption_key is not None
                else None
            )
            if client_id and secret and vault_raw:
                try:
                    vault = GitHubTokenVault(vault_raw)
                    access_token = vault.decrypt(
                        connection.encrypted_access_token,
                        user_id=current_user.id,
                        purpose="github_access_token",
                    )
                    await self.client.revoke_user_token(
                        client_id=client_id,
                        client_secret=secret,
                        access_token=access_token,
                    )
                except (GitHubError, Exception) as exc:
                    logger.warning(
                        "Best-effort GitHub token revocation skipped/failed: %s",
                        redact_github_secrets(type(exc).__name__),
                    )

        if connection is not None:
            db.delete(connection)

        db.execute(
            delete(GitHubOAuthState).where(GitHubOAuthState.user_id == current_user.id)
        )
        db.execute(
            update(GitHubRepository)
            .where(GitHubRepository.owner_id == current_user.id)
            .values(is_accessible=False)
        )
        db.commit()

    async def list_remote_repositories(
        self,
        db: Session,
        current_user: User,
        *,
        page: int = 1,
        per_page: int = 30,
        search: str | None = None,
    ) -> GitHubRemoteRepositoryListResponse:
        """Discover installation-scoped repositories authorized for the user's GitHub App token."""

        async def _fetch(
            connection: GitHubConnection, access_token: str
        ) -> tuple[list[GitHubRemoteRepoRecord], int]:
            installations = await self.client.list_user_installations(
                access_token=access_token
            )
            if installations and connection.installation_id is None:
                connection.installation_id = installations[0].installation_id
                connection.permissions_metadata = {
                    **installations[0].permissions,
                    "installation_count": len(installations),
                }
                db.commit()

            seen: dict[int, GitHubRemoteRepoRecord] = {}
            for installation in installations:
                repos = await self.client.list_installation_repositories(
                    access_token=access_token,
                    installation_id=installation.installation_id,
                )
                for repo in repos:
                    seen[repo.github_repo_id] = repo
            return list(seen.values()), len(installations)

        records, installation_count = await self._run_with_valid_token(
            db, current_user.id, _fetch
        )

        if search and search.strip():
            needle = search.strip().lower()
            records = [
                repo
                for repo in records
                if needle in repo.full_name.lower()
                or (repo.description and needle in repo.description.lower())
                or (repo.primary_language and needle in repo.primary_language.lower())
            ]

        records.sort(key=lambda r: r.full_name.lower())
        total = len(records)
        start = (page - 1) * per_page
        end = start + per_page
        sliced = records[start:end]

        imported_ids = set(
            db.execute(
                select(GitHubRepository.github_repo_id).where(
                    GitHubRepository.owner_id == current_user.id,
                    GitHubRepository.is_accessible.is_(True),
                )
            )
            .scalars()
            .all()
        )

        items = [
            GitHubRemoteRepositoryItem(
                github_repo_id=repo.github_repo_id,
                full_name=repo.full_name,
                owner_login=repo.owner_login,
                name=repo.name,
                description=repo.description,
                html_url=repo.html_url,
                default_branch=repo.default_branch,
                is_private=repo.is_private,
                primary_language=repo.primary_language,
                visibility=repo.visibility,
                already_imported=repo.github_repo_id in imported_ids,
            )
            for repo in sliced
        ]
        return GitHubRemoteRepositoryListResponse(
            items=items,
            page=page,
            per_page=per_page,
            total=total,
            has_next=end < total,
            installation_count=installation_count,
        )

    async def register_repository(
        self,
        db: Session,
        current_user: User,
        *,
        full_name: str,
    ) -> GitHubRepositoryResponse:
        """Verify GitHub repository access using the user's App token and save it locally."""

        async def _verify(
            connection: GitHubConnection, access_token: str
        ) -> tuple[uuid.UUID, GitHubRemoteRepoRecord]:
            repo_record = await self.client.get_repository(
                access_token=access_token,
                full_name=full_name,
            )
            return connection.id, repo_record

        connection_id, remote = await self._run_with_valid_token(
            db, current_user.id, _verify
        )

        existing = db.execute(
            select(GitHubRepository).where(
                GitHubRepository.owner_id == current_user.id,
                GitHubRepository.github_repo_id == remote.github_repo_id,
            )
        ).scalar_one_or_none()

        if existing is not None:
            if existing.is_accessible:
                raise GitHubDuplicateRepositoryError()
            existing.connection_id = connection_id
            existing.full_name = remote.full_name
            existing.owner_login = remote.owner_login
            existing.name = remote.name
            existing.description = remote.description
            existing.html_url = remote.html_url
            existing.default_branch = remote.default_branch
            existing.is_private = remote.is_private
            existing.primary_language = remote.primary_language
            existing.visibility = remote.visibility
            existing.is_accessible = True
            db.commit()
            db.refresh(existing)
            return GitHubRepositoryResponse.model_validate(existing)

        entity = GitHubRepository(
            owner_id=current_user.id,
            connection_id=connection_id,
            github_repo_id=remote.github_repo_id,
            full_name=remote.full_name,
            owner_login=remote.owner_login,
            name=remote.name,
            description=remote.description,
            html_url=remote.html_url,
            default_branch=remote.default_branch,
            is_private=remote.is_private,
            primary_language=remote.primary_language,
            visibility=remote.visibility,
            is_accessible=True,
        )
        db.add(entity)
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise GitHubDuplicateRepositoryError() from exc
        db.refresh(entity)
        return GitHubRepositoryResponse.model_validate(entity)

    def list_repositories(
        self, db: Session, current_user: User
    ) -> GitHubRepositoryListResponse:
        rows = (
            db.execute(
                select(GitHubRepository)
                .where(GitHubRepository.owner_id == current_user.id)
                .order_by(GitHubRepository.created_at.desc())
            )
            .scalars()
            .all()
        )
        items = [GitHubRepositoryResponse.model_validate(row) for row in rows]
        return GitHubRepositoryListResponse(items=items, total=len(items))

    def delete_repository(
        self, db: Session, current_user: User, *, repo_id: uuid.UUID
    ) -> None:
        entity = db.get(GitHubRepository, repo_id)
        if entity is None:
            raise GitHubResourceNotFoundError("Registered repository was not found.")
        if entity.owner_id != current_user.id:
            raise GitHubPermissionError(
                "You do not have permission to remove this repository."
            )

        storage_keys = [
            key
            for key in db.scalars(
                select(GitHubRepositoryFile.sanitized_storage_key).where(
                    GitHubRepositoryFile.repository_id == entity.id,
                    GitHubRepositoryFile.sanitized_storage_key.is_not(None),
                )
            ).all()
            if key
        ]
        # Clear composite active_sync_id FK pointer before cascade-deleting sync history
        entity.active_sync_id = None
        db.flush()
        db.delete(entity)
        if storage_keys:
            GitHubBlobCleanupManager.enqueue_keys(
                db,
                owner_id=current_user.id,
                repository_id=None,
                storage_keys=storage_keys,
                reason="repository_deleted",
                commit=False,
            )
        db.commit()
