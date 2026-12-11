from pathlib import Path

import pytest

from app.core.config import get_settings
from app.services.storage_service import LocalStorageBackend, StorageError
from tests.conftest import register_and_login


def test_document_upload_list_download_delete_and_ownership(client, isolated_storage):
    owner = register_and_login(client, full_name="Doc Owner", email="docowner@raiha.ai")
    other = register_and_login(client, full_name="Other User", email="otherdoc@raiha.ai")

    owner_headers = {"Authorization": f"Bearer {owner['access_token']}"}
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}

    # Create a project owned by owner
    proj = client.post(
        "/api/v1/projects",
        json={"name": "Architecture", "description": "Specs"},
        headers=owner_headers,
    ).json()

    pdf_payload = b"%PDF-1.4\n1 0 obj\n<< /Title (RAIHA Spec) >>\nendobj\n%%EOF"
    upload_res = client.post(
        "/api/v1/documents/upload",
        headers=owner_headers,
        data={"project_id": proj["id"]},
        files={"file": ("../../evil/Project_Proposal.pdf", pdf_payload, "application/pdf")},
    )
    assert upload_res.status_code == 201, upload_res.text
    doc = upload_res.json()
    doc_id = doc["id"]

    # Path traversal stripped in original_filename and server filename randomized
    assert doc["original_filename"] == "Project_Proposal.pdf"
    assert doc["filename"] != "Project_Proposal.pdf"
    assert doc["filename"].endswith(".pdf")
    assert doc["file_type"] == "PDF"
    assert doc["file_size"] == len(pdf_payload)
    assert doc["project_id"] == proj["id"]

    # Stored strictly inside isolated storage outside public/static dirs
    stored_files = list(Path(isolated_storage).rglob("*.pdf"))
    assert len(stored_files) == 1
    assert stored_files[0].read_bytes() == pdf_payload

    # Ownership restrictions for another user
    assert client.get(f"/api/v1/documents/{doc_id}", headers=other_headers).status_code == 403
    assert (
        client.get(f"/api/v1/documents/{doc_id}/download", headers=other_headers).status_code
        == 403
    )
    assert (
        client.delete(f"/api/v1/documents/{doc_id}", headers=other_headers).status_code == 403
    )

    # Another user cannot upload into owner's project
    forbidden_proj_upload = client.post(
        "/api/v1/documents/upload",
        headers=other_headers,
        data={"project_id": proj["id"]},
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert forbidden_proj_upload.status_code == 403

    # Owner download returns exact bytes
    dl_res = client.get(
        f"/api/v1/documents/{doc_id}/download", headers=owner_headers
    )
    assert dl_res.status_code == 200
    assert dl_res.content == pdf_payload
    assert "Project_Proposal.pdf" in dl_res.headers.get("content-disposition", "")

    # Owner list & search
    list_res = client.get(
        "/api/v1/documents?file_type=PDF&search=Proposal", headers=owner_headers
    )
    assert list_res.status_code == 200
    assert list_res.json()["total"] == 1

    # Owner delete removes DB row and file from disk
    del_res = client.delete(f"/api/v1/documents/{doc_id}", headers=owner_headers)
    assert del_res.status_code == 204
    assert list(Path(isolated_storage).rglob("*.pdf")) == []
    assert client.get(f"/api/v1/documents/{doc_id}", headers=owner_headers).status_code == 404


def test_document_validation_rejects_bad_extensions_mimes_empty_and_oversize(
    client, monkeypatch
):
    owner = register_and_login(client, full_name="Validator", email="val@raiha.ai")
    headers = {"Authorization": f"Bearer {owner['access_token']}"}

    # Disallowed extension (.exe / .html)
    bad_ext = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("malware.exe", b"MZ...", "application/octet-stream")},
    )
    assert bad_ext.status_code == 400

    # Mismatched MIME type for .pdf
    bad_mime = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("fake.pdf", b"<html>not pdf</html>", "text/html")},
    )
    assert bad_mime.status_code == 415

    # Spoofed PDF content with application/pdf header
    bad_sig = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("fake.pdf", b"not actually a pdf", "application/pdf")},
    )
    assert bad_sig.status_code == 400

    # Empty file rejected
    empty_res = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    assert empty_res.status_code == 400

    # Exceeds max upload size limit
    settings = get_settings()
    monkeypatch.setattr(settings, "max_upload_size_bytes", 10)
    oversize_res = client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("big.txt", b"0123456789ABCDEF", "text/plain")},
    )
    assert oversize_res.status_code == 413


def test_local_storage_blocks_path_traversal(tmp_path: Path):
    storage = LocalStorageBackend(tmp_path / "vault")
    with pytest.raises(StorageError):
        storage.save_bytes("../escape.txt", b"nope")
    with pytest.raises(StorageError):
        storage.save_bytes("nested/../../escape.txt", b"nope")
    with pytest.raises(StorageError):
        storage.open_path("bad\x00key.txt")
