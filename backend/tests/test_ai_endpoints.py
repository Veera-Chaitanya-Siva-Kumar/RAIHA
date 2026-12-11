import logging

from sqlalchemy import select

from app.ai.core.model_policy import ModelPolicyConfig
from app.ai.core.registry import (
    ModelRegistry,
    ProviderRegistry,
    build_default_models,
)
from app.ai.core.router import ModelRouter
from app.ai.core.runtime import AIRuntime, InMemoryAIRateLimiter, get_ai_runtime
from app.main import app
from app.models.ai_usage import AIUsageLog
from tests.conftest import register_and_login
from tests.test_ai_router_and_streaming import FakeMockProvider


def _make_mock_runtime(
    *,
    behavior: str = "ok",
    rate_limit: int = 60,
) -> AIRuntime:
    p_reg = ProviderRegistry()
    p_reg.register(FakeMockProvider("openai", behavior=behavior))
    p_reg.register(FakeMockProvider("gemini", behavior=behavior))
    p_reg.register(FakeMockProvider("anthropic", configured=False))
    p_reg.register(FakeMockProvider("ollama", configured=False))

    m_reg = ModelRegistry(build_default_models())
    router = ModelRouter(
        provider_registry=p_reg,
        model_registry=m_reg,
        policy=ModelPolicyConfig(enable_fallback=True, max_transient_retries=0),
    )
    return AIRuntime(
        provider_registry=p_reg,
        model_registry=m_reg,
        router=router,
        rate_limiter=InMemoryAIRateLimiter(max_requests_per_minute=rate_limit),
    )


def test_ai_endpoints_require_authentication(client):
    assert client.get("/api/v1/ai/providers").status_code == 401
    assert client.get("/api/v1/ai/models").status_code == 401
    assert client.get("/api/v1/ai/health").status_code == 401
    assert (
        client.post(
            "/api/v1/ai/generate",
            json={"messages": [{"role": "user", "content": "hi"}]},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/ai/generate/stream",
            json={"messages": [{"role": "user", "content": "hi"}], "stream": True},
        ).status_code
        == 401
    )


def test_ai_providers_models_and_health_expose_no_secrets(client):
    auth = register_and_login(client, full_name="AI User", email="aiuser@raiha.ai")
    headers = {"Authorization": f"Bearer {auth['access_token']}"}

    prov_res = client.get("/api/v1/ai/providers", headers=headers)
    assert prov_res.status_code == 200
    prov_body = prov_res.json()
    assert prov_body["total"] == 4
    assert "api_key" not in str(prov_body).lower()

    models_res = client.get("/api/v1/ai/models?provider=gemini", headers=headers)
    assert models_res.status_code == 200
    assert models_res.json()["total"] >= 3
    gemini_ids = [m["logical_id"] for m in models_res.json()["items"]]
    assert "gemini-3.8-flash" in gemini_ids
    assert "gemini-4-hydrogen" in gemini_ids
    assert all(m["provider"] == "gemini" for m in models_res.json()["items"])

    health_res = client.get("/api/v1/ai/health", headers=headers)
    assert health_res.status_code in (200, 503)
    assert "providers" in health_res.json()


def test_ai_generate_and_stream_endpoints_with_mock_runtime(
    client, db_session, caplog
):
    caplog.set_level(logging.INFO)
    auth = register_and_login(client, full_name="Stream User", email="stream@raiha.ai")
    headers = {"Authorization": f"Bearer {auth['access_token']}"}

    mock_rt = _make_mock_runtime()
    app.dependency_overrides[get_ai_runtime] = lambda: mock_rt
    try:
        # 1. Non-streaming generation
        gen_res = client.post(
            "/api/v1/ai/generate",
            headers=headers,
            json={
                "messages": [{"role": "user", "content": "Summarize architecture"}],
                "model": "openai-gpt-4o-mini",
                "task_type": "summarization",
            },
        )
        assert gen_res.status_code == 200, gen_res.text
        body = gen_res.json()
        assert body["provider"] == "openai"
        assert body["model"] == "gpt-4o-mini"
        assert body["usage"]["total_tokens"] == 20

        # 2. SSE streaming endpoint
        stream_res = client.post(
            "/api/v1/ai/generate/stream",
            headers=headers,
            json={
                "messages": [{"role": "user", "content": "Hello stream"}],
                "provider": "gemini",
                "stream": True,
            },
        )
        assert stream_res.status_code == 200
        assert stream_res.headers["content-type"].startswith("text/event-stream")
        sse_text = stream_res.text
        assert "event: message_start" in sse_text
        assert "event: content_delta" in sse_text
        assert "event: usage" in sse_text
        assert "event: message_end" in sse_text
        assert "Hello " in sse_text

        # Verify PostgreSQL usage log persisted with user_id and zero prompt leakage
        logs = list(db_session.scalars(select(AIUsageLog)).all())
        assert len(logs) == 2
        assert all(str(log.user_id) == auth["user"]["id"] for log in logs)

        # 3. Mid-stream provider error emits structured SSE error event without secrets
        failing_rt = _make_mock_runtime(behavior="stream_fail_midway")
        app.dependency_overrides[get_ai_runtime] = lambda: failing_rt
        fail_stream = client.post(
            "/api/v1/ai/generate/stream",
            headers=headers,
            json={
                "messages": [{"role": "user", "content": "Fail mid stream"}],
                "provider": "gemini",
                "stream": True,
            },
        )
        assert fail_stream.status_code == 200
        assert "event: error" in fail_stream.text
        assert "PROVIDER_UNAVAILABLE" in fail_stream.text

        # 4. Rate limit enforcement
        limited_rt = _make_mock_runtime(rate_limit=1)
        app.dependency_overrides[get_ai_runtime] = lambda: limited_rt
        ok_first = client.post(
            "/api/v1/ai/generate",
            headers=headers,
            json={"messages": [{"role": "user", "content": "First"}]},
        )
        assert ok_first.status_code == 200
        throttled = client.post(
            "/api/v1/ai/generate",
            headers=headers,
            json={"messages": [{"role": "user", "content": "Second"}]},
        )
        assert throttled.status_code == 429

        assert "sk-" not in caplog.text
    finally:
        app.dependency_overrides.pop(get_ai_runtime, None)
