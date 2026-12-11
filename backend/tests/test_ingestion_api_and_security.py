import io
import json
import uuid
import zipfile
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.ingestion.jobs.worker import IngestionWorker
from app.models.ingestion import DocumentProcessingJob
from app.services.storage_service import LocalStorageBackend
from tests.conftest import register_and_login
from tests.synthetic_docs import build_synthetic_docx, build_synthetic_pdf


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_upload_validation_and_job_enqueue(
    client, db_session: Session, tmp_path: Path
):
    auth = register_and_login(
        client, full_name="Upload Validator", email="upload-val@raiha.ai"
    )
    headers = _headers(auth["access_token"])

    pdf_path = build_synthetic_pdf(
        tmp_path / "spec.pdf",
        ["Page 1 RAIHA architecture", "Page 2 durable worker"],
        title="RAIHA Spec",
    )
    docx_path = build_synthetic_docx(tmp_path / "notes.docx")

    # 1. Valid PDF -> queued + job created
    pdf_resp = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("spec.pdf", pdf_path.read_bytes(), "application/pdf")},
    )
    assert pdf_resp.status_code == 201, pdf_resp.text
    pdf_doc = pdf_resp.json()
    assert pdf_doc["processing_status"] == "queued"

    # 2. Valid DOCX -> queued + job created
    docx_resp = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={
            "file": (
                "notes.docx",
                docx_path.read_bytes(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert docx_resp.status_code == 201, docx_resp.text
    assert docx_resp.json()["processing_status"] == "queued"

    # 3. Valid TXT with UTF-8 BOM -> queued
    txt_bytes = "\ufeffRAIHA Document Intelligence\nLine two content.".encode("utf-8")
    txt_resp = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("../../traversal.txt", txt_bytes, "text/plain")},
    )
    assert txt_resp.status_code == 201, txt_resp.text
    txt_doc = txt_resp.json()
    assert txt_doc["processing_status"] == "queued"
    assert txt_doc["original_filename"] == "traversal.txt"

    # 4. Non-extractable CSV stays pending with zero processing jobs
    csv_resp = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("metrics.csv", b"a,b\n1,2\n", "text/csv")},
    )
    assert csv_resp.status_code == 201, csv_resp.text
    csv_doc = csv_resp.json()
    assert csv_doc["processing_status"] == "pending"
    csv_jobs = db_session.scalars(
        select(DocumentProcessingJob).where(
            DocumentProcessingJob.document_id == uuid.UUID(csv_doc["id"])
        )
    ).all()
    assert csv_jobs == []

    # 5. Malformed DOCX (non-ZIP) -> 400
    bad_docx = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={
            "file": (
                "broken.docx",
                b"not a zip archive",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert bad_docx.status_code == 400

    # 6. ZIP missing word/document.xml -> 400
    fake_zip_buf = io.BytesIO()
    with zipfile.ZipFile(fake_zip_buf, "w") as zf:
        zf.writestr("hello.txt", "not a docx")
    missing_xml_docx = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={
            "file": (
                "fake.docx",
                fake_zip_buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )
    assert missing_xml_docx.status_code == 400

    # 7. Binary null bytes disguised as TXT -> 400
    binary_txt = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("binary.txt", b"ELF\x00\x01\x02\x03", "text/plain")},
    )
    assert binary_txt.status_code == 400

    # 8. Empty file rejected -> 400; wrong MIME type rejected -> 415
    empty_txt = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    assert empty_txt.status_code == 400

    bad_mime = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("report.pdf", pdf_path.read_bytes(), "text/html")},
    )
    assert bad_mime.status_code == 415


def test_processing_endpoints_lifecycle_and_retry_guards(
    client,
    db_session: Session,
    isolated_storage: Path,
    tmp_path: Path,
):
    auth = register_and_login(
        client, full_name="Pipeline API Tester", email="pipeline-api@raiha.ai"
    )
    headers = _headers(auth["access_token"])
    storage_backend = LocalStorageBackend(isolated_storage)

    # Create project and upload a multi-page PDF associated with the project
    proj_resp = client.post(
        "/api/v1/projects",
        headers=headers,
        json={"name": "RAIHA Ingestion", "description": "Milestone 2D"},
    )
    assert proj_resp.status_code == 201
    project_id = proj_resp.json()["id"]

    pdf_path = build_synthetic_pdf(
        tmp_path / "handbook.pdf",
        [
            "Chapter 1: RAIHA Core Architecture\n" + ("Enterprise intelligence. " * 25),
            "Chapter 2: Durable PostgreSQL Queue\n" + ("Atomic job claims. " * 25),
        ],
        title="RAIHA Handbook",
    )
    upload_resp = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        data={"project_id": project_id},
        files={"file": ("handbook.pdf", pdf_path.read_bytes(), "application/pdf")},
    )
    assert upload_resp.status_code == 201
    doc_id = upload_resp.json()["id"]

    # Initial status is queued with zero chunks and no storage_path exposed
    initial_status = client.get(
        f"/api/v1/documents/{doc_id}/processing-status",
        headers=headers,
    )
    assert initial_status.status_code == 200
    status_body = initial_status.json()
    assert status_body["processing_status"] == "queued"
    assert status_body["chunks_count"] == 0
    assert status_body["latest_job"] is not None
    assert status_body["latest_job"]["status"] == "queued"
    assert "storage_path" not in json.dumps(status_body)
    first_job_id = status_body["latest_job"]["id"]

    # Duplicate retry rejected while queued
    dup_retry = client.post(
        f"/api/v1/documents/{doc_id}/retry-processing",
        headers=headers,
    )
    assert dup_retry.status_code == 409

    # Run durable worker once to process the queued PDF
    SessionFactory = sessionmaker(
        bind=db_session.get_bind(),
        autoflush=False,
        expire_on_commit=False,
    )
    worker = IngestionWorker(
        session_factory=SessionFactory,
        storage=storage_backend,
        worker_id="api-test-worker",
    )
    assert worker.run_once() is True

    # Completed status and metadata checks
    done_status = client.get(
        f"/api/v1/documents/{doc_id}/processing-status",
        headers=headers,
    )
    assert done_status.status_code == 200
    done_body = done_status.json()
    assert done_body["processing_status"] == "completed"
    assert done_body["page_count"] == 2
    assert done_body["word_count"] > 10
    assert done_body["char_count"] > 100
    assert done_body["chunks_count"] >= 1
    assert done_body["latest_job"]["status"] == "completed"
    assert done_body["latest_job"]["attempt_count"] == 1
    assert "storage_path" not in json.dumps(done_body)
    assert str(isolated_storage) not in json.dumps(done_body)

    # Job lookup endpoint
    job_resp = client.get(
        f"/api/v1/processing/jobs/{first_job_id}",
        headers=headers,
    )
    assert job_resp.status_code == 200
    job_body = job_resp.json()
    assert job_body["id"] == first_job_id
    assert job_body["status"] == "completed"
    assert job_body["project_id"] == project_id

    # Paginated chunks endpoint
    chunks_resp = client.get(
        f"/api/v1/documents/{doc_id}/chunks?limit=1&offset=0",
        headers=headers,
    )
    assert chunks_resp.status_code == 200
    chunks_body = chunks_resp.json()
    assert chunks_body["total"] == done_body["chunks_count"]
    assert chunks_body["limit"] == 1
    assert chunks_body["offset"] == 0
    assert len(chunks_body["items"]) == 1
    first_chunk = chunks_body["items"][0]
    assert first_chunk["chunk_index"] == 0
    assert first_chunk["page_numbers"]
    assert first_chunk["token_count_estimate"] > 0
    assert "storage_path" not in json.dumps(chunks_body)

    # Manual retry after terminal status succeeds (202 Accepted)
    retry_resp = client.post(
        f"/api/v1/documents/{doc_id}/retry-processing",
        headers=headers,
    )
    assert retry_resp.status_code == 202
    retry_job = retry_resp.json()
    assert retry_job["id"] != first_job_id
    assert retry_job["status"] == "queued"

    # Non-extractable CSV retry -> 400
    csv_resp = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("data.csv", b"col1,col2\n1,2\n", "text/csv")},
    )
    assert csv_resp.status_code == 201
    csv_id = csv_resp.json()["id"]
    csv_retry = client.post(
        f"/api/v1/documents/{csv_id}/retry-processing",
        headers=headers,
    )
    assert csv_retry.status_code == 400

    # Deleting document cascades processing jobs cleanly
    del_resp = client.delete(f"/api/v1/documents/{doc_id}", headers=headers)
    assert del_resp.status_code == 204
    assert (
        client.get(
            f"/api/v1/documents/{doc_id}/processing-status",
            headers=headers,
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/processing/jobs/{first_job_id}",
            headers=headers,
        ).status_code
        == 404
    )


def test_ingestion_endpoints_enforce_auth_and_cross_user_isolation(
    client,
    tmp_path: Path,
):
    owner_auth = register_and_login(
        client, full_name="Doc Owner", email="doc-owner@raiha.ai"
    )
    other_auth = register_and_login(
        client, full_name="Other User", email="doc-other@raiha.ai"
    )
    owner_headers = _headers(owner_auth["access_token"])
    other_headers = _headers(other_auth["access_token"])

    pdf_path = build_synthetic_pdf(
        tmp_path / "confidential.pdf",
        ["Confidential quarterly figures for owner only."],
    )
    upload_resp = client.post(
        "/api/v1/documents/upload",
        headers=owner_headers,
        files={"file": ("confidential.pdf", pdf_path.read_bytes(), "application/pdf")},
    )
    assert upload_resp.status_code == 201
    doc_id = upload_resp.json()["id"]

    status_resp = client.get(
        f"/api/v1/documents/{doc_id}/processing-status",
        headers=owner_headers,
    )
    assert status_resp.status_code == 200
    job_id = status_resp.json()["latest_job"]["id"]

    # Unauthenticated requests -> 401
    assert client.get(f"/api/v1/documents/{doc_id}/processing-status").status_code == 401
    assert client.get(f"/api/v1/documents/{doc_id}/chunks").status_code == 401
    assert client.post(f"/api/v1/documents/{doc_id}/retry-processing").status_code == 401
    assert client.get(f"/api/v1/processing/jobs/{job_id}").status_code == 401

    # Cross-user access -> 403 Forbidden
    assert (
        client.get(
            f"/api/v1/documents/{doc_id}/processing-status",
            headers=other_headers,
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/documents/{doc_id}/chunks",
            headers=other_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/documents/{doc_id}/retry-processing",
            headers=other_headers,
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/processing/jobs/{job_id}",
            headers=other_headers,
        ).status_code
        == 403
    )

    # Unknown IDs -> 404
    missing_id = str(uuid.uuid4())
    assert (
        client.get(
            f"/api/v1/documents/{missing_id}/processing-status",
            headers=owner_headers,
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/processing/jobs/{missing_id}",
            headers=owner_headers,
        ).status_code
        == 404
    )
