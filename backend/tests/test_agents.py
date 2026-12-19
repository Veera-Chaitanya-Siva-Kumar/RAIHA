"""Backend API, security, RAG-integration & execution tests for Phase 2.3 Agents workspace."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.ai.core.model_policy import ModelPolicyConfig
from app.ai.core.registry import (
    ModelRegistry,
    ProviderRegistry,
    build_default_models,
)
from app.ai.core.router import ModelRouter
from app.ai.core.runtime import AIRuntime, InMemoryAIRateLimiter, get_ai_runtime
from app.ai.rag.schemas import (
    CitationReference,
    CitationValidationReport,
    CitationValidationStatus,
    ContextBudgetReport,
    GroundingStatus,
    RAGAnswerResponse,
    RAGGenerationMetadata,
)
from app.ai.schemas.responses import AIUsageMetrics
from app.api.v1.agents import get_agent_rag_service
from app.main import app
from app.models.agent import AgentExecution
from app.models.document import Document
from app.models.project import Project
from tests.conftest import register_and_login
from tests.test_ai_router_and_streaming import FakeMockProvider


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _auth_token(client, email: str, full_name: str = "Agent User") -> str:
    data = register_and_login(client, full_name=full_name, email=email)
    return data["access_token"]


def _make_runtime(
    *,
    openai_behavior: str = "ok",
    gemini_behavior: str = "ok",
    gemini_configured: bool = True,
    openai_configured: bool = True,
) -> AIRuntime:
    p_reg = ProviderRegistry()
    p_reg.register(
        FakeMockProvider(
            "openai", configured=openai_configured, behavior=openai_behavior
        )
    )
    p_reg.register(
        FakeMockProvider(
            "gemini", configured=gemini_configured, behavior=gemini_behavior
        )
    )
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


class _StubRAGService:
    def __init__(self, doc_id: uuid.UUID, project_id: uuid.UUID) -> None:
        self.doc_id = doc_id
        self.project_id = project_id
        self.calls: list[dict] = []

    async def answer_question(self, db, *, request, user, request_id=None):
        self.calls.append(
            {
                "question": request.question,
                "project_id": request.project_id,
                "provider": request.provider,
                "model": request.model,
            }
        )
        return RAGAnswerResponse(
            question=request.question,
            answer="## Grounded Summary\n\nVerified fact from enterprise specification [C1].",
            insufficient_evidence=False,
            grounding_status=GroundingStatus.GROUNDED,
            claims=[],
            verified_citations=[
                CitationReference(
                    citation_id="C1",
                    document_id=self.doc_id,
                    document_name="architecture-spec.pdf",
                    file_type="pdf",
                    project_id=self.project_id,
                    chunk_id=uuid.uuid4(),
                    chunk_index=0,
                    page_numbers=[1],
                    start_char=0,
                    end_char=120,
                    similarity_score=0.91,
                )
            ],
            validation=CitationValidationReport(
                status=CitationValidationStatus.VALID,
                verified_citation_ids=["C1"],
            ),
            generation=RAGGenerationMetadata(
                provider="gemini",
                model="gemini-3.8-flash",
                logical_model="gemini-3.8-flash",
                request_id=request_id,
                latency_ms=42.5,
                finish_reason="STOP",
                usage=AIUsageMetrics(input_tokens=100, output_tokens=30, total_tokens=130),
            ),
            budget=ContextBudgetReport(
                max_context_tokens=4000,
                used_approximate_tokens=120,
                truncated_by_budget=False,
                retrieved_candidates_count=3,
                included_chunks_count=1,
                excluded_chunks_count=2,
            ),
        )


def test_agents_endpoints_require_authentication(client):
    agent_id = uuid.uuid4()
    exec_id = uuid.uuid4()
    assert client.get("/api/v1/agents/templates").status_code == 401
    assert client.get("/api/v1/agents/dashboard").status_code == 401
    assert client.get("/api/v1/agents").status_code == 401
    assert client.post("/api/v1/agents", json={"name": "A", "system_prompt": "Hi"}).status_code == 401
    assert client.get(f"/api/v1/agents/{agent_id}").status_code == 401
    assert client.patch(f"/api/v1/agents/{agent_id}", json={"name": "B"}).status_code == 401
    assert client.delete(f"/api/v1/agents/{agent_id}").status_code == 401
    assert client.post(f"/api/v1/agents/{agent_id}/execute", json={"task_input": "Run"}).status_code == 401
    assert client.get("/api/v1/agents/executions").status_code == 401
    assert client.get(f"/api/v1/agents/executions/{exec_id}").status_code == 401
    assert client.post(f"/api/v1/agents/executions/{exec_id}/cancel").status_code == 401


def test_templates_and_tools_metadata(client):
    token = _auth_token(client, "tpl-user@example.com")
    res = client.get("/api/v1/agents/templates", headers=_headers(token))
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 4
    keys = {item["template_key"] for item in body["items"]}
    assert keys == {"general-assistant", "document-researcher", "code-assistant", "summarizer"}
    tool_keys = {t["key"] for t in body["tools"]}
    assert tool_keys == {
        "document_rag",
        "semantic_search",
        "project_context",
        "current_datetime",
        "web_search",
    }


def test_agent_crud_validation_and_ownership_isolation(client, db_session: Session):
    runtime = _make_runtime()
    app.dependency_overrides[get_ai_runtime] = lambda: runtime
    try:
        token_a = _auth_token(client, "agent-a@example.com", "User A")
        token_b = _auth_token(client, "agent-b@example.com", "User B")

        # Create project owned by user A
        proj_res = client.post(
            "/api/v1/projects",
            json={"name": "Alpha Ops", "description": "Core project"},
            headers=_headers(token_a),
        )
        assert proj_res.status_code == 201
        project_id = proj_res.json()["id"]

        # Validation errors
        assert (
            client.post(
                "/api/v1/agents",
                json={
                    "name": "Bad Tool Agent",
                    "system_prompt": "Be helpful",
                    "enabled_tools": ["shell_exec"],
                },
                headers=_headers(token_a),
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/agents",
                json={
                    "name": "Bad Provider Agent",
                    "system_prompt": "Be helpful",
                    "provider": "nonexistent_provider",
                },
                headers=_headers(token_a),
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/v1/agents",
                json={
                    "name": "Mismatch Agent",
                    "system_prompt": "Be helpful",
                    "provider": "anthropic",
                    "model": "openai-gpt-4o",
                },
                headers=_headers(token_a),
            ).status_code
            == 400
        )

        # User B cannot bind User A's project
        assert (
            client.post(
                "/api/v1/agents",
                json={
                    "name": "Hijack Agent",
                    "system_prompt": "Prompt",
                    "project_id": project_id,
                },
                headers=_headers(token_b),
            ).status_code
            == 403
        )

        # User A creates an agent cleanly
        create_res = client.post(
            "/api/v1/agents",
            json={
                "name": "Code Architect",
                "description": "Reviews system design",
                "agent_type": "coder",
                "system_prompt": "Review code carefully.",
                "provider": "openai",
                "model": "openai-gpt-4o-mini",
                "temperature": 0.2,
                "max_output_tokens": 1500,
                "enabled_tools": ["project_context"],
                "project_id": project_id,
                "template_key": "code-assistant",
            },
            headers=_headers(token_a),
        )
        assert create_res.status_code == 201
        agent_data = create_res.json()
        agent_id = agent_data["id"]
        assert agent_data["project_name"] == "Alpha Ops"
        assert agent_data["enabled_tools"] == ["project_context"]
        assert agent_data["is_enabled"] is True

        # Duplicate name conflict
        dup_res = client.post(
            "/api/v1/agents",
            json={"name": "Code Architect", "system_prompt": "Duplicate"},
            headers=_headers(token_a),
        )
        assert dup_res.status_code == 409

        # User B cannot read, update, execute, or delete User A's agent
        assert client.get(f"/api/v1/agents/{agent_id}", headers=_headers(token_b)).status_code == 403
        assert (
            client.patch(
                f"/api/v1/agents/{agent_id}",
                json={"name": "Stolen"},
                headers=_headers(token_b),
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/agents/{agent_id}/execute",
                json={"task_input": "Run"},
                headers=_headers(token_b),
            ).status_code
            == 403
        )
        assert client.delete(f"/api/v1/agents/{agent_id}", headers=_headers(token_b)).status_code == 403
        assert client.get("/api/v1/agents", headers=_headers(token_b)).json()["total"] == 0

        # Update & filter
        patch_res = client.patch(
            f"/api/v1/agents/{agent_id}",
            json={"is_enabled": False, "temperature": 0.5},
            headers=_headers(token_a),
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["is_enabled"] is False
        assert patch_res.json()["temperature"] == 0.5

        disabled_list = client.get(
            "/api/v1/agents?is_enabled=false&search=Architect",
            headers=_headers(token_a),
        ).json()
        assert disabled_list["total"] == 1

        # Disabled agent cannot execute
        dis_exec = client.post(
            f"/api/v1/agents/{agent_id}/execute",
            json={"task_input": "Should fail"},
            headers=_headers(token_a),
        )
        assert dis_exec.status_code == 400
    finally:
        app.dependency_overrides.pop(get_ai_runtime, None)


def test_agent_execution_ai_core_rag_and_error_sanitization(client, db_session: Session):
    runtime = _make_runtime(openai_behavior="ok", gemini_behavior="ok", gemini_configured=True)
    app.dependency_overrides[get_ai_runtime] = lambda: runtime

    try:
        token_a = _auth_token(client, "exec-a@example.com", "Exec User A")
        token_b = _auth_token(client, "exec-b@example.com", "Exec User B")

        # Create project & document for User A
        proj_res = client.post(
            "/api/v1/projects",
            json={"name": "Security Core", "description": "Docs for agent tests"},
            headers=_headers(token_a),
        )
        assert proj_res.status_code == 201
        project_id = uuid.UUID(proj_res.json()["id"])

        project = db_session.get(Project, project_id)
        doc = Document(
            owner_id=project.owner_id,
            project_id=project_id,
            filename="spec.pdf",
            original_filename="architecture-spec.pdf",
            storage_path="uploads/spec.pdf",
            file_type="pdf",
            mime_type="application/pdf",
            file_size=1024,
            processing_status="completed",
            embedding_status="completed",
        )
        db_session.add(doc)
        db_session.commit()
        db_session.refresh(doc)

        # 1. Standard AI Core agent with project_context
        std_agent_res = client.post(
            "/api/v1/agents",
            json={
                "name": "Architecture Advisor",
                "agent_type": "general",
                "system_prompt": "Answer concisely in Markdown.",
                "provider": "openai",
                "model": "openai-gpt-4o-mini",
                "enabled_tools": ["project_context"],
                "project_id": str(project_id),
            },
            headers=_headers(token_a),
        )
        assert std_agent_res.status_code == 201
        std_agent_id = std_agent_res.json()["id"]

        exec_res = client.post(
            f"/api/v1/agents/{std_agent_id}/execute",
            json={"task_input": "Summarize current project setup."},
            headers=_headers(token_a),
        )
        assert exec_res.status_code == 200
        exec_body = exec_res.json()
        assert exec_body["status"] == "completed"
        assert exec_body["provider"] == "openai"
        assert exec_body["used_rag"] is False
        assert "project_context" in exec_body["tools_used"]
        assert "Response from openai:gpt-4o-mini" in exec_body["output_text"]
        assert exec_body["token_usage"].get("total_tokens") is not None

        # 2. Grounded RAG agent execution
        stub_rag = _StubRAGService(doc_id=doc.id, project_id=project_id)
        app.dependency_overrides[get_agent_rag_service] = lambda: stub_rag

        rag_agent_res = client.post(
            "/api/v1/agents",
            json={
                "name": "Doc Researcher",
                "agent_type": "researcher",
                "system_prompt": "Cite enterprise docs.",
                "provider": "gemini",
                "model": "gemini-3.8-flash",
                "enabled_tools": ["document_rag", "project_context"],
                "project_id": str(project_id),
            },
            headers=_headers(token_a),
        )
        assert rag_agent_res.status_code == 201
        rag_agent_id = rag_agent_res.json()["id"]

        rag_exec_res = client.post(
            f"/api/v1/agents/{rag_agent_id}/execute",
            json={"task_input": "What does architecture-spec state?"},
            headers=_headers(token_a),
        )
        assert rag_exec_res.status_code == 200
        rag_exec = rag_exec_res.json()
        assert rag_exec["status"] == "completed"
        assert rag_exec["used_rag"] is True
        assert rag_exec["grounding_status"] == "grounded"
        assert len(rag_exec["citations"]) == 1
        assert rag_exec["citations"][0]["document_name"] == "architecture-spec.pdf"
        assert len(stub_rag.calls) == 1

        # 3. Unconfigured provider triggers clean persisted failed execution without secret leaks
        unconf_agent_res = client.post(
            "/api/v1/agents",
            json={
                "name": "Anthropic Reviewer",
                "agent_type": "analysis",
                "system_prompt": "Analyze docs.",
                "provider": "anthropic",
                "model": "claude-sonnet-4",
            },
            headers=_headers(token_a),
        )
        assert unconf_agent_res.status_code == 201
        fail_exec_res = client.post(
            f"/api/v1/agents/{unconf_agent_res.json()['id']}/execute",
            json={"task_input": "Try unconfigured provider"},
            headers=_headers(token_a),
        )
        assert fail_exec_res.status_code == 200
        fail_exec = fail_exec_res.json()
        assert fail_exec["status"] == "failed"
        assert fail_exec["error_code"] == "PROVIDER_NOT_CONFIGURED"
        assert "sk-" not in (fail_exec["error_message"] or "")

        # 4. Dashboard reflects exact counts
        dash_res = client.get("/api/v1/agents/dashboard", headers=_headers(token_a))
        assert dash_res.status_code == 200
        dash = dash_res.json()
        assert dash["total_agents"] == 3
        assert dash["active_agents"] == 3
        assert dash["total_executions"] == 3
        assert dash["successful_executions"] == 2
        assert dash["failed_executions"] == 1
        assert dash["configured_providers"] == 2

        # 5. User B cannot inspect User A's execution
        assert (
            client.get(
                f"/api/v1/agents/executions/{exec_body['id']}",
                headers=_headers(token_b),
            ).status_code
            == 403
        )
        assert client.get("/api/v1/agents/executions", headers=_headers(token_b)).json()["total"] == 0

        # 6. Deleting an agent retains execution history cleanly
        del_res = client.delete(f"/api/v1/agents/{std_agent_id}", headers=_headers(token_a))
        assert del_res.status_code == 204
        exec_after_del = client.get(
            f"/api/v1/agents/executions/{exec_body['id']}",
            headers=_headers(token_a),
        )
        assert exec_after_del.status_code == 200
        assert exec_after_del.json()["agent_id"] is None
        assert exec_after_del.json()["agent_name"] == "Architecture Advisor"

        # 7. Cancel running execution record
        running_exec = AgentExecution(
            agent_id=uuid.UUID(rag_agent_id),
            owner_id=project.owner_id,
            agent_name="Doc Researcher",
            agent_type="researcher",
            task_input="Long task",
            status="running",
            started_at=datetime.now(timezone.utc),
        )
        db_session.add(running_exec)
        db_session.commit()
        db_session.refresh(running_exec)

        assert (
            client.post(
                f"/api/v1/agents/executions/{running_exec.id}/cancel",
                headers=_headers(token_b),
            ).status_code
            == 403
        )
        cancel_res = client.post(
            f"/api/v1/agents/executions/{running_exec.id}/cancel",
            headers=_headers(token_a),
        )
        assert cancel_res.status_code == 200
        assert cancel_res.json()["status"] == "cancelled"
        assert cancel_res.json()["error_code"] == "EXECUTION_CANCELLED"

        # Already cancelled cannot be cancelled again
        assert (
            client.post(
                f"/api/v1/agents/executions/{running_exec.id}/cancel",
                headers=_headers(token_a),
            ).status_code
            == 409
        )
    finally:
        app.dependency_overrides.pop(get_ai_runtime, None)
        app.dependency_overrides.pop(get_agent_rag_service, None)


class _ConversationalToolProvider(FakeMockProvider):
    """Test provider capturing conversation history and optional tool calls cleanly."""

    def __init__(self, *args, scripted_responses=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.recorded_requests: list[dict] = []
        self._scripted = list(scripted_responses or [])

    async def generate(self, request, *, provider_model_id: str, request_id: str):
        self.recorded_requests.append(
            {
                "mode": "generate",
                "messages": [(m.role, m.content) for m in request.messages],
                "system_instruction": request.system_instruction,
                "tools": [t.name for t in (request.tools or [])],
            }
        )
        return await super().generate(
            request, provider_model_id=provider_model_id, request_id=request_id
        )

    async def generate_with_tools(self, request, *, provider_model_id: str, request_id: str):
        from app.ai.schemas.responses import AIGenerateResponse, AIToolCall, AIUsageMetrics

        self.recorded_requests.append(
            {
                "mode": "generate_with_tools",
                "messages": [(m.role, m.content) for m in request.messages],
                "system_instruction": request.system_instruction,
                "tools": [t.name for t in (request.tools or [])],
            }
        )
        if self._scripted:
            step = self._scripted.pop(0)
            return AIGenerateResponse(
                request_id=request_id,
                content=step.get("content", ""),
                provider=self.provider_id,
                model=provider_model_id,
                logical_model=request.model,
                task_type=request.task_type,
                usage=AIUsageMetrics(input_tokens=20, output_tokens=10, total_tokens=30),
                latency_ms=10.0,
                finish_reason="stop",
                tool_calls=[
                    AIToolCall(
                        id=tc.get("id", "tc-1"),
                        name=tc["name"],
                        arguments=tc.get("arguments", {}),
                    )
                    for tc in step.get("tool_calls", [])
                ],
            )
        # Default: direct answer reflecting number of messages seen
        last_user = next(
            (m.content for m in reversed(request.messages) if m.role == "user"),
            "",
        )
        return AIGenerateResponse(
            request_id=request_id,
            content=f"Turn ({len(request.messages)} msgs): {last_user}",
            provider=self.provider_id,
            model=provider_model_id,
            logical_model=request.model,
            task_type=request.task_type,
            usage=AIUsageMetrics(input_tokens=20, output_tokens=10, total_tokens=30),
            latency_ms=10.0,
            finish_reason="stop",
            tool_calls=[],
        )

    async def stream(self, request, *, provider_model_id: str, request_id: str):
        from app.ai.schemas.responses import AIUsageMetrics
        from app.ai.schemas.streaming import AIStreamEvent

        self.recorded_requests.append(
            {
                "mode": "stream",
                "messages": [(m.role, m.content) for m in request.messages],
                "system_instruction": request.system_instruction,
            }
        )
        yield AIStreamEvent(
            event="message_start",
            request_id=request_id,
            provider=self.provider_id,
            model=provider_model_id,
        )
        last_user = next(
            (m.content for m in reversed(request.messages) if m.role == "user"),
            "",
        )
        for part in ("Streamed reply ", f"({len(request.messages)} msgs): ", last_user[:30]):
            yield AIStreamEvent(
                event="content_delta",
                request_id=request_id,
                provider=self.provider_id,
                model=provider_model_id,
                delta=part,
            )
        yield AIStreamEvent(
            event="usage",
            request_id=request_id,
            provider=self.provider_id,
            model=provider_model_id,
            usage=AIUsageMetrics(input_tokens=25, output_tokens=15, total_tokens=40),
        )
        yield AIStreamEvent(
            event="message_end",
            request_id=request_id,
            provider=self.provider_id,
            model=provider_model_id,
            finish_reason="stop",
        )


def test_agent_conversations_multi_turn_isolation_and_streaming(client, db_session: Session):
    provider_spy = _ConversationalToolProvider("gemini", configured=True)
    p_reg = ProviderRegistry()
    p_reg.register(provider_spy)
    p_reg.register(FakeMockProvider("openai", configured=False))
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
    runtime = AIRuntime(
        provider_registry=p_reg,
        model_registry=m_reg,
        router=router,
        rate_limiter=InMemoryAIRateLimiter(max_requests_per_minute=100),
    )
    app.dependency_overrides[get_ai_runtime] = lambda: runtime

    try:
        token_a = _auth_token(client, "conv-a@example.com", "Conv User A")
        token_b = _auth_token(client, "conv-b@example.com", "Conv User B")

        agent_a = client.post(
            "/api/v1/agents",
            json={
                "name": "Python Tutor",
                "agent_type": "general",
                "system_prompt": "Be concise and remember previous turns.",
                "enabled_tools": ["current_datetime"],
            },
            headers=_headers(token_a),
        ).json()
        agent_b = client.post(
            "/api/v1/agents",
            json={
                "name": "Separate Agent",
                "agent_type": "general",
                "system_prompt": "Independent agent.",
                "enabled_tools": [],
            },
            headers=_headers(token_a),
        ).json()

        # Invalid timezone rejected with 400
        bad_tz = client.post(
            f"/api/v1/agents/{agent_a['id']}/conversations",
            json={"timezone": "Mars/Phobos"},
            headers=_headers(token_a),
        )
        assert bad_tz.status_code == 400

        # Create conversation with default Asia/Kolkata timezone
        conv_res = client.post(
            f"/api/v1/agents/{agent_a['id']}/conversations",
            json={},
            headers=_headers(token_a),
        )
        assert conv_res.status_code == 201
        conv = conv_res.json()
        assert conv["timezone"] == "Asia/Kolkata"
        conv_id = conv["id"]

        # Turn 1
        t1 = client.post(
            f"/api/v1/agents/{agent_a['id']}/conversations/{conv_id}/messages",
            json={"content": "What is Python?"},
            headers=_headers(token_a),
        )
        assert t1.status_code == 200
        assert t1.json()["conversation"]["message_count"] == 2
        assert t1.json()["conversation"]["title"] == "What is Python?"

        # Turn 2 -> previous user + assistant turns MUST be sent to model
        t2 = client.post(
            f"/api/v1/agents/{agent_a['id']}/conversations/{conv_id}/messages",
            json={"content": "What are its advantages?"},
            headers=_headers(token_a),
        )
        assert t2.status_code == 200
        assert len(provider_spy.recorded_requests[-1]["messages"]) == 3
        assert provider_spy.recorded_requests[-1]["messages"][0] == ("user", "What is Python?")
        assert provider_spy.recorded_requests[-1]["messages"][2] == ("user", "What are its advantages?")

        # Turn 3 over SSE stream -> retains full 4 prior messages + new turn = 5 messages
        with client.stream(
            "POST",
            f"/api/v1/agents/{agent_a['id']}/conversations/{conv_id}/messages/stream",
            json={"content": "Give me a practical example."},
            headers=_headers(token_a),
        ) as sse_res:
            assert sse_res.status_code == 200
            raw_sse = "".join(sse_res.iter_text())
        assert "event: conversation_start" in raw_sse
        assert "event: content_delta" in raw_sse
        assert "event: message_complete" in raw_sse
        assert len(provider_spy.recorded_requests[-1]["messages"]) == 5

        # Detail reload reflects all 6 persisted messages
        detail = client.get(
            f"/api/v1/agents/{agent_a['id']}/conversations/{conv_id}",
            headers=_headers(token_a),
        )
        assert detail.status_code == 200
        assert detail.json()["total_messages"] == 6

        # Agent isolation: agent_b does NOT list or access agent_a's conversation
        assert (
            client.get(
                f"/api/v1/agents/{agent_b['id']}/conversations",
                headers=_headers(token_a),
            ).json()["total"]
            == 0
        )
        assert (
            client.get(
                f"/api/v1/agents/{agent_b['id']}/conversations/{conv_id}",
                headers=_headers(token_a),
            ).status_code
            == 404
        )

        # User isolation: User B gets 403 on User A's conversations/messages
        for method, path_url in (
            ("GET", f"/api/v1/agents/{agent_a['id']}/conversations"),
            ("GET", f"/api/v1/agents/{agent_a['id']}/conversations/{conv_id}"),
            ("DELETE", f"/api/v1/agents/{agent_a['id']}/conversations/{conv_id}"),
        ):
            assert client.request(method, path_url, headers=_headers(token_b)).status_code == 403
        assert (
            client.post(
                f"/api/v1/agents/{agent_a['id']}/conversations/{conv_id}/messages",
                json={"content": "Unauthorized turn"},
                headers=_headers(token_b),
            ).status_code
            == 403
        )

        # Delete conversation
        assert (
            client.delete(
                f"/api/v1/agents/{agent_a['id']}/conversations/{conv_id}",
                headers=_headers(token_a),
            ).status_code
            == 204
        )
        assert (
            client.get(
                f"/api/v1/agents/{agent_a['id']}/conversations",
                headers=_headers(token_a),
            ).json()["total"]
            == 0
        )
    finally:
        app.dependency_overrides.pop(get_ai_runtime, None)


def test_agent_external_tools_datetime_web_search_and_rag(client, db_session: Session, monkeypatch):
    import asyncio
    from app.services import agent_tools

    # 1. Direct unit checks on current_datetime & URL safety
    dt_payload, dt_trace = agent_tools.execute_current_datetime_tool({}, default_timezone="Asia/Kolkata")
    assert dt_payload["status"] == "completed"
    assert dt_payload["timezone"] == "Asia/Kolkata"
    assert dt_payload["utc_offset"] == "+05:30"
    assert dt_trace["status"] == "completed"

    dt_ny, _ = agent_tools.execute_current_datetime_tool({"timezone": "America/New_York"})
    assert dt_ny["status"] == "completed"
    assert dt_ny["timezone"] == "America/New_York"

    dt_bad, dt_bad_trace = agent_tools.execute_current_datetime_tool({"timezone": "Invalid/Zone"})
    assert dt_bad["status"] == "error"
    assert dt_bad_trace["status"] == "error"

    assert agent_tools._is_safe_public_web_url("http://127.0.0.1:8000/secret") is None
    assert agent_tools._is_safe_public_web_url("javascript:alert(1)") is None
    assert (
        agent_tools._is_safe_public_web_url(
            "//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.python.org%2F3%2F"
        )
        == "https://docs.python.org/3/"
    )

    # 2. Mocked web search success + timeout + disabled behavior
    async def fake_ddg_ok(client_arg, *, query: str, max_results: int):
        return [
            {
                "title": "Python 3.13 Release Notes",
                "url": "https://docs.python.org/3/whatsnew/3.13.html",
                "snippet": "Python 3.13 includes free-threaded mode and improved error messages.",
                "published_at": "2026-10-07",
                "source_provider": "duckduckgo",
            }
        ]

    monkeypatch.setattr(agent_tools, "_search_duckduckgo_html", fake_ddg_ok)

    # Scripted provider: requests current_datetime + web_search + document_rag
    provider_spy = _ConversationalToolProvider(
        "gemini",
        configured=True,
        scripted_responses=[
            {
                "tool_calls": [
                    {"name": "current_datetime", "arguments": {"timezone": "Asia/Kolkata"}},
                    {"name": "web_search", "arguments": {"query": "Python 3.13 features"}},
                    {"name": "document_rag", "arguments": {"query": "Summarize architecture spec"}},
                ]
            }
        ],
    )
    p_reg = ProviderRegistry()
    p_reg.register(provider_spy)
    p_reg.register(FakeMockProvider("openai", configured=False))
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
    runtime = AIRuntime(
        provider_registry=p_reg,
        model_registry=m_reg,
        router=router,
        rate_limiter=InMemoryAIRateLimiter(max_requests_per_minute=100),
    )
    app.dependency_overrides[get_ai_runtime] = lambda: runtime

    try:
        token = _auth_token(client, "tools-user@example.com", "Tools User")
        proj = client.post(
            "/api/v1/projects",
            json={"name": "External + RAG Project"},
            headers=_headers(token),
        ).json()
        proj_id = uuid.UUID(proj["id"])
        proj_row = db_session.get(Project, proj_id)
        doc = Document(
            owner_id=proj_row.owner_id,
            project_id=proj_id,
            filename="arch.pdf",
            original_filename="architecture-spec.pdf",
            storage_path="uploads/arch.pdf",
            file_type="pdf",
            mime_type="application/pdf",
            file_size=1024,
            processing_status="completed",
            embedding_status="completed",
        )
        db_session.add(doc)
        db_session.commit()
        db_session.refresh(doc)

        rag_stub = _StubRAGService(doc.id, proj_id)
        app.dependency_overrides[get_agent_rag_service] = lambda: rag_stub

        agent = client.post(
            "/api/v1/agents",
            json={
                "name": "Hybrid Assistant",
                "agent_type": "researcher",
                "project_id": str(proj_id),
                "system_prompt": "Combine internal docs, current time, and web citations cleanly.",
                "enabled_tools": ["current_datetime", "web_search", "document_rag", "project_context"],
            },
            headers=_headers(token),
        ).json()
        conv = client.post(
            f"/api/v1/agents/{agent['id']}/conversations",
            json={"timezone": "Asia/Kolkata"},
            headers=_headers(token),
        ).json()

        turn = client.post(
            f"/api/v1/agents/{agent['id']}/conversations/{conv['id']}/messages",
            json={"content": "Compare today's date, Python 3.13 news, and our architecture spec."},
            headers=_headers(token),
        )
        assert turn.status_code == 200
        assistant_msg = turn.json()["assistant_message"]
        assert "current_datetime" in assistant_msg["tools_used"]
        assert "web_search" in assistant_msg["tools_used"]
        assert "document_rag" in assistant_msg["tools_used"]
        assert assistant_msg["used_rag"] is True
        # Internal document citations vs External web sources are cleanly separated
        assert len(assistant_msg["citations"]) == 1
        assert assistant_msg["citations"][0]["document_name"] == "architecture-spec.pdf"
        assert len(assistant_msg["web_sources"]) == 1
        assert assistant_msg["web_sources"][0]["url"] == "https://docs.python.org/3/whatsnew/3.13.html"
        assert assistant_msg["web_sources"][0]["citation_id"] == "W1"

        # 3. Verify web search timeout + disabled states never fabricate citations
        async def fake_ddg_slow(client_arg, *, query: str, max_results: int):
            await asyncio.sleep(2.5)
            return []

        monkeypatch.setattr(agent_tools, "_search_duckduckgo_html", fake_ddg_slow)
        from app.core.config import get_settings

        settings = get_settings()
        monkeypatch.setattr(settings, "agent_tool_timeout_seconds", 1.0)
        to_payload, to_trace, to_hits = asyncio.run(
            agent_tools.execute_web_search_tool({"query": "slow query"}, settings=settings)
        )
        assert to_payload["status"] == "timeout"
        assert to_trace["status"] == "timeout"
        assert to_hits == []

        monkeypatch.setattr(settings, "agent_web_search_enabled", False)
        dis_payload, dis_trace, dis_hits = asyncio.run(
            agent_tools.execute_web_search_tool({"query": "disabled query"}, settings=settings)
        )
        assert dis_payload["status"] == "unavailable"
        assert dis_trace["status"] == "unavailable"
        assert dis_hits == []
    finally:
        app.dependency_overrides.pop(get_ai_runtime, None)
        app.dependency_overrides.pop(get_agent_rag_service, None)
