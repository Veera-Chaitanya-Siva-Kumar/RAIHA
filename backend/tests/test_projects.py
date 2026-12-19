from tests.conftest import register_and_login


def test_project_crud_and_ownership_isolation(client):
    owner_tokens = register_and_login(
        client, full_name="Owner One", email="owner1@raiha.ai"
    )
    other_tokens = register_and_login(
        client, full_name="Other Two", email="other2@raiha.ai"
    )

    owner_headers = {"Authorization": f"Bearer {owner_tokens['access_token']}"}
    other_headers = {"Authorization": f"Bearer {other_tokens['access_token']}"}

    # Unauthenticated rejected
    assert client.get("/api/v1/projects").status_code == 401

    # Create
    create_res = client.post(
        "/api/v1/projects",
        json={"name": "RAIHA Core", "description": "Primary enterprise workspace"},
        headers=owner_headers,
    )
    assert create_res.status_code == 201
    project = create_res.json()
    project_id = project["id"]
    assert project["name"] == "RAIHA Core"

    # Duplicate project name for same owner rejected
    dup_res = client.post(
        "/api/v1/projects",
        json={"name": "RAIHA Core", "description": "Duplicate"},
        headers=owner_headers,
    )
    assert dup_res.status_code == 409

    # List isolated per owner
    owner_list = client.get("/api/v1/projects", headers=owner_headers).json()
    assert owner_list["total"] == 1
    other_list = client.get("/api/v1/projects", headers=other_headers).json()
    assert other_list["total"] == 0

    # Other user cannot read, patch, or delete
    assert client.get(f"/api/v1/projects/{project_id}", headers=other_headers).status_code == 403
    assert (
        client.patch(
            f"/api/v1/projects/{project_id}",
            json={"name": "Hijacked"},
            headers=other_headers,
        ).status_code
        == 403
    )
    assert client.delete(f"/api/v1/projects/{project_id}", headers=other_headers).status_code == 403

    # Owner can update
    patch_res = client.patch(
        f"/api/v1/projects/{project_id}",
        json={"name": "RAIHA EAIOS", "description": "Updated"},
        headers=owner_headers,
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["name"] == "RAIHA EAIOS"

    # Owner can delete
    del_res = client.delete(f"/api/v1/projects/{project_id}", headers=owner_headers)
    assert del_res.status_code == 204
    assert client.get(f"/api/v1/projects/{project_id}", headers=owner_headers).status_code == 404


def test_project_document_associations_search_sort_and_safe_unlink(client, db_session):
    from sqlalchemy import select
    from app.models.document import Document
    from app.models.ingestion import DocumentChunk, DocumentExtraction

    owner_tokens = register_and_login(
        client, full_name="Proj Owner", email="proj-owner@raiha.ai"
    )
    other_tokens = register_and_login(
        client, full_name="Proj Other", email="proj-other@raiha.ai"
    )
    owner_h = {"Authorization": f"Bearer {owner_tokens['access_token']}"}
    other_h = {"Authorization": f"Bearer {other_tokens['access_token']}"}

    # Create two projects
    p_alpha = client.post(
        "/api/v1/projects",
        json={"name": "Alpha Architecture", "description": "Core design"},
        headers=owner_h,
    ).json()
    p_beta = client.post(
        "/api/v1/projects",
        json={"name": "Beta Ops", "description": "Operations runbooks"},
        headers=owner_h,
    ).json()

    # Upload an unassigned TXT document as owner
    up_res = client.post(
        "/api/v1/documents/upload",
        headers=owner_h,
        files={"file": ("proj_notes.txt", b"RAIHA project notes content", "text/plain")},
    )
    assert up_res.status_code == 201
    doc_id = up_res.json()["id"]

    # Attach document to Alpha
    attach_res = client.post(
        f"/api/v1/projects/{p_alpha['id']}/documents/{doc_id}",
        headers=owner_h,
    )
    assert attach_res.status_code == 200
    assert attach_res.json()["project_id"] == p_alpha["id"]

    # Cross-tenant attach rejected
    other_proj = client.post(
        "/api/v1/projects",
        json={"name": "Other Project", "description": None},
        headers=other_h,
    ).json()
    assert (
        client.post(
            f"/api/v1/projects/{other_proj['id']}/documents/{doc_id}",
            headers=other_h,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/projects/{p_alpha['id']}/documents/{doc_id}",
            headers=other_h,
        ).status_code
        == 403
    )

    # Search & sort check + document_count populated
    searched = client.get(
        "/api/v1/projects?search=Alpha&sort_by=name&sort_order=asc",
        headers=owner_h,
    ).json()
    assert searched["total"] == 1
    assert searched["items"][0]["id"] == p_alpha["id"]
    assert searched["items"][0]["document_count"] == 1
    assert searched["items"][0]["status"] == "active"

    # Detach document safely without deleting document record
    detach_res = client.delete(
        f"/api/v1/projects/{p_alpha['id']}/documents/{doc_id}",
        headers=owner_h,
    )
    assert detach_res.status_code == 200
    assert detach_res.json()["project_id"] is None

    # Detaching again returns 404 (not associated)
    assert (
        client.delete(
            f"/api/v1/projects/{p_alpha['id']}/documents/{doc_id}",
            headers=owner_h,
        ).status_code
        == 404
    )

    # Re-attach to Beta and then delete Beta -> document record stays intact with project_id=None
    assert (
        client.post(
            f"/api/v1/projects/{p_beta['id']}/documents/{doc_id}",
            headers=owner_h,
        ).status_code
        == 200
    )
    assert client.delete(f"/api/v1/projects/{p_beta['id']}", headers=owner_h).status_code == 204

    doc_after = client.get(f"/api/v1/documents/{doc_id}", headers=owner_h)
    assert doc_after.status_code == 200
    assert doc_after.json()["project_id"] is None
    assert db_session.scalar(select(Document.id).where(Document.id == doc_after.json()["id"])) is not None
    # Confirm extraction/chunk query types imported cleanly without error
    assert db_session.scalars(select(DocumentExtraction)).all() is not None
    assert db_session.scalars(select(DocumentChunk)).all() is not None
