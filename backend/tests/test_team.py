"""Backend API, security, invitation-lifecycle & RBAC tests for Phase 2.5 Team Workspace."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models.team import TeamInvitation
from tests.conftest import register_and_login


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _auth_token(client, email: str, full_name: str) -> str:
    return register_and_login(client, full_name=full_name, email=email)["access_token"]


def test_team_endpoints_require_authentication(client):
    uid = uuid.uuid4()
    assert client.get("/api/v1/team").status_code == 401
    assert client.patch("/api/v1/team/settings", json={"name": "New"}).status_code == 401
    assert client.post("/api/v1/team/invitations", json={"email": "a@example.com"}).status_code == 401
    assert client.post("/api/v1/team/invitations/accept", json={"token": "x" * 24}).status_code == 401
    assert client.post("/api/v1/team/invitations/reject", json={"token": "x" * 24}).status_code == 401
    assert client.post(f"/api/v1/team/invitations/{uid}/respond", json={"action": "accept"}).status_code == 401
    assert client.post(f"/api/v1/team/invitations/{uid}/resend").status_code == 401
    assert client.post(f"/api/v1/team/invitations/{uid}/revoke").status_code == 401
    assert client.patch(f"/api/v1/team/members/{uid}/role", json={"role": "admin"}).status_code == 401
    assert client.delete(f"/api/v1/team/members/{uid}").status_code == 401


def test_team_invitations_security_expiration_single_use_and_rbac(client, db_session: Session):
    owner_tok = _auth_token(client, "owner@example.com", "Alice Owner")
    member_tok = _auth_token(client, "member@example.com", "Bob Member")
    admin_tok = _auth_token(client, "admin@example.com", "Carol Admin")
    outsider_tok = _auth_token(client, "outsider@example.com", "Dave Outsider")

    # 1. Owner loads workspace (auto-bootstrap) — never leaks sensitive auth data
    dash_res = client.get("/api/v1/team", headers=_headers(owner_tok))
    assert dash_res.status_code == 200
    dash = dash_res.json()
    assert dash["email_delivery_configured"] is False
    assert dash["team"]["total_members"] == 1
    assert dash["team"]["current_user_role"] == "owner"
    owner_member_id = dash["members"][0]["id"]
    assert "hashed_password" not in dash["members"][0]

    # Final owner cannot be demoted or removed
    assert (
        client.patch(
            f"/api/v1/team/members/{owner_member_id}/role",
            json={"role": "admin"},
            headers=_headers(owner_tok),
        ).status_code
        == 400
    )
    assert (
        client.delete(
            f"/api/v1/team/members/{owner_member_id}",
            headers=_headers(owner_tok),
        ).status_code
        == 400
    )

    # 2. Invite Bob as member -> receives single-use token, hashed in DB
    inv_bob_res = client.post(
        "/api/v1/team/invitations",
        json={"email": "member@example.com", "role": "member", "expires_in_days": 7},
        headers=_headers(owner_tok),
    )
    assert inv_bob_res.status_code == 201
    inv_bob = inv_bob_res.json()
    bob_token = inv_bob["invitation_token"]
    assert bob_token
    assert inv_bob["invitation_link_path"].startswith("/team?invite=")
    assert inv_bob["delivery_mode"] == "link_only"

    # DB stores hash, not raw token
    db_inv = db_session.get(TeamInvitation, uuid.UUID(inv_bob["id"]))
    assert db_inv is not None
    assert db_inv.token_hash != bob_token
    assert len(db_inv.token_hash) == 64

    # Dashboard GET must NOT expose raw token again
    dash_after_inv = client.get("/api/v1/team", headers=_headers(owner_tok)).json()
    assert dash_after_inv["team"]["pending_invitations"] == 1
    assert dash_after_inv["invitations"][0]["invitation_token"] is None

    # Duplicate active pending invitation prevented
    assert (
        client.post(
            "/api/v1/team/invitations",
            json={"email": "MEMBER@example.com", "role": "member"},
            headers=_headers(owner_tok),
        ).status_code
        == 409
    )

    # Outsider cannot accept Bob's invitation
    assert (
        client.post(
            "/api/v1/team/invitations/accept",
            json={"token": bob_token},
            headers=_headers(outsider_tok),
        ).status_code
        == 403
    )

    # Resend rotates token and invalidates the old token
    resend_res = client.post(
        f"/api/v1/team/invitations/{inv_bob['id']}/resend",
        headers=_headers(owner_tok),
    )
    assert resend_res.status_code == 200
    bob_token_v2 = resend_res.json()["invitation_token"]
    assert bob_token_v2 and bob_token_v2 != bob_token
    assert resend_res.json()["resend_count"] == 1

    # Old token is invalid now
    assert (
        client.post(
            "/api/v1/team/invitations/accept",
            json={"token": bob_token},
            headers=_headers(member_tok),
        ).status_code
        == 404
    )

    # Bob accepts with rotated token -> single-use
    acc_bob = client.post(
        "/api/v1/team/invitations/accept",
        json={"token": bob_token_v2},
        headers=_headers(member_tok),
    )
    assert acc_bob.status_code == 200
    assert acc_bob.json()["status"] == "accepted"

    # Replaying single-use token is rejected (409)
    assert (
        client.post(
            "/api/v1/team/invitations/accept",
            json={"token": bob_token_v2},
            headers=_headers(member_tok),
        ).status_code
        == 409
    )

    # 3. Member (Bob) cannot invite, update roles, remove, or rename team (403)
    bob_dash = client.get("/api/v1/team", headers=_headers(member_tok)).json()
    assert bob_dash["team"]["id"] == dash["team"]["id"]
    assert bob_dash["team"]["current_user_role"] == "member"
    assert (
        client.post(
            "/api/v1/team/invitations",
            json={"email": "outsider@example.com", "role": "member"},
            headers=_headers(member_tok),
        ).status_code
        == 403
    )
    assert (
        client.patch(
            "/api/v1/team/settings",
            json={"name": "Hacked"},
            headers=_headers(member_tok),
        ).status_code
        == 403
    )

    # 4. Invite Carol as Admin, Carol accepts, then test Admin vs Owner RBAC boundaries
    inv_carol = client.post(
        "/api/v1/team/invitations",
        json={"email": "admin@example.com", "role": "admin"},
        headers=_headers(owner_tok),
    ).json()
    assert (
        client.post(
            "/api/v1/team/invitations/accept",
            json={"token": inv_carol["invitation_token"]},
            headers=_headers(admin_tok),
        ).status_code
        == 200
    )

    # Admin CANNOT invite another Admin (403), CANNOT promote self/others to Owner/Admin (403), CANNOT demote/remove Owner (403)
    assert (
        client.post(
            "/api/v1/team/invitations",
            json={"email": "outsider@example.com", "role": "admin"},
            headers=_headers(admin_tok),
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/team/members/{owner_member_id}/role",
            json={"role": "member"},
            headers=_headers(admin_tok),
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/v1/team/members/{owner_member_id}",
            headers=_headers(admin_tok),
        ).status_code
        == 403
    )
    assert (
        client.patch(
            "/api/v1/team/settings",
            json={"name": "Admin Rename"},
            headers=_headers(admin_tok),
        ).status_code
        == 403
    )

    # Admin CAN invite a Member (Dave) -> then revoke / reject / expire flows
    inv_dave_res = client.post(
        "/api/v1/team/invitations",
        json={"email": "outsider@example.com", "role": "member"},
        headers=_headers(admin_tok),
    )
    assert inv_dave_res.status_code == 201
    dave_inv = inv_dave_res.json()

    # Revoke invitation cleanly
    rev_res = client.post(
        f"/api/v1/team/invitations/{dave_inv['id']}/revoke",
        headers=_headers(admin_tok),
    )
    assert rev_res.status_code == 200
    assert rev_res.json()["status"] == "revoked"
    assert (
        client.post(
            "/api/v1/team/invitations/accept",
            json={"token": dave_inv["invitation_token"]},
            headers=_headers(outsider_tok),
        ).status_code
        == 409
    )

    # New invite to Dave -> Reject flow
    inv_dave2 = client.post(
        "/api/v1/team/invitations",
        json={"email": "outsider@example.com", "role": "member"},
        headers=_headers(owner_tok),
    ).json()
    rej_res = client.post(
        "/api/v1/team/invitations/reject",
        json={"token": inv_dave2["invitation_token"]},
        headers=_headers(outsider_tok),
    )
    assert rej_res.status_code == 200
    assert rej_res.json()["status"] == "rejected"

    # New invite to Dave -> Expiration enforcement (410 Gone)
    inv_dave3 = client.post(
        "/api/v1/team/invitations",
        json={"email": "outsider@example.com", "role": "member"},
        headers=_headers(owner_tok),
    ).json()
    exp_row = db_session.get(TeamInvitation, uuid.UUID(inv_dave3["id"]))
    assert exp_row is not None
    exp_row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    db_session.commit()

    assert (
        client.post(
            "/api/v1/team/invitations/accept",
            json={"token": inv_dave3["invitation_token"]},
            headers=_headers(outsider_tok),
        ).status_code
        == 410
    )

    # 5. Owner promotes Carol to Owner -> now Alice can step down or be removed cleanly
    team_view = client.get("/api/v1/team", headers=_headers(owner_tok)).json()
    carol_member = next(m for m in team_view["members"] if m["email"] == "admin@example.com")
    bob_member = next(m for m in team_view["members"] if m["email"] == "member@example.com")

    prom_res = client.patch(
        f"/api/v1/team/members/{carol_member['id']}/role",
        json={"role": "owner"},
        headers=_headers(owner_tok),
    )
    assert prom_res.status_code == 200
    assert prom_res.json()["role"] == "owner"

    # Admin/Owner removes Bob and renames workspace
    assert (
        client.delete(
            f"/api/v1/team/members/{bob_member['id']}",
            headers=_headers(owner_tok),
        ).status_code
        == 204
    )
    rename_res = client.patch(
        "/api/v1/team/settings",
        json={"name": "RAIHA Enterprise Core"},
        headers=_headers(owner_tok),
    )
    assert rename_res.status_code == 200
    assert rename_res.json()["name"] == "RAIHA Enterprise Core"

    final_dash = client.get("/api/v1/team?search=Carol", headers=_headers(owner_tok)).json()
    assert final_dash["team"]["total_members"] == 2
    assert len(final_dash["members"]) == 1
    assert final_dash["members"][0]["email"] == "admin@example.com"
    actions = {entry["action"] for entry in final_dash["recent_activity"]}
    assert {
        "workspace_created",
        "member_invited",
        "invitation_resent",
        "invitation_accepted",
        "invitation_revoked",
        "invitation_rejected",
        "role_updated",
        "member_removed",
        "team_updated",
    }.issubset(actions)
