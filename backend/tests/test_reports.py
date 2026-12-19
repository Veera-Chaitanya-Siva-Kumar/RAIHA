"""Backend API, security, grounded generation & PDF/DOCX export tests for Phase 2.4 Reports."""

from __future__ import annotations

import io
import uuid

from docx import Document as DocxReader
from pypdf import PdfReader
from sqlalchemy.orm import Session

from app.ai.core.model_policy import ModelPolicyConfig
from app.ai.core.registry import (
    ModelRegistry,
    ProviderRegistry,
    build_default_models,
)
from app.ai.core.router import ModelRouter
from app.ai.core.runtime import AIRuntime, InMemoryAIRateLimiter, get_ai_runtime
from app.ai.embeddings import EmbeddingDisabledError
from app.ai.rag.context_builder import RAGContextBuilder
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
from app.ai.search.schemas import SemanticSearchHit
from app.api.v1.reports import get_report_rag_service
from app.main import app
from app.models.document import Document
from app.models.ingestion import DocumentExtraction
from app.models.project import Project
from tests.conftest import register_and_login
from tests.test_ai_router_and_streaming import FakeMockProvider


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _auth_token(client, email: str, full_name: str = "Report User") -> str:
    data = register_and_login(client, full_name=full_name, email=email)
    return data["access_token"]


def _make_runtime(*, gemini_configured: bool = True) -> AIRuntime:
    p_reg = ProviderRegistry()
    p_reg.register(FakeMockProvider("openai", configured=True, behavior="ok"))
    p_reg.register(
        FakeMockProvider("gemini", configured=gemini_configured, behavior="ok")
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


class _StubGroundedRAGService:
    def __init__(self, doc_id: uuid.UUID, project_id: uuid.UUID | None) -> None:
        self.doc_id = doc_id
        self.project_id = project_id
        self.calls: list[dict] = []

    async def answer_question(self, db, *, request, user, request_id=None):
        self.calls.append(
            {
                "question": request.question,
                "document_id": request.document_id,
                "project_id": request.project_id,
            }
        )
        return RAGAnswerResponse(
            question=request.question,
            answer=(
                "## Executive Summary\n\n"
                "RAIHA enforces strict document isolation across PostgreSQL and Qdrant [C1].\n\n"
                "| Layer | Control | Status |\n"
                "| --- | --- | --- |\n"
                "| Auth | JWT + Argon2id | Verified |\n"
                "| Vectors | Owner Filter | Verified |\n\n"
                "- All chunks are verified before synthesis.\n"
                "- Citations preserve exact source document references."
            ),
            insufficient_evidence=False,
            grounding_status=GroundingStatus.GROUNDED,
            claims=[],
            verified_citations=[
                CitationReference(
                    citation_id="C1",
                    document_id=self.doc_id,
                    document_name="security-whitepaper.pdf",
                    file_type="pdf",
                    project_id=self.project_id,
                    chunk_id=uuid.uuid4(),
                    chunk_index=2,
                    page_numbers=[3],
                    start_char=100,
                    end_char=320,
                    similarity_score=0.94,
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
                latency_ms=55.0,
                finish_reason="STOP",
                usage=AIUsageMetrics(input_tokens=140, output_tokens=80, total_tokens=220),
            ),
            budget=ContextBudgetReport(
                max_context_tokens=8000,
                used_approximate_tokens=300,
                truncated_by_budget=False,
                retrieved_candidates_count=4,
                included_chunks_count=1,
                excluded_chunks_count=3,
            ),
        )


class _StubDisabledEmbeddingRAGService:
    async def answer_question(self, db, *, request, user, request_id=None):
        raise EmbeddingDisabledError("Embeddings disabled in test.")


def test_reports_endpoints_require_authentication(client):
    rep_id = uuid.uuid4()
    assert client.get("/api/v1/reports/dashboard").status_code == 401
    assert client.post("/api/v1/reports/generate", json={"title": "R"}).status_code == 401
    assert client.get("/api/v1/reports").status_code == 401
    assert client.get(f"/api/v1/reports/{rep_id}").status_code == 401
    assert client.patch(f"/api/v1/reports/{rep_id}", json={"title": "U"}).status_code == 401
    assert client.delete(f"/api/v1/reports/{rep_id}").status_code == 401
    assert client.get(f"/api/v1/reports/{rep_id}/export/pdf").status_code == 401
    assert client.get(f"/api/v1/reports/{rep_id}/export/docx").status_code == 401


def test_report_generation_rag_extraction_fallback_and_ownership(client, db_session: Session):
    runtime = _make_runtime()
    app.dependency_overrides[get_ai_runtime] = lambda: runtime

    try:
        token_a = _auth_token(client, "rep-a@example.com", "User A")
        token_b = _auth_token(client, "rep-b@example.com", "User B")

        proj_res = client.post(
            "/api/v1/projects",
            json={"name": "Enterprise Security", "description": "Audit artifacts"},
            headers=_headers(token_a),
        )
        assert proj_res.status_code == 201
        project_id = uuid.UUID(proj_res.json()["id"])
        project = db_session.get(Project, project_id)

        doc = Document(
            owner_id=project.owner_id,
            project_id=project_id,
            filename="whitepaper.pdf",
            original_filename="security-whitepaper.pdf",
            storage_path="uploads/whitepaper.pdf",
            file_type="pdf",
            mime_type="application/pdf",
            file_size=2048,
            processing_status="completed",
            embedding_status="completed",
        )
        db_session.add(doc)
        db_session.commit()
        db_session.refresh(doc)

        extraction = DocumentExtraction(
            document_id=doc.id,
            user_id=project.owner_id,
            project_id=project_id,
            normalized_text="RAIHA enforces PostgreSQL ownership isolation and bounded downloads.",
            page_count=1,
            word_count=9,
            char_count=68,
            source_metadata={},
        )
        db_session.add(extraction)
        db_session.commit()

        # Ownership enforcement on generate
        assert (
            client.post(
                "/api/v1/reports/generate",
                json={
                    "title": "Hijacked Doc Summary",
                    "category": "document_summary",
                    "document_id": str(doc.id),
                },
                headers=_headers(token_b),
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/reports/generate",
                json={
                    "title": "Hijacked Project Report",
                    "category": "project_report",
                    "project_id": str(project_id),
                },
                headers=_headers(token_b),
            ).status_code
            == 403
        )

        # 1. Grounded Document Summary via RAG
        stub_rag = _StubGroundedRAGService(doc_id=doc.id, project_id=project_id)
        app.dependency_overrides[get_report_rag_service] = lambda: stub_rag

        rag_rep_res = client.post(
            "/api/v1/reports/generate",
            json={
                "title": "../../Q4 Security: <Brief>?/Report",
                "category": "document_summary",
                "project_id": str(project_id),
                "document_id": str(doc.id),
                "instructions": "Summarize core controls and table.",
            },
            headers=_headers(token_a),
        )
        assert rag_rep_res.status_code == 201
        rag_rep = rag_rep_res.json()
        rag_rep_id = rag_rep["id"]
        assert rag_rep["status"] == "completed"
        assert rag_rep["used_rag"] is True
        assert rag_rep["grounding_status"] == "grounded"
        assert rag_rep["document_name"] == "security-whitepaper.pdf"
        assert rag_rep["project_name"] == "Enterprise Security"
        assert len(rag_rep["citations"]) == 1

        # 2. Fallback to DocumentExtraction when embeddings are disabled
        app.dependency_overrides[get_report_rag_service] = (
            lambda: _StubDisabledEmbeddingRAGService()
        )
        ext_rep_res = client.post(
            "/api/v1/reports/generate",
            json={
                "title": "Extraction Fallback Technical Brief",
                "category": "technical_report",
                "document_id": str(doc.id),
                "provider": "openai",
                "model": "openai-gpt-4o-mini",
            },
            headers=_headers(token_a),
        )
        assert ext_rep_res.status_code == 201
        ext_rep = ext_rep_res.json()
        assert ext_rep["status"] == "completed"
        assert ext_rep["grounding_status"] == "extraction_grounded"
        assert "Response from openai:gpt-4o-mini" in ext_rep["content_markdown"]

        # 3. Unconfigured provider records failed report cleanly
        fail_rep_res = client.post(
            "/api/v1/reports/generate",
            json={
                "title": "Anthropic Failure Check",
                "category": "general_ai",
                "provider": "anthropic",
                "model": "claude-sonnet-4",
            },
            headers=_headers(token_a),
        )
        assert fail_rep_res.status_code == 201
        fail_rep = fail_rep_res.json()
        assert fail_rep["status"] == "failed"
        assert fail_rep["error_code"] == "PROVIDER_NOT_CONFIGURED"

        # Empty failed report export rejected with 400
        assert (
            client.get(
                f"/api/v1/reports/{fail_rep['id']}/export/pdf",
                headers=_headers(token_a),
            ).status_code
            == 400
        )
        assert (
            client.get(
                f"/api/v1/reports/{fail_rep['id']}/export/docx",
                headers=_headers(token_a),
            ).status_code
            == 400
        )

        # User B isolation across read, edit, export, delete
        assert client.get("/api/v1/reports", headers=_headers(token_b)).json()["total"] == 0
        assert client.get(f"/api/v1/reports/{rag_rep_id}", headers=_headers(token_b)).status_code == 403
        assert (
            client.patch(
                f"/api/v1/reports/{rag_rep_id}",
                json={"title": "Stolen"},
                headers=_headers(token_b),
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"/api/v1/reports/{rag_rep_id}/export/pdf",
                headers=_headers(token_b),
            ).status_code
            == 403
        )
        assert (
            client.delete(
                f"/api/v1/reports/{rag_rep_id}",
                headers=_headers(token_b),
            ).status_code
            == 403
        )

        # Edit report content including rich Markdown & Unicode characters
        updated_md = (
            "# Q4 Security Architecture Briefing — Final\n\n"
            "Operational overview covering “strict isolation” → production controls.\n\n"
            "## Controls Matrix\n\n"
            "| Layer | Mechanism | Outcome |\n"
            "| --- | --- | --- |\n"
            "| Identity | Argon2id & JWT | Active |\n"
            "| Storage | Bounded IO | Active |\n\n"
            "### Recommendations\n\n"
            "1. Maintain audit logging across all workspaces.\n"
            "2. Verify scheduled vector health checks.\n\n"
            "> Security controls validated cleanly."
        )
        edit_res = client.patch(
            f"/api/v1/reports/{rag_rep_id}",
            json={
                "title": "Q4 Security Briefing: Revised?",
                "content_markdown": updated_md,
            },
            headers=_headers(token_a),
        )
        assert edit_res.status_code == 200
        assert edit_res.json()["title"] == "Q4 Security Briefing: Revised?"

        # Dashboard counts & filters
        dash = client.get("/api/v1/reports/dashboard", headers=_headers(token_a)).json()
        assert dash["total_reports"] == 3
        assert dash["completed_reports"] == 2
        assert dash["failed_reports"] == 1
        assert dash["last_generated_at"] is not None

        filtered = client.get(
            "/api/v1/reports?search=Briefing&category=document_summary&status=completed&sort_order=asc",
            headers=_headers(token_a),
        ).json()
        assert filtered["total"] == 1

        # 4. Validate real PDF export with pypdf
        pdf_res = client.get(
            f"/api/v1/reports/{rag_rep_id}/export/pdf",
            headers=_headers(token_a),
        )
        assert pdf_res.status_code == 200
        assert pdf_res.headers["content-type"] == "application/pdf"
        cd_pdf = pdf_res.headers["content-disposition"]
        assert "Q4-Security-Briefing-Revised.pdf" in cd_pdf
        assert ".." not in cd_pdf

        pdf_reader = PdfReader(io.BytesIO(pdf_res.content))
        assert len(pdf_reader.pages) >= 1
        extracted_pdf_text = "\n".join(page.extract_text() or "" for page in pdf_reader.pages)
        assert "Q4 Security Architecture Briefing" in extracted_pdf_text
        assert "Argon2id" in extracted_pdf_text
        assert "security-whitepaper.pdf" in extracted_pdf_text

        # 5. Validate real DOCX export with python-docx
        docx_res = client.get(
            f"/api/v1/reports/{rag_rep_id}/export/docx",
            headers=_headers(token_a),
        )
        assert docx_res.status_code == 200
        assert "wordprocessingml.document" in docx_res.headers["content-type"]
        cd_docx = docx_res.headers["content-disposition"]
        assert "Q4-Security-Briefing-Revised.docx" in cd_docx

        docx_doc = DocxReader(io.BytesIO(docx_res.content))
        all_paras = "\n".join(p.text for p in docx_doc.paragraphs)
        assert "Q4 Security Architecture Briefing" in all_paras
        assert "Maintain audit logging across all workspaces." in all_paras
        assert "security-whitepaper.pdf" in all_paras
        assert len(docx_doc.tables) == 1
        assert docx_doc.tables[0].rows[0].cells[0].text == "Layer"
        assert docx_doc.tables[0].rows[1].cells[0].text == "Identity"

        # 6. Delete report
        assert client.delete(f"/api/v1/reports/{rag_rep_id}", headers=_headers(token_a)).status_code == 204
        assert client.get(f"/api/v1/reports/{rag_rep_id}", headers=_headers(token_a)).status_code == 404
    finally:
        app.dependency_overrides.pop(get_ai_runtime, None)
        app.dependency_overrides.pop(get_report_rag_service, None)


class _MultiDocRetrieverStub:
    def __init__(self, doc_map: dict[uuid.UUID, tuple[str, str]]) -> None:
        self.doc_map = doc_map

    async def retrieve(
        self,
        db,
        *,
        user,
        question: str,
        limit: int,
        document_id=None,
        project_id=None,
        score_threshold=None,
        request_id=None,
    ):
        if document_id not in self.doc_map:
            return [], "gemini-embedding-001", 1536
        name, text_val = self.doc_map[document_id]
        hit = SemanticSearchHit(
            chunk_id=uuid.uuid4(),
            document_id=document_id,
            document_name=name,
            file_type="pdf",
            project_id=project_id,
            chunk_index=0,
            page_numbers=[1],
            start_char=0,
            end_char=len(text_val),
            token_count_estimate=max(1, len(text_val.split())),
            content=text_val,
            score=0.92,
        )
        return [hit], "gemini-embedding-001", 1536


class _MultiDocAnswerGeneratorStub:
    async def generate(
        self,
        db,
        *,
        context_package,
        user_id,
        provider=None,
        model=None,
        temperature=None,
        max_output_tokens=None,
        request_id=None,
    ) -> RAGAnswerResponse:
        return RAGAnswerResponse(
            question=context_package.question,
            answer=(
                "## Combined Synthesis\n\n"
                "Spec A covers architecture controls [C1], while Spec B documents deployment [C2]."
            ),
            insufficient_evidence=False,
            grounding_status=GroundingStatus.GROUNDED,
            claims=[],
            verified_citations=context_package.citations,
            validation=CitationValidationReport(
                status=CitationValidationStatus.VALID,
                verified_citation_ids=[c.citation_id for c in context_package.citations],
            ),
            generation=RAGGenerationMetadata(
                provider="gemini",
                model="gemini-3.8-flash",
                logical_model="gemini-3.8-flash",
                request_id=request_id,
                latency_ms=40.0,
                finish_reason="STOP",
                usage=AIUsageMetrics(input_tokens=200, output_tokens=70, total_tokens=270),
            ),
            budget=context_package.budget,
        )


class _MultiDocRAGServiceStub:
    def __init__(self, doc_map: dict[uuid.UUID, tuple[str, str]]) -> None:
        self.retriever = _MultiDocRetrieverStub(doc_map)
        self.context_builder = RAGContextBuilder()
        self.answer_generator = _MultiDocAnswerGeneratorStub()


def test_multi_document_report_generation_citations_and_exports(client, db_session: Session):
    runtime = _make_runtime()
    app.dependency_overrides[get_ai_runtime] = lambda: runtime

    try:
        token_a = _auth_token(client, "multi-a@example.com", "Multi User A")
        token_b = _auth_token(client, "multi-b@example.com", "Multi User B")

        proj_a = client.post(
            "/api/v1/projects",
            json={"name": "Alpha Docs"},
            headers=_headers(token_a),
        ).json()
        proj_a_id = uuid.UUID(proj_a["id"])
        proj_a_row = db_session.get(Project, proj_a_id)

        proj_other = client.post(
            "/api/v1/projects",
            json={"name": "Other Project"},
            headers=_headers(token_a),
        ).json()
        proj_other_id = uuid.UUID(proj_other["id"])

        proj_b = client.post(
            "/api/v1/projects",
            json={"name": "User B Project"},
            headers=_headers(token_b),
        ).json()
        proj_b_row = db_session.get(Project, uuid.UUID(proj_b["id"]))

        doc1 = Document(
            owner_id=proj_a_row.owner_id,
            project_id=proj_a_id,
            filename="spec1.pdf",
            original_filename="spec-alpha.pdf",
            storage_path="uploads/spec1.pdf",
            file_type="pdf",
            mime_type="application/pdf",
            file_size=1024,
            processing_status="completed",
            embedding_status="completed",
        )
        doc2 = Document(
            owner_id=proj_a_row.owner_id,
            project_id=proj_a_id,
            filename="spec2.docx",
            original_filename="deployment-beta.docx",
            storage_path="uploads/spec2.docx",
            file_type="docx",
            mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            file_size=2048,
            processing_status="completed",
            embedding_status="completed",
        )
        doc_other_proj = Document(
            owner_id=proj_a_row.owner_id,
            project_id=proj_other_id,
            filename="other.txt",
            original_filename="unrelated.txt",
            storage_path="uploads/other.txt",
            file_type="txt",
            mime_type="text/plain",
            file_size=512,
            processing_status="completed",
            embedding_status="completed",
        )
        doc_user_b = Document(
            owner_id=proj_b_row.owner_id,
            project_id=proj_b_row.id,
            filename="b.pdf",
            original_filename="secret-b.pdf",
            storage_path="uploads/b.pdf",
            file_type="pdf",
            mime_type="application/pdf",
            file_size=512,
            processing_status="completed",
            embedding_status="completed",
        )
        db_session.add_all([doc1, doc2, doc_other_proj, doc_user_b])
        db_session.commit()
        for d in (doc1, doc2, doc_other_proj, doc_user_b):
            db_session.refresh(d)

        db_session.add_all(
            [
                DocumentExtraction(
                    document_id=doc1.id,
                    user_id=doc1.owner_id,
                    project_id=proj_a_id,
                    normalized_text="Alpha control architecture notes.",
                    page_count=1,
                    word_count=4,
                    char_count=33,
                    source_metadata={},
                ),
                DocumentExtraction(
                    document_id=doc2.id,
                    user_id=doc2.owner_id,
                    project_id=proj_a_id,
                    normalized_text="Beta deployment rollout checklist.",
                    page_count=1,
                    word_count=4,
                    char_count=34,
                    source_metadata={},
                ),
            ]
        )
        db_session.commit()

        # Unauthorized document inside document_ids -> 403
        assert (
            client.post(
                "/api/v1/reports/generate",
                json={
                    "title": "Unauthorized Mix",
                    "category": "research_report",
                    "document_ids": [str(doc1.id), str(doc_user_b.id)],
                },
                headers=_headers(token_a),
            ).status_code
            == 403
        )

        # Document from another project when project_id is specified -> 400
        assert (
            client.post(
                "/api/v1/reports/generate",
                json={
                    "title": "Mismatched Project Docs",
                    "category": "project_report",
                    "project_id": str(proj_a_id),
                    "document_ids": [str(doc1.id), str(doc_other_proj.id)],
                },
                headers=_headers(token_a),
            ).status_code
            == 400
        )

        # 1. Multi-doc RAG report combining doc1 + doc2
        rag_stub = _MultiDocRAGServiceStub(
            {
                doc1.id: ("spec-alpha.pdf", "Alpha architecture evidence."),
                doc2.id: ("deployment-beta.docx", "Beta deployment evidence."),
            }
        )
        app.dependency_overrides[get_report_rag_service] = lambda: rag_stub

        rep_res = client.post(
            "/api/v1/reports/generate",
            json={
                "title": "Multi-Document Architecture & Rollout",
                "category": "research_report",
                "project_id": str(proj_a_id),
                "document_ids": [str(doc1.id), str(doc2.id)],
                "instructions": "Compare both architecture and rollout documents.",
            },
            headers=_headers(token_a),
        )
        assert rep_res.status_code == 201
        rep = rep_res.json()
        assert rep["status"] == "completed"
        assert rep["used_rag"] is True
        assert rep["document_ids"] == [str(doc1.id), str(doc2.id)]
        assert rep["document_names"] == ["spec-alpha.pdf", "deployment-beta.docx"]
        cited_doc_names = {c["document_name"] for c in rep["citations"]}
        assert cited_doc_names == {"spec-alpha.pdf", "deployment-beta.docx"}

        # Multi-doc PDF & DOCX exports list both document names
        pdf_bytes = client.get(
            f"/api/v1/reports/{rep['id']}/export/pdf",
            headers=_headers(token_a),
        ).content
        pdf_text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_bytes)).pages)
        assert "spec-alpha.pdf" in pdf_text
        assert "deployment-beta.docx" in pdf_text

        docx_bytes = client.get(
            f"/api/v1/reports/{rep['id']}/export/docx",
            headers=_headers(token_a),
        ).content
        docx_paras = "\n".join(p.text for p in DocxReader(io.BytesIO(docx_bytes)).paragraphs)
        assert "spec-alpha.pdf" in docx_paras
        assert "deployment-beta.docx" in docx_paras

        # 2. Multi-doc DocumentExtraction fallback when embeddings are disabled
        app.dependency_overrides[get_report_rag_service] = (
            lambda: _StubDisabledEmbeddingRAGService()
        )
        ext_multi = client.post(
            "/api/v1/reports/generate",
            json={
                "title": "Multi-Doc Extraction Fallback",
                "category": "document_summary",
                "document_ids": [str(doc1.id), str(doc2.id)],
            },
            headers=_headers(token_a),
        )
        assert ext_multi.status_code == 201
        ext_body = ext_multi.json()
        assert ext_body["status"] == "completed"
        assert ext_body["grounding_status"] == "extraction_grounded"
        assert ext_body["document_ids"] == [str(doc1.id), str(doc2.id)]
        assert {c["document_name"] for c in ext_body["citations"]} == {
            "spec-alpha.pdf",
            "deployment-beta.docx",
        }
    finally:
        app.dependency_overrides.pop(get_ai_runtime, None)
        app.dependency_overrides.pop(get_report_rag_service, None)
