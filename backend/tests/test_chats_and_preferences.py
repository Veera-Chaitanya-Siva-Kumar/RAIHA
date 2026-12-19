"""Backend integration tests for Phase 3 General AI Chat, Project AI Chat & Settings routing."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.ai.core.model_policy import ModelPolicyConfig
from app.ai.core.registry import (
    ModelRegistry,
    ProviderRegistry,
    build_default_models,
)
from app.ai.core.router import ModelRouter
from app.ai.core.runtime import AIRuntime, InMemoryAIRateLimiter, get_ai_runtime
from app.api.v1.agents import get_agent_rag_service
from app.api.v1.chats import get_chat_rag_service
from app.api.v1.reports import get_report_rag_service
from app.main import app
from app.models.document import Document
from app.models.project import Project
from tests.conftest import register_and_login
from tests.test_agents import _ConversationalToolProvider, _StubRAGService
from tests.test_ai_router_and_streaming import FakeMockProvider


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _auth_token(client, email: str, full_name: str = "Phase3 User") -> str:
    data = register_and_login(client, full_name=full_name, email=email)
    return data["access_token"]


def _build_multi_provider_runtime(
    *,
    gemini_scripted: list[dict] | None = None,
    openai_scripted: list[dict] | None = None,
    gemini_configured: bool = True,
    openai_configured: bool = True,
    anthropic_configured: bool = False,
):
    gemini_spy = _ConversationalToolProvider(
        "gemini", configured=gemini_configured, scripted_responses=gemini_scripted
    )
    openai_spy = _ConversationalToolProvider(
        "openai", configured=openai_configured, scripted_responses=openai_scripted
    )
    anthropic_spy = _ConversationalToolProvider(
        "anthropic", configured=anthropic_configured
    )
    p_reg = ProviderRegistry()
    p_reg.register(gemini_spy)
    p_reg.register(openai_spy)
    p_reg.register(anthropic_spy)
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
    runtime = AIRuntime(
        provider_registry=p_reg,
        model_registry=m_reg,
        router=router,
        rate_limiter=InMemoryAIRateLimiter(max_requests_per_minute=200),
    )
    return runtime, {"gemini": gemini_spy, "openai": openai_spy, "anthropic": anthropic_spy}


def test_chats_endpoints_require_authentication(client):
    conv_id = uuid.uuid4()
    assert client.post("/api/v1/chats", json={"scope": "general"}).status_code == 401
    assert client.get("/api/v1/chats").status_code == 401
    assert client.get(f"/api/v1/chats/{conv_id}").status_code == 401
    assert (
        client.patch(f"/api/v1/chats/{conv_id}", json={"title": "Renamed"}).status_code
        == 401
    )
    assert client.delete(f"/api/v1/chats/{conv_id}").status_code == 401
    assert (
        client.post(f"/api/v1/chats/{conv_id}/messages", json={"content": "Hi"}).status_code
        == 401
    )


def test_general_chat_crud_multi_turn_tools_streaming_and_isolation(
    client, db_session: Session, monkeypatch
):
    from app.services import agent_tools

    # Step 1: scripted tool calls on Turn 2 (current_datetime + web_search + document_rag)
    doc_id = uuid.uuid4()
    stub_rag = _StubRAGService(doc_id=doc_id, project_id=uuid.uuid4())
    scripted = [
        {
            "content": "",
            "tool_calls": [
                {"id": "tc-dt", "name": "current_datetime", "arguments": {"timezone": "Asia/Kolkata"}},
                {"id": "tc-ws", "name": "web_search", "arguments": {"query": "FastAPI release notes", "max_results": 2}},
                {"id": "tc-rag", "name": "document_rag", "arguments": {"question": "Summarize SLA"}},
            ],
        },
        {"content": "## Combined Briefing\n\nVerified SLA [C1] alongside web updates [W1].", "tool_calls": []},
    ]
    runtime, spies = _build_multi_provider_runtime(gemini_scripted=scripted)

    async def _fake_web_search(arguments: dict, *, settings=None):
        query = str((arguments or {}).get("query") or "")
        return (
            {
                "status": "completed",
                "query": query,
                "results": [
                    {
                        "citation_id": "W1",
                        "title": "FastAPI Official Changelog",
                        "url": "https://fastapi.tiangolo.com/release-notes/",
                        "snippet": "Latest FastAPI improvements.",
                        "published_at": "2026-12-01",
                        "source_provider": "duckduckgo",
                    }
                ],
            },
            {"tool": "web_search", "status": "completed", "detail": "1 external web result", "duration_ms": 12},
            [
                {
                    "citation_id": "W1",
                    "title": "FastAPI Official Changelog",
                    "url": "https://fastapi.tiangolo.com/release-notes/",
                    "snippet": "Latest FastAPI improvements.",
                    "published_at": "2026-12-01",
                    "source_provider": "duckduckgo",
                }
            ],
        )

    monkeypatch.setattr(agent_tools, "execute_web_search_tool", _fake_web_search)
    app.dependency_overrides[get_ai_runtime] = lambda: runtime
    app.dependency_overrides[get_chat_rag_service] = lambda: stub_rag

    try:
        token_a = _auth_token(client, "gen-chat-a@example.com", "General User A")
        token_b = _auth_token(client, "gen-chat-b@example.com", "General User B")

        # Create General Chat with ZERO documents uploaded
        create_res = client.post(
            "/api/v1/chats",
            json={"scope": "general", "timezone": "Asia/Kolkata"},
            headers=_headers(token_a),
        )
        assert create_res.status_code == 201
        conv = create_res.json()
        conv_id = conv["id"]
        assert conv["scope"] == "general"
        assert conv["timezone"] == "Asia/Kolkata"

        # Turn 1: general question (uses remaining default mock response after scripted consumes?
        # Wait: let's pop scripted in Turn 2! Actually turn 1 consumes scripted[0] if scripted is non-empty,
        # so let's send Turn 1 WITH the scripted multi-tool call, OR verify tool_calls directly!)
        t1 = client.post(
            f"/api/v1/chats/{conv_id}/messages",
            json={"content": "What is today's date, latest FastAPI release, and SLA summary?"},
            headers=_headers(token_a),
        )
        assert t1.status_code == 200
        body1 = t1.json()
        assert body1["conversation"]["message_count"] == 2
        assert body1["conversation"]["title"].startswith("What is today")
        asst1 = body1["assistant_message"]
        assert asst1["status"] == "completed"
        assert set(asst1["tools_used"]) == {"current_datetime", "web_search", "document_rag"}
        assert len(asst1["citations"]) == 1
        assert asst1["citations"][0]["citation_id"] == "C1"
        assert len(asst1["web_sources"]) == 1
        assert asst1["web_sources"][0]["citation_id"] == "W1"
        assert asst1["web_sources"][0]["published_at"] == "2026-12-01"

        # Turn 2: general follow-up without docs -> receives prior messages for context continuity
        t2 = client.post(
            f"/api/v1/chats/{conv_id}/messages",
            json={"content": "Explain why FastAPI uses Pydantic v2."},
            headers=_headers(token_a),
        )
        assert t2.status_code == 200
        last_req = spies["gemini"].recorded_requests[-1]
        assert len(last_req["messages"]) == 3
        assert last_req["messages"][2] == ("user", "Explain why FastAPI uses Pydantic v2.")

        # Turn 3: SSE streaming endpoint with web search disabled
        with client.stream(
            "POST",
            f"/api/v1/chats/{conv_id}/messages/stream",
            json={
                "content": "Give one concise recommendation.",
                "use_external_web_search": False,
            },
            headers=_headers(token_a),
        ) as sse_res:
            assert sse_res.status_code == 200
            raw_sse = "".join(sse_res.iter_text())
        assert "event: conversation_start" in raw_sse
        assert "event: content_delta" in raw_sse
        assert "event: message_complete" in raw_sse

        # Rename & Search
        patch_res = client.patch(
            f"/api/v1/chats/{conv_id}",
            json={"title": "FastAPI Architecture Thread"},
            headers=_headers(token_a),
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["title"] == "FastAPI Architecture Thread"

        list_match = client.get(
            "/api/v1/chats?scope=general&search=FastAPI",
            headers=_headers(token_a),
        ).json()
        assert list_match["total"] == 1
        assert list_match["items"][0]["id"] == conv_id
        assert list_match["items"][0]["message_count"] == 6

        list_miss = client.get(
            "/api/v1/chats?scope=general&search=NonexistentTopicXYZ",
            headers=_headers(token_a),
        ).json()
        assert list_miss["total"] == 0

        # Detail restoration check
        detail = client.get(f"/api/v1/chats/{conv_id}", headers=_headers(token_a))
        assert detail.status_code == 200
        assert detail.json()["total_messages"] == 6

        # Cross-user ownership enforcement -> 403
        for method, url in (
            ("GET", f"/api/v1/chats/{conv_id}"),
            ("PATCH", f"/api/v1/chats/{conv_id}"),
            ("DELETE", f"/api/v1/chats/{conv_id}"),
            ("POST", f"/api/v1/chats/{conv_id}/messages"),
        ):
            kw = {"json": {"title": "Hack"} if method == "PATCH" else {"content": "Hack"}} if method in ("PATCH", "POST") else {}
            assert client.request(method, url, headers=_headers(token_b), **kw).status_code == 403

        # Delete conversation
        assert client.delete(f"/api/v1/chats/{conv_id}", headers=_headers(token_a)).status_code == 204
        assert client.get("/api/v1/chats?scope=general", headers=_headers(token_a)).json()["total"] == 0
    finally:
        app.dependency_overrides.pop(get_ai_runtime, None)
        app.dependency_overrides.pop(get_chat_rag_service, None)


def test_project_chat_scope_persistence_and_cross_project_isolation(
    client, db_session: Session, monkeypatch
):
    from app.services import agent_tools

    token_a = _auth_token(client, "proj-chat-a@example.com", "Proj User A")
    token_b = _auth_token(client, "proj-chat-b@example.com", "Proj User B")

    proj_a = client.post(
        "/api/v1/projects",
        json={"name": "Apollo Core", "description": "Mission critical core"},
        headers=_headers(token_a),
    ).json()
    proj_b = client.post(
        "/api/v1/projects",
        json={"name": "Hermes Edge", "description": "Edge gateway"},
        headers=_headers(token_a),
    ).json()

    # Seed documents inside PostgreSQL belonging to Project A and Project B
    from app.models.user import User

    user_a = db_session.query(User).filter(User.email == "proj-chat-a@example.com").one()
    doc_a = Document(
        owner_id=user_a.id,
        project_id=uuid.UUID(proj_a["id"]),
        filename="apollo-spec.pdf",
        original_filename="apollo-spec.pdf",
        storage_path="docs/apollo-spec.pdf",
        file_type="pdf",
        mime_type="application/pdf",
        file_size=1024,
        processing_status="completed",
        embedding_status="completed",
    )
    doc_b = Document(
        owner_id=user_a.id,
        project_id=uuid.UUID(proj_b["id"]),
        filename="hermes-secret.pdf",
        original_filename="hermes-secret.pdf",
        storage_path="docs/hermes-secret.pdf",
        file_type="pdf",
        mime_type="application/pdf",
        file_size=1024,
        processing_status="completed",
        embedding_status="completed",
    )
    db_session.add_all([doc_a, doc_b])
    db_session.commit()

    stub_rag = _StubRAGService(doc_id=doc_a.id, project_id=uuid.UUID(proj_a["id"]))
    scripted = [
        {
            "content": "",
            "tool_calls": [
                {"id": "tc-rag", "name": "document_rag", "arguments": {"question": "Apollo SLA"}},
                {"id": "tc-ws", "name": "web_search", "arguments": {"query": "Apollo standard"}},
            ],
        },
        {"content": "Apollo internal SLA [C1] verified with web standard [W1].", "tool_calls": []},
    ]
    runtime, _ = _build_multi_provider_runtime(gemini_scripted=scripted)

    async def _fake_web_search(arguments: dict, *, settings=None):
        query = str((arguments or {}).get("query") or "")
        return (
            {
                "status": "completed",
                "query": query,
                "results": [
                    {
                        "citation_id": "W1",
                        "title": "External Benchmark Spec",
                        "url": "https://example.org/spec",
                        "snippet": "Benchmark summary.",
                        "published_at": "2026-10-15",
                    }
                ],
            },
            {"tool": "web_search", "status": "completed", "detail": "1 external result", "duration_ms": 8},
            [
                {
                    "citation_id": "W1",
                    "title": "External Benchmark Spec",
                    "url": "https://example.org/spec",
                    "snippet": "Benchmark summary.",
                    "published_at": "2026-10-15",
                }
            ],
        )

    monkeypatch.setattr(agent_tools, "execute_web_search_tool", _fake_web_search)
    app.dependency_overrides[get_ai_runtime] = lambda: runtime
    app.dependency_overrides[get_chat_rag_service] = lambda: stub_rag

    try:
        # Project scope requires project_id
        assert (
            client.post("/api/v1/chats", json={"scope": "project"}, headers=_headers(token_a)).status_code
            == 400
        )
        # User B cannot create a project chat in User A's project
        assert (
            client.post(
                "/api/v1/chats",
                json={"scope": "project", "project_id": proj_a["id"]},
                headers=_headers(token_b),
            ).status_code
            == 403
        )
        # Cross-project document mismatch rejected
        assert (
            client.post(
                "/api/v1/chats",
                json={
                    "scope": "project",
                    "project_id": proj_a["id"],
                    "document_id": str(doc_b.id),
                },
                headers=_headers(token_a),
            ).status_code
            == 400
        )

        # Create 2 separate project chats inside Apollo Core
        c1 = client.post(
            "/api/v1/chats",
            json={"scope": "project", "project_id": proj_a["id"], "title": "Thread One"},
            headers=_headers(token_a),
        ).json()
        c2 = client.post(
            "/api/v1/chats",
            json={"scope": "project", "project_id": proj_a["id"], "title": "Thread Two"},
            headers=_headers(token_a),
        ).json()

        listed_a = client.get(
            f"/api/v1/chats?scope=project&project_id={proj_a['id']}",
            headers=_headers(token_a),
        ).json()
        assert listed_a["total"] == 2
        # Project B does NOT see Project A's chats
        assert (
            client.get(
                f"/api/v1/chats?scope=project&project_id={proj_b['id']}",
                headers=_headers(token_a),
            ).json()["total"]
            == 0
        )

        # Send Turn 1 in Thread One -> RAG pinned strictly to proj_a and web_sources separate
        turn1 = client.post(
            f"/api/v1/chats/{c1['id']}/messages",
            json={"content": "Summarize Apollo SLA and compare with external standard."},
            headers=_headers(token_a),
        )
        assert turn1.status_code == 200
        msg1 = turn1.json()["assistant_message"]
        assert stub_rag.calls[-1]["project_id"] == uuid.UUID(proj_a["id"])
        assert len(msg1["citations"]) == 1
        assert len(msg1["web_sources"]) == 1

        # Cross-project document override in message rejected (400)
        assert (
            client.post(
                f"/api/v1/chats/{c1['id']}/messages",
                json={"content": "Leak doc B", "document_id": str(doc_b.id)},
                headers=_headers(token_a),
            ).status_code
            == 400
        )

        # Turn 2 follow-up succeeds and preserves multi-turn state
        turn2 = client.post(
            f"/api/v1/chats/{c1['id']}/messages",
            json={"content": "Elaborate on the fallback strategy."},
            headers=_headers(token_a),
        )
        assert turn2.status_code == 200
        assert turn2.json()["conversation"]["message_count"] == 4
        assert c2["title"] == "Thread Two"
    finally:
        app.dependency_overrides.pop(get_ai_runtime, None)
        app.dependency_overrides.pop(get_chat_rag_service, None)


def test_settings_provider_model_defaults_apply_across_chats_agents_and_reports(
    client, db_session: Session
):
    stub_rag = _StubRAGService(doc_id=uuid.uuid4(), project_id=uuid.uuid4())
    runtime, spies = _build_multi_provider_runtime(
        gemini_configured=True,
        openai_configured=True,
        anthropic_configured=False,
    )
    app.dependency_overrides[get_ai_runtime] = lambda: runtime
    app.dependency_overrides[get_chat_rag_service] = lambda: stub_rag
    app.dependency_overrides[get_agent_rag_service] = lambda: stub_rag
    app.dependency_overrides[get_report_rag_service] = lambda: stub_rag

    try:
        token = _auth_token(client, "settings-routing@example.com", "Settings Routing User")

        # 1. Save Settings preferred AI provider/model = openai / openai-gpt-4o-mini
        pref_res = client.patch(
            "/api/v1/settings/preferences",
            json={
                "preferred_ai_provider": "openai",
                "preferred_ai_model": "openai-gpt-4o-mini",
            },
            headers=_headers(token),
        )
        assert pref_res.status_code == 200
        assert pref_res.json()["preferred_ai_provider"] == "openai"
        assert pref_res.json()["preferred_ai_model"] == "openai-gpt-4o-mini"

        # 2. General AI Chat uses Settings default -> routes to OpenAI!
        chat = client.post(
            "/api/v1/chats",
            json={"scope": "general"},
            headers=_headers(token),
        ).json()
        chat_turn = client.post(
            f"/api/v1/chats/{chat['id']}/messages",
            json={"content": "Hello via saved Settings default"},
            headers=_headers(token),
        )
        assert chat_turn.status_code == 200
        assert chat_turn.json()["assistant_message"]["provider"] == "openai"
        assert len(spies["openai"].recorded_requests) >= 1

        # 3. Explicit chat override overrides Settings default -> routes to Gemini!
        override_turn = client.post(
            f"/api/v1/chats/{chat['id']}/messages",
            json={
                "content": "Hello via explicit Gemini override",
                "provider": "gemini",
                "model": "gemini-3.8-flash",
            },
            headers=_headers(token),
        )
        assert override_turn.status_code == 200
        assert override_turn.json()["assistant_message"]["provider"] == "gemini"
        assert len(spies["gemini"].recorded_requests) >= 1

        # 4. Agent with no explicit provider/model uses Settings default (openai)
        agent = client.post(
            "/api/v1/agents",
            json={
                "name": "Default Routed Agent",
                "agent_type": "general",
                "system_prompt": "Answer clearly.",
                "enabled_tools": [],
            },
            headers=_headers(token),
        ).json()
        agent_exec = client.post(
            f"/api/v1/agents/{agent['id']}/execute",
            json={"task_input": "Verify active model"},
            headers=_headers(token),
        )
        assert agent_exec.status_code == 200
        assert agent_exec.json()["provider"] == "openai"

        # 5. Report generation with no explicit provider/model uses Settings default (openai)
        openai_count_before_report = len(spies["openai"].recorded_requests)
        rep = client.post(
            "/api/v1/reports/generate",
            json={
                "title": "Settings Routing Report",
                "category": "general_ai",
                "instructions": "Brief executive overview.",
            },
            headers=_headers(token),
        )
        assert rep.status_code == 201
        assert rep.json()["status"] == "completed"
        assert rep.json()["provider"] == "openai"
        assert len(spies["openai"].recorded_requests) > openai_count_before_report

        # 6. Unavailable provider explicit override fails cleanly without silent fallback
        bad_turn = client.post(
            f"/api/v1/chats/{chat['id']}/messages",
            json={
                "content": "Should fail honestly",
                "provider": "anthropic",
                "model": "claude-sonnet-4",
            },
            headers=_headers(token),
        )
        assert bad_turn.status_code in (400, 503)
    finally:
        app.dependency_overrides.pop(get_ai_runtime, None)
        app.dependency_overrides.pop(get_chat_rag_service, None)
        app.dependency_overrides.pop(get_agent_rag_service, None)
        app.dependency_overrides.pop(get_report_rag_service, None)


def test_semantic_search_tool_uses_results_schema(db_session: Session, monkeypatch):
    import asyncio
    from app.ai.search.schemas import SemanticSearchHit, SemanticSearchResponse
    from app.models.user import User
    from app.services import agent_tools

    fake_user = User(
        id=uuid.uuid4(),
        email="sem-tool@example.com",
        full_name="Sem Tool",
        hashed_password="x",
        role="member",
        is_active=True,
    )
    doc_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    chunk_id = uuid.uuid4()

    class _StubSearchService:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def search(self, db, *, request, user):
            return SemanticSearchResponse(
                results=[
                    SemanticSearchHit(
                        chunk_id=chunk_id,
                        document_id=doc_id,
                        document_name="security-policy.pdf",
                        file_type="pdf",
                        project_id=proj_id,
                        chunk_index=1,
                        content="Zero-trust RBAC and TLS 1.3 required.",
                        score=0.93,
                        page_numbers=[2],
                        start_char=0,
                        end_char=38,
                        token_count_estimate=8,
                    )
                ],
                total=1,
                limit=5,
                model="gemini-embedding-001",
                dimensions=1536,
            )

    monkeypatch.setattr(agent_tools, "SemanticSearchService", _StubSearchService)
    excerpt, trace, citations = asyncio.run(
        agent_tools.execute_semantic_search_tool(
            db_session,
            query="security checks",
            limit=5,
            user=fake_user,
            project_id=proj_id,
        )
    )
    assert excerpt is not None and "Zero-trust RBAC" in excerpt
    assert trace["status"] == "completed"
    assert len(citations) == 1
    assert citations[0]["citation_id"] == "S1"
    assert citations[0]["document_name"] == "security-policy.pdf"
