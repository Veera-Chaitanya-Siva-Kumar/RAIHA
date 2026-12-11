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
