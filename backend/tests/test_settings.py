"""Backend API, validation & security tests for Phase 2.6 Settings Workspace."""

from __future__ import annotations

from app.ai.core.model_policy import ModelPolicyConfig
from app.ai.core.registry import (
    ModelRegistry,
    ProviderRegistry,
    build_default_models,
)
from app.ai.core.router import ModelRouter
from app.ai.core.runtime import AIRuntime, InMemoryAIRateLimiter, get_ai_runtime
from app.main import app
from tests.conftest import register_and_login
from tests.test_ai_router_and_streaming import FakeMockProvider


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _auth_token(client, email: str, full_name: str = "Settings User") -> str:
    return register_and_login(client, full_name=full_name, email=email)["access_token"]


def _make_runtime() -> AIRuntime:
    p_reg = ProviderRegistry()
    p_reg.register(FakeMockProvider("openai", configured=True, behavior="ok"))
    p_reg.register(FakeMockProvider("gemini", configured=True, behavior="ok"))
    p_reg.register(FakeMockProvider("anthropic", configured=False))
    p_reg.register(FakeMockProvider("ollama", configured=False))

    m_reg = ModelRegistry(build_default_models())
    router = ModelRouter(
        provider_registry=p_reg,
        model_registry=m_reg,
        policy=ModelPolicyConfig(
            default_provider="gemini",
            default_model="gemini-3.8-flash",
            enable_fallback=False,
            max_transient_retries=0,
        ),
    )
    return AIRuntime(
        provider_registry=p_reg,
        model_registry=m_reg,
        router=router,
        rate_limiter=InMemoryAIRateLimiter(max_requests_per_minute=100),
    )


def test_settings_endpoints_require_authentication(client):
    assert client.get("/api/v1/settings").status_code == 401
    assert client.patch("/api/v1/settings/profile", json={"full_name": "Updated Name"}).status_code == 401
    assert client.patch("/api/v1/settings/preferences", json={"theme_preference": "light"}).status_code == 401
    assert (
        client.post(
            "/api/v1/settings/security/password",
            json={"current_password": "OldPassword1", "new_password": "NewPassword2"},
        ).status_code
        == 401
    )


def test_settings_profile_preferences_security_and_system_info(client):
    runtime = _make_runtime()
    app.dependency_overrides[get_ai_runtime] = lambda: runtime
    try:
        tok_a = _auth_token(client, "settings-a@example.com", "Alice Original")
        _ = _auth_token(client, "settings-b@example.com", "Bob Existing")

        # 1. Initial GET hydrates safe profile, defaults, and system info without secrets
        res = client.get("/api/v1/settings", headers=_headers(tok_a))
        assert res.status_code == 200
        body = res.json()
        assert body["profile"]["email"] == "settings-a@example.com"
        assert "hashed_password" not in body["profile"]
        assert body["preferences"]["theme_preference"] == "dark"
        assert body["preferences"]["in_app_notifications_enabled"] is True
        assert body["system_info"]["database_status"] == "connected"
        assert body["system_info"]["configured_providers_count"] == 2
        assert body["system_info"]["total_providers_count"] == 4
        assert body["system_info"]["email_delivery_configured"] is False

        # 2. Profile updates & duplicate email protection
        prof_res = client.patch(
            "/api/v1/settings/profile",
            json={"full_name": "Alice Updated", "email": "ALICE.UPDATED@example.com"},
            headers=_headers(tok_a),
        )
        assert prof_res.status_code == 200
        assert prof_res.json()["full_name"] == "Alice Updated"
        assert prof_res.json()["email"] == "alice.updated@example.com"

        assert (
            client.patch(
                "/api/v1/settings/profile",
                json={"email": "settings-b@example.com"},
                headers=_headers(tok_a),
            ).status_code
            == 409
        )

        # 3. AI & Appearance & Notification Preferences validation + persistence
        # Unconfigured provider rejected
        assert (
            client.patch(
                "/api/v1/settings/preferences",
                json={"preferred_ai_provider": "anthropic"},
                headers=_headers(tok_a),
            ).status_code
            == 400
        )
        # Unknown model rejected
        assert (
            client.patch(
                "/api/v1/settings/preferences",
                json={"preferred_ai_model": "nonexistent-model"},
                headers=_headers(tok_a),
            ).status_code
            == 404
        )
        # Mismatched provider/model rejected
        assert (
            client.patch(
                "/api/v1/settings/preferences",
                json={"preferred_ai_provider": "openai", "preferred_ai_model": "gemini-3.8-flash"},
                headers=_headers(tok_a),
            ).status_code
            == 400
        )

        # Valid preferences update
        pref_res = client.patch(
            "/api/v1/settings/preferences",
            json={
                "preferred_ai_provider": "gemini",
                "preferred_ai_model": "gemini-3.8-flash",
                "theme_preference": "light",
                "in_app_notifications_enabled": False,
                "document_status_alerts": True,
                "agent_completion_alerts": False,
            },
            headers=_headers(tok_a),
        )
        assert pref_res.status_code == 200
        pref = pref_res.json()
        assert pref["preferred_ai_provider"] == "gemini"
        assert pref["preferred_ai_model"] == "gemini-3.8-flash"
        assert pref["theme_preference"] == "light"
        assert pref["in_app_notifications_enabled"] is False
        assert pref["agent_completion_alerts"] is False

        # Verify persisted on subsequent GET
        reloaded = client.get("/api/v1/settings", headers=_headers(tok_a)).json()
        assert reloaded["preferences"]["preferred_ai_model"] == "gemini-3.8-flash"
        assert reloaded["preferences"]["theme_preference"] == "light"

        # 4. Password change validation & login verification
        assert (
            client.post(
                "/api/v1/settings/security/password",
                json={
                    "current_password": "WrongPassword9",
                    "new_password": "NewSecurePassword2",
                },
                headers=_headers(tok_a),
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/v1/settings/security/password",
                json={
                    "current_password": "RaihaSecure123",
                    "new_password": "RaihaSecure123",
                },
                headers=_headers(tok_a),
            ).status_code
            == 400
        )
        pw_ok = client.post(
            "/api/v1/settings/security/password",
            json={
                "current_password": "RaihaSecure123",
                "new_password": "UpdatedRaihaPass99",
            },
            headers=_headers(tok_a),
        )
        assert pw_ok.status_code == 200

        # Old password rejected, new password accepted
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "alice.updated@example.com", "password": "RaihaSecure123"},
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"email": "alice.updated@example.com", "password": "UpdatedRaihaPass99"},
            ).status_code
            == 200
        )
    finally:
        app.dependency_overrides.pop(get_ai_runtime, None)
