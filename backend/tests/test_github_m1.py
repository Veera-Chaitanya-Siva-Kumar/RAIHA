"""Comprehensive mocked tests for RAIHA GitHub Intelligence Milestone 1."""

from __future__ import annotations

import base64
import hashlib
import os
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.github import get_github_service
from app.core.config import Settings
from app.github.client import AsyncGitHubClient, redact_github_secrets
from app.github.exceptions import GitHubVaultError
from app.github.service import GitHubIntegrationService
from app.github.vault import GitHubTokenVault, parse_encryption_keyring
from app.main import app
from app.models.github import GitHubConnection, GitHubOAuthState, GitHubRepository
from tests.conftest import register_and_login


def _make_b64_key(seed: int = 1) -> str:
    raw = bytes([(seed + i) % 256 for i in range(32)])
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class _FakeGitHubHandler:
    """Deterministic MockTransport responder for GitHub App OAuth + REST endpoints."""

    def __init__(self) -> None:
        self.token_calls: list[dict[str, str]] = []
        self.revoke_calls: list[dict[str, str]] = []
        self.next_exchange_result: dict = {
            "access_token": "ghu_initial_access_token_123456",
            "refresh_token": "ghr_initial_refresh_token_123456",
            "expires_in": 28800,
            "refresh_token_expires_in": 15811200,
            "token_type": "bearer",
            "scope": "",
        }
        self.next_refresh_result: dict = {
            "access_token": "ghu_rotated_access_token_999999",
            "refresh_token": "ghr_rotated_refresh_token_999999",
            "expires_in": 28800,
            "refresh_token_expires_in": 15811200,
            "token_type": "bearer",
            "scope": "",
        }
        self.fail_revocation = False
        self.rate_limit_remaining: int | None = None
        self.simulate_401_on_api = False
        self.fail_refresh = False
        self.inaccessible_repos: set[str] = set()
        self.remote_repos: list[dict] = [
            {
                "id": 1001,
                "full_name": "acme-ai/raiha-core",
                "name": "raiha-core",
                "owner": {"login": "acme-ai"},
                "description": "Enterprise AI operating system core",
                "html_url": "https://github.com/acme-ai/raiha-core",
                "default_branch": "main",
                "private": True,
                "language": "Python",
                "visibility": "private",
            },
            {
                "id": 1002,
                "full_name": "acme-ai/raiha-web",
                "name": "raiha-web",
                "owner": {"login": "acme-ai"},
                "description": "Monochrome enterprise console",
                "html_url": "https://github.com/acme-ai/raiha-web",
                "default_branch": "main",
                "private": False,
                "language": "TypeScript",
                "visibility": "public",
            },
            {
                "id": 1003,
                "full_name": "acme-ai/vector-ops",
                "name": "vector-ops",
                "owner": {"login": "acme-ai"},
                "description": "Qdrant indexing helpers",
                "html_url": "https://github.com/acme-ai/vector-ops",
                "default_branch": "develop",
                "private": True,
                "language": "Go",
                "visibility": "private",
            },
        ]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path

        if path == "/login/oauth/access_token":
            body_text = request.content.decode("utf-8")
            parsed = {k: v[0] for k, v in parse_qs(body_text).items()}
            self.token_calls.append(parsed)
            if parsed.get("grant_type") == "refresh_token":
                if self.fail_refresh:
                    return httpx.Response(200, json={"error": "bad_refresh_token"})
                return httpx.Response(200, json=self.next_refresh_result)
            return httpx.Response(200, json=self.next_exchange_result)

        if path.startswith("/applications/") and path.endswith("/token") and request.method == "DELETE":
            self.revoke_calls.append({"path": path})
            if self.fail_revocation:
                return httpx.Response(500, json={"message": "upstream failure"})
            return httpx.Response(204)

        if self.rate_limit_remaining == 0:
            return httpx.Response(
                403,
                headers={"Retry-After": "12", "X-RateLimit-Remaining": "0"},
                json={"message": "API rate limit exceeded"},
            )

        if self.simulate_401_on_api:
            return httpx.Response(401, json={"message": "Bad credentials"})

        if path == "/user":
            return httpx.Response(
                200,
                json={
                    "id": 4242,
                    "login": "octo-architect",
                    "avatar_url": "https://avatars.githubusercontent.com/u/4242?v=4",
                },
            )

        if path == "/user/installations":
            return httpx.Response(
                200,
                json={
                    "total_count": 1,
                    "installations": [
                        {
                            "id": 77701,
                            "repository_selection": "selected",
                            "permissions": {
                                "metadata": "read",
                                "contents": "read",
                            },
                        }
                    ],
                },
            )

        if path == "/user/installations/77701/repositories":
            page = int(request.url.params.get("page", "1"))
            if page == 1:
                return httpx.Response(
                    200,
                    headers={
                        "Link": '<https://api.github.com/user/installations/77701/repositories?page=2>; rel="next"'
                    },
                    json={"repositories": self.remote_repos[:2]},
                )
            return httpx.Response(200, json={"repositories": self.remote_repos[2:]})

        if path.startswith("/repos/"):
            full_name = path[len("/repos/") :]
            if full_name in self.inaccessible_repos:
                return httpx.Response(404, json={"message": "Not Found"})
            for repo in self.remote_repos:
                if repo["full_name"].lower() == full_name.lower():
                    return httpx.Response(200, json=repo)
            return httpx.Response(404, json={"message": "Not Found"})

        return httpx.Response(404, json={"message": f"Unhandled mock path: {path}"})


def _build_github_settings(vault_key: str | None = None) -> Settings:
    return Settings(
        database_url="postgresql+psycopg://raiha:test@localhost:5433/raiha_test",
        jwt_secret_key="test-jwt-secret-distinct-from-vault-key-999999",
        github_app_client_id="Iv1.testclient1234",
        github_app_client_secret=SecretStr("test-github-app-client-secret-xyz"),
        github_app_slug="raiha-intelligence-test",
        github_app_callback_url="http://127.0.0.1:8000/api/v1/github/oauth/callback",
        github_frontend_redirect_url="http://localhost:3000/github-analysis",
        github_token_encryption_key=SecretStr(vault_key or f"k1:{_make_b64_key(11)}"),
    )


@pytest.fixture()
def github_mock_harness(client: TestClient):
    handler = _FakeGitHubHandler()
    settings = _build_github_settings()
    async_client = AsyncGitHubClient(
        api_base_url=settings.github_api_base_url,
        oauth_base_url=settings.github_oauth_base_url,
        transport=httpx.MockTransport(handler),
    )
    service = GitHubIntegrationService(settings=settings, client=async_client)
    app.dependency_overrides[get_github_service] = lambda: service
    yield client, service, handler, settings
    app.dependency_overrides.pop(get_github_service, None)


# ---------------------------------------------------------------------------
# 1. Vault Encryption, Rotation, Startup Validation & Secret Redaction Tests
# ---------------------------------------------------------------------------


def test_vault_roundtrip_wrong_key_aad_and_rotation():
    user_a = uuid.uuid4()
    user_b = uuid.uuid4()
    k1 = _make_b64_key(5)
    k2 = _make_b64_key(25)

    vault_v1 = GitHubTokenVault(f"k1:{k1}")
    envelope_v1 = vault_v1.encrypt(
        "ghu_super_secret_token",
        user_id=user_a,
        purpose="github_access_token",
    )
    assert envelope_v1.startswith("v1:k1:")
    assert "ghu_super_secret_token" not in envelope_v1

    assert (
        vault_v1.decrypt(envelope_v1, user_id=user_a, purpose="github_access_token")
        == "ghu_super_secret_token"
    )

    # Wrong user AAD binding must fail
    with pytest.raises(GitHubVaultError):
        vault_v1.decrypt(envelope_v1, user_id=user_b, purpose="github_access_token")

    # Wrong purpose AAD binding must fail
    with pytest.raises(GitHubVaultError):
        vault_v1.decrypt(envelope_v1, user_id=user_a, purpose="github_refresh_token")

    # Wrong key must fail
    vault_other = GitHubTokenVault(f"k1:{_make_b64_key(99)}")
    with pytest.raises(GitHubVaultError):
        vault_other.decrypt(envelope_v1, user_id=user_a, purpose="github_access_token")

    # Key rotation: k2 primary, k1 legacy
    vault_rotated = GitHubTokenVault(f"k2:{k2},k1:{k1}")
    assert (
        vault_rotated.decrypt(envelope_v1, user_id=user_a, purpose="github_access_token")
        == "ghu_super_secret_token"
    )
    envelope_v2 = vault_rotated.encrypt(
        "ghu_new_rotated_token",
        user_id=user_a,
        purpose="github_access_token",
    )
    assert envelope_v2.startswith("v1:k2:")
    assert (
        vault_rotated.decrypt(envelope_v2, user_id=user_a, purpose="github_access_token")
        == "ghu_new_rotated_token"
    )


def test_settings_rejects_invalid_or_jwt_reused_encryption_key():
    jwt_secret = "a-32-byte-secret-key-for-testing-!"
    jwt_digest_b64 = base64.urlsafe_b64encode(
        hashlib.sha256(jwt_secret.encode("utf-8")).digest()
    ).decode("ascii")

    with pytest.raises(ValidationError, match="JWT_SECRET_KEY"):
        Settings(
            database_url="postgresql+psycopg://u:p@localhost:5433/db",
            jwt_secret_key=jwt_secret,
            github_token_encryption_key=SecretStr(f"k1:{jwt_digest_b64}"),
        )

    with pytest.raises(ValueError):
        parse_encryption_keyring("too-short-not-32-bytes")

    with pytest.raises(ValidationError, match="HTTPS"):
        Settings(
            database_url="postgresql+psycopg://u:p@localhost:5433/db",
            jwt_secret_key=jwt_secret,
            github_api_base_url="http://api.github.com",
        )


def test_redact_github_secrets():
    raw = (
        "Failed calling GitHub with Bearer ghu_abcdef1234567890 "
        "and github_pat_1234567890_secret and Basic dXNlcjpwYXNz"
    )
    redacted = redact_github_secrets(raw)
    assert "ghu_abcdef1234567890" not in redacted
    assert "github_pat_1234567890_secret" not in redacted
    assert "dXNlcjpwYXNz" not in redacted
    assert "[REDACTED_GITHUB_TOKEN]" in redacted


# ---------------------------------------------------------------------------
# 2. Unconfigured Server & Trusted Redirect Tests
# ---------------------------------------------------------------------------


def test_unconfigured_github_returns_safe_status_and_503_on_oauth_start(client: TestClient):
    auth = register_and_login(
        client, full_name="Alice Dev", email="alice-unconf@example.com"
    )
    headers = _auth_headers(auth["access_token"])

    unconfigured_settings = Settings(
        database_url="postgresql+psycopg://raiha:test@localhost:5433/raiha_test",
        jwt_secret_key="test-jwt-secret-distinct-key-99999999",
        github_app_client_id=None,
        github_app_client_secret=None,
        github_token_encryption_key=None,
    )
    app.dependency_overrides[get_github_service] = lambda: GitHubIntegrationService(
        settings=unconfigured_settings
    )
    try:
        conn_res = client.get("/api/v1/github/connection", headers=headers)
        assert conn_res.status_code == 200
        assert conn_res.json()["connected"] is False

        start_res = client.post("/api/v1/github/oauth/start", headers=headers)
        assert start_res.status_code == 503
    finally:
        app.dependency_overrides.pop(get_github_service, None)


# ---------------------------------------------------------------------------
# 3. Full PKCE OAuth Flow, Single-Use State Replay/Expiry & Token Security
# ---------------------------------------------------------------------------


def test_oauth_flow_pkce_encrypted_storage_and_single_use_replay_prevention(
    github_mock_harness, db_session: Session
):
    client, _, handler, _ = github_mock_harness
    auth = register_and_login(client, full_name="Alice", email="alice-oauth@example.com")
    headers = _auth_headers(auth["access_token"])

    start_res = client.post("/api/v1/github/oauth/start", headers=headers)
    assert start_res.status_code == 200, start_res.text
    authorize_url = start_res.json()["authorize_url"]
    parsed_url = urlparse(authorize_url)
    params = parse_qs(parsed_url.query)

    assert parsed_url.path == "/login/oauth/authorize"
    assert params["client_id"] == ["Iv1.testclient1234"]
    assert params["code_challenge_method"] == ["S256"]
    assert "scope" not in params  # Least-privilege GitHub App user auth (no broad OAuth repo scope)
    raw_state = params["state"][0]

    # DB holds only SHA-256 hash + encrypted verifier
    db_state = db_session.execute(select(GitHubOAuthState)).scalar_one()
    assert db_state.state_hash != raw_state
    assert db_state.state_hash == hashlib.sha256(raw_state.encode("utf-8")).hexdigest()
    assert db_state.consumed_at is None

    # Execute callback (do not follow external localhost:3000 redirect in TestClient)
    cb_res = client.get(
        "/api/v1/github/oauth/callback",
        params={"code": "oauth-code-123", "state": raw_state},
        follow_redirects=False,
    )
    assert cb_res.status_code == 302
    assert cb_res.headers["location"] == "http://localhost:3000/github-analysis?github_status=connected"

    # Confirm PKCE code_verifier was forwarded during token exchange
    assert len(handler.token_calls) == 1
    assert "code_verifier" in handler.token_calls[0]
    expected_challenge = (
        base64.urlsafe_b64encode(
            hashlib.sha256(handler.token_calls[0]["code_verifier"].encode("utf-8")).digest()
        )
        .rstrip(b"=")
        .decode("ascii")
    )
    assert expected_challenge == params["code_challenge"][0]

    # DB connection holds encrypted tokens, never plaintext tokens
    db_session.expire_all()
    conn_row = db_session.execute(select(GitHubConnection)).scalar_one()
    assert conn_row.github_username == "octo-architect"
    assert conn_row.encrypted_access_token is not None
    assert "ghu_initial_access_token_123456" not in conn_row.encrypted_access_token
    assert conn_row.encrypted_refresh_token is not None
    assert "ghr_initial_refresh_token_123456" not in conn_row.encrypted_refresh_token

    # Connection API never exposes encrypted/plaintext tokens
    conn_res = client.get("/api/v1/github/connection", headers=headers)
    assert conn_res.status_code == 200
    body = conn_res.json()
    assert body["connected"] is True
    assert body["github_username"] == "octo-architect"
    assert body["permissions"] == {"metadata": "read", "contents": "read", "installation_count": 1}
    assert "ghu_" not in conn_res.text
    assert "encrypted_" not in conn_res.text

    # Replaying the exact same state MUST fail and redirect with error
    replay_res = client.get(
        "/api/v1/github/oauth/callback",
        params={"code": "oauth-code-123", "state": raw_state},
        follow_redirects=False,
    )
    assert replay_res.status_code == 302
    assert "github_status=error" in replay_res.headers["location"]
    assert "invalid_or_expired_state" in replay_res.headers["location"]


def test_oauth_expired_state_and_user_denial_redirect_safely(
    github_mock_harness, db_session: Session
):
    client, _, _, _ = github_mock_harness
    auth = register_and_login(client, full_name="Bob", email="bob-exp@example.com")
    headers = _auth_headers(auth["access_token"])

    # 1. Expired state rejected
    start_res = client.post("/api/v1/github/oauth/start", headers=headers)
    raw_state_1 = parse_qs(urlparse(start_res.json()["authorize_url"]).query)["state"][0]
    row = db_session.execute(select(GitHubOAuthState)).scalar_one()
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db_session.commit()

    expired_res = client.get(
        "/api/v1/github/oauth/callback",
        params={"code": "code-1", "state": raw_state_1},
        follow_redirects=False,
    )
    assert expired_res.status_code == 302
    assert "github_status=error" in expired_res.headers["location"]

    # 2. User clicks Deny on GitHub
    start_res_2 = client.post("/api/v1/github/oauth/start", headers=headers)
    raw_state_2 = parse_qs(urlparse(start_res_2.json()["authorize_url"]).query)["state"][0]
    denied_res = client.get(
        "/api/v1/github/oauth/callback",
        params={"error": "access_denied", "state": raw_state_2},
        follow_redirects=False,
    )
    assert denied_res.status_code == 302
    assert (
        denied_res.headers["location"]
        == "http://localhost:3000/github-analysis?github_status=error&reason=access_denied"
    )


# ---------------------------------------------------------------------------
# 4. Discovery Pagination, Token Refresh, Rate Limit, Selection & Ownership
# ---------------------------------------------------------------------------


def test_remote_repo_discovery_selection_ownership_and_disconnect(
    github_mock_harness, db_session: Session
):
    client, _, handler, _ = github_mock_harness
    alice = register_and_login(client, full_name="Alice", email="alice-repos@example.com")
    bob = register_and_login(client, full_name="Bob", email="bob-repos@example.com")
    alice_headers = _auth_headers(alice["access_token"])
    bob_headers = _auth_headers(bob["access_token"])

    # Connect Alice
    start_res = client.post("/api/v1/github/oauth/start", headers=alice_headers)
    raw_state = parse_qs(urlparse(start_res.json()["authorize_url"]).query)["state"][0]
    client.get(
        "/api/v1/github/oauth/callback",
        params={"code": "code-alice", "state": raw_state},
        follow_redirects=False,
    )

    # Remote repositories aggregates multi-page GitHub installation results
    remote_res = client.get(
        "/api/v1/github/remote-repositories",
        params={"page": 1, "per_page": 2},
        headers=alice_headers,
    )
    assert remote_res.status_code == 200
    remote_json = remote_res.json()
    assert remote_json["total"] == 3
    assert remote_json["has_next"] is True
    assert len(remote_json["items"]) == 2
    assert remote_json["installation_count"] == 1

    # Search filter works
    search_res = client.get(
        "/api/v1/github/remote-repositories",
        params={"search": "vector"},
        headers=alice_headers,
    )
    assert search_res.status_code == 200
    assert [r["full_name"] for r in search_res.json()["items"]] == ["acme-ai/vector-ops"]

    # Register valid repository
    sel_res = client.post(
        "/api/v1/github/repositories",
        json={"full_name": "acme-ai/raiha-core"},
        headers=alice_headers,
    )
    assert sel_res.status_code == 201, sel_res.text
    repo_id = sel_res.json()["id"]
    assert sel_res.json()["default_branch"] == "main"

    # Duplicate active registration -> 409
    dup_res = client.post(
        "/api/v1/github/repositories",
        json={"full_name": "acme-ai/raiha-core"},
        headers=alice_headers,
    )
    assert dup_res.status_code == 409

    # Nonexistent / inaccessible repo -> 404
    missing_res = client.post(
        "/api/v1/github/repositories",
        json={"full_name": "acme-ai/nonexistent-secret"},
        headers=alice_headers,
    )
    assert missing_res.status_code == 404

    # Invalid full_name format / traversal -> 422
    bad_input = client.post(
        "/api/v1/github/repositories",
        json={"full_name": "../etc/passwd"},
        headers=alice_headers,
    )
    assert bad_input.status_code == 422

    # Already imported flag flips cleanly in remote discovery
    remote_after = client.get(
        "/api/v1/github/remote-repositories",
        params={"search": "raiha-core"},
        headers=alice_headers,
    )
    assert remote_after.json()["items"][0]["already_imported"] is True

    # Cross-user ownership enforcement: Bob sees 0 repos and gets 403 deleting Alice's repo
    bob_list = client.get("/api/v1/github/repositories", headers=bob_headers)
    assert bob_list.status_code == 200
    assert bob_list.json()["total"] == 0

    bob_delete = client.delete(f"/api/v1/github/repositories/{repo_id}", headers=bob_headers)
    assert bob_delete.status_code == 403

    # Alice sees 1 repo and can delete it
    alice_list = client.get("/api/v1/github/repositories", headers=alice_headers)
    assert alice_list.json()["total"] == 1
    assert client.delete(f"/api/v1/github/repositories/{repo_id}", headers=alice_headers).status_code == 204
    assert client.get("/api/v1/github/repositories", headers=alice_headers).json()["total"] == 0

    # Rate limit surfaced safely with Retry-After
    handler.rate_limit_remaining = 0
    rl_res = client.get("/api/v1/github/remote-repositories", headers=alice_headers)
    assert rl_res.status_code == 429
    assert rl_res.headers.get("retry-after") == "12"
    handler.rate_limit_remaining = None

    # Disconnect succeeds and purges tokens EVEN when remote GitHub revocation returns 500
    handler.fail_revocation = True
    del_conn_res = client.delete("/api/v1/github/connection", headers=alice_headers)
    assert del_conn_res.status_code == 204
    assert len(handler.revoke_calls) == 1

    db_session.expire_all()
    conn_row = db_session.execute(select(GitHubConnection)).scalar_one_or_none()
    assert conn_row is None

    status_after = client.get("/api/v1/github/connection", headers=alice_headers)
    assert status_after.status_code == 200
    assert status_after.json()["connected"] is False


def test_transparent_token_refresh_and_reconnect_required_on_revocation(
    github_mock_harness, db_session: Session
):
    client, service, handler, _ = github_mock_harness
    auth = register_and_login(client, full_name="Cara", email="cara-refresh@example.com")
    headers = _auth_headers(auth["access_token"])

    start_res = client.post("/api/v1/github/oauth/start", headers=headers)
    raw_state = parse_qs(urlparse(start_res.json()["authorize_url"]).query)["state"][0]
    client.get(
        "/api/v1/github/oauth/callback",
        params={"code": "code-cara", "state": raw_state},
        follow_redirects=False,
    )

    # Simulate expiring access token (<120s left)
    conn_row = db_session.execute(select(GitHubConnection)).scalar_one()
    old_cipher = conn_row.encrypted_access_token
    conn_row.token_expires_at = datetime.now(timezone.utc) + timedelta(seconds=30)
    db_session.commit()

    # Discovery transparently refreshes token and succeeds
    res = client.get("/api/v1/github/remote-repositories", headers=headers)
    assert res.status_code == 200
    assert len(handler.token_calls) == 2
    assert handler.token_calls[1]["grant_type"] == "refresh_token"

    db_session.expire_all()
    conn_row = db_session.execute(select(GitHubConnection)).scalar_one()
    assert conn_row.encrypted_access_token != old_cipher
    assert conn_row.reconnect_required is False

    # Now simulate revoked access & rejected refresh token -> 401 reconnect_required
    handler.simulate_401_on_api = True
    handler.fail_refresh = True
    failed_res = client.get("/api/v1/github/remote-repositories", headers=headers)
    assert failed_res.status_code == 401

    status_res = client.get("/api/v1/github/connection", headers=headers)
    assert status_res.status_code == 200
    assert status_res.json()["connected"] is False
    assert status_res.json()["reconnect_required"] is True
