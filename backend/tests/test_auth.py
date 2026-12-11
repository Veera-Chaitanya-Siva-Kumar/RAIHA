from tests.conftest import register_and_login


def test_user_registration_and_duplicate_email(client):
    res = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Veera Chaitanya",
            "email": "Veera@Raiha.AI",
            "password": "StrongPassword99",
        },
    )
    assert res.status_code == 201
    data = res.json()
    assert data["email"] == "veera@raiha.ai"
    assert data["role"] == "developer"
    assert "hashed_password" not in data
    assert "password" not in data

    dup = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Veera Chaitanya",
            "email": "veera@raiha.ai",
            "password": "StrongPassword99",
        },
    )
    assert dup.status_code == 409


def test_login_invalid_credentials_rejected(client):
    client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Veera Chaitanya",
            "email": "user@raiha.ai",
            "password": "ValidPassword1",
        },
    )

    bad_pw = client.post(
        "/api/v1/auth/login",
        json={"email": "user@raiha.ai", "password": "WrongPassword1"},
    )
    assert bad_pw.status_code == 401

    unknown = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@raiha.ai", "password": "ValidPassword1"},
    )
    assert unknown.status_code == 401


def test_me_requires_valid_access_token(client):
    no_auth = client.get("/api/v1/auth/me")
    assert no_auth.status_code == 401

    bad_auth = client.get(
        "/api/v1/auth/me", headers={"Authorization": "Bearer not.a.jwt"}
    )
    assert bad_auth.status_code == 401

    tokens = register_and_login(
        client, full_name="Alice Dev", email="alice@raiha.ai"
    )
    me_res = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert me_res.status_code == 200
    assert me_res.json()["email"] == "alice@raiha.ai"

    # Refresh token must not be accepted as access token
    wrong_type = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {tokens['refresh_token']}"},
    )
    assert wrong_type.status_code == 401


def test_refresh_rotation_reuse_detection_and_logout(client):
    tokens = register_and_login(
        client, full_name="Bob Tester", email="bob@raiha.ai"
    )
    old_refresh = tokens["refresh_token"]

    # Rotate once -> succeeds
    rot_res = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": old_refresh}
    )
    assert rot_res.status_code == 200
    new_tokens = rot_res.json()
    assert new_tokens["refresh_token"] != old_refresh

    # Reusing already rotated refresh token -> rejected & revokes family
    reuse_res = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": old_refresh}
    )
    assert reuse_res.status_code == 401

    after_reuse = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": new_tokens["refresh_token"]},
    )
    assert after_reuse.status_code == 401

    # Fresh login + explicit logout -> refresh token revoked
    fresh = client.post(
        "/api/v1/auth/login",
        json={"email": "bob@raiha.ai", "password": "RaihaSecure123"},
    ).json()
    logout_res = client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": fresh["refresh_token"]},
        headers={"Authorization": f"Bearer {fresh['access_token']}"},
    )
    assert logout_res.status_code == 200

    post_logout_refresh = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": fresh["refresh_token"]}
    )
    assert post_logout_refresh.status_code == 401
