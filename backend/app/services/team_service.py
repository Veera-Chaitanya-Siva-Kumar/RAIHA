from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.team import Team, TeamAuditLog, TeamInvitation, TeamMember
from app.models.user import User
from app.schemas.team import (
    IncomingInvitationResponse,
    TeamAuditLogResponse,
    TeamDashboardResponse,
    TeamInfoResponse,
    TeamInvitationCreateRequest,
    TeamInvitationResponse,
    TeamMemberResponse,
    TeamMemberRoleUpdateRequest,
    TeamPermissionSummary,
    TeamRoleLiteral,
    TeamRoleMatrixItem,
    TeamSettingsUpdateRequest,
    TeamSummaryOption,
)

_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9]+")

ROLE_PERMISSIONS: dict[str, TeamPermissionSummary] = {
    "owner": TeamPermissionSummary(
        manage_team_settings=True,
        manage_members=True,
        can_invite_admin=True,
        can_assign_owner=True,
        manage_projects=True,
        access_shared_documents=True,
        use_ai_features=True,
    ),
    "admin": TeamPermissionSummary(
        manage_team_settings=False,
        manage_members=True,
        can_invite_admin=False,
        can_assign_owner=False,
        manage_projects=True,
        access_shared_documents=True,
        use_ai_features=True,
    ),
    "member": TeamPermissionSummary(
        manage_team_settings=False,
        manage_members=False,
        can_invite_admin=False,
        can_assign_owner=False,
        manage_projects=True,
        access_shared_documents=True,
        use_ai_features=True,
    ),
}

ROLE_MATRIX: list[TeamRoleMatrixItem] = [
    TeamRoleMatrixItem(
        role="owner",
        label="Owner",
        description="Full workspace governance, member & role control, ownership transfer, and all AI/project capabilities.",
        permissions=ROLE_PERMISSIONS["owner"],
    ),
    TeamRoleMatrixItem(
        role="admin",
        label="Admin",
        description="Invite and manage Members, manage projects and shared documents, and use all AI capabilities.",
        permissions=ROLE_PERMISSIONS["admin"],
    ),
    TeamRoleMatrixItem(
        role="member",
        label="Member",
        description="Create and work in projects, access shared workspace documents, and execute AI agents and reports.",
        permissions=ROLE_PERMISSIONS["member"],
    ),
]


def _hash_invitation_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _make_unique_slug(name: str) -> str:
    base = _SLUG_CLEAN_RE.sub("-", name.strip().lower()).strip("-")[:60] or "workspace"
    return f"{base}-{secrets.token_hex(4)}"


def permissions_for_role(role: str) -> TeamPermissionSummary:
    return ROLE_PERMISSIONS.get(role, ROLE_PERMISSIONS["member"])


def _record_audit(
    db: Session,
    *,
    team_id: uuid.UUID,
    actor: User,
    action: str,
    detail: str,
    target_email: str | None = None,
    target_name: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    entry = TeamAuditLog(
        team_id=team_id,
        actor_user_id=actor.id,
        actor_name=actor.full_name,
        action=action,
        target_email=target_email,
        target_name=target_name,
        detail=detail,
        metadata_json=metadata or {},
    )
    db.add(entry)


def _expire_stale_invitations(db: Session, *, team_id: uuid.UUID | None = None) -> None:
    now = datetime.now(timezone.utc)
    stmt = select(TeamInvitation).where(
        TeamInvitation.status == "pending",
        TeamInvitation.expires_at <= now,
    )
    if team_id is not None:
        stmt = stmt.where(TeamInvitation.team_id == team_id)
    expired_rows = db.scalars(stmt).all()
    if expired_rows:
        for row in expired_rows:
            row.status = "expired"
        db.commit()


def _is_empty_solo_bootstrap_team(db: Session, *, team_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    team = db.get(Team, team_id)
    if team is None or team.created_by_user_id != user_id:
        return False
    member_count = int(
        db.scalar(select(func.count(TeamMember.id)).where(TeamMember.team_id == team_id)) or 0
    )
    if member_count != 1:
        return False
    invite_count = int(
        db.scalar(
            select(func.count(TeamInvitation.id)).where(TeamInvitation.team_id == team_id)
        )
        or 0
    )
    if invite_count > 0:
        return False
    return True


def get_or_bootstrap_membership(
    db: Session,
    *,
    user: User,
    team_id: uuid.UUID | None = None,
) -> tuple[Team, TeamMember]:
    memberships = db.scalars(
        select(TeamMember)
        .where(TeamMember.user_id == user.id, TeamMember.status == "active")
        .order_by(TeamMember.joined_at.desc())
    ).all()

    if team_id is not None:
        selected = next((m for m in memberships if m.team_id == team_id), None)
        if selected is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not belong to the requested workspace.",
            )
        team = db.get(Team, selected.team_id)
        assert team is not None
        return team, selected

    if memberships:
        selected = memberships[0]
        team = db.get(Team, selected.team_id)
        if team is not None:
            return team, selected

    # Auto-bootstrap an initial workspace for authenticated user with zero memberships
    workspace_name = f"{user.full_name.strip()}'s Workspace"
    team = Team(
        name=workspace_name[:150],
        slug=_make_unique_slug(workspace_name),
        created_by_user_id=user.id,
    )
    db.add(team)
    db.flush()

    member = TeamMember(
        team_id=team.id,
        user_id=user.id,
        role="owner",
        status="active",
        invited_by_user_id=user.id,
    )
    db.add(member)
    _record_audit(
        db,
        team_id=team.id,
        actor=user,
        action="workspace_created",
        detail=f"Workspace '{team.name}' initialized with {user.full_name} as Owner.",
        target_email=user.email,
        target_name=user.full_name,
    )
    db.commit()
    db.refresh(team)
    db.refresh(member)
    return team, member


def _require_manage_members(membership: TeamMember) -> None:
    if not permissions_for_role(membership.role).manage_members:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only workspace Owners or Admins can manage team members and invitations.",
        )


def _hydrate_members(
    db: Session, *, team_id: uuid.UUID, current_user_id: uuid.UUID, search: str | None = None
) -> list[TeamMemberResponse]:
    rows = db.scalars(
        select(TeamMember)
        .where(TeamMember.team_id == team_id, TeamMember.status == "active")
        .order_by(TeamMember.joined_at.asc())
    ).all()

    user_ids = {r.user_id for r in rows}
    inviter_ids = {r.invited_by_user_id for r in rows if r.invited_by_user_id}
    all_user_ids = user_ids | inviter_ids

    users_map: dict[uuid.UUID, User] = {}
    if all_user_ids:
        for u in db.scalars(select(User).where(User.id.in_(all_user_ids))).all():
            users_map[u.id] = u

    role_rank = {"owner": 0, "admin": 1, "member": 2}
    q = search.strip().lower() if search and search.strip() else None

    result: list[TeamMemberResponse] = []
    for row in rows:
        member_user = users_map.get(row.user_id)
        if member_user is None:
            continue
        if q:
            hay = f"{member_user.full_name} {member_user.email} {row.role}".lower()
            if q not in hay:
                continue
        inviter = users_map.get(row.invited_by_user_id) if row.invited_by_user_id else None
        result.append(
            TeamMemberResponse(
                id=row.id,
                user_id=row.user_id,
                full_name=member_user.full_name,
                email=member_user.email,
                role=row.role,
                status=row.status,
                is_active_account=bool(member_user.is_active),
                joined_at=row.joined_at,
                invited_by_name=inviter.full_name if inviter else None,
                is_current_user=row.user_id == current_user_id,
            )
        )

    result.sort(key=lambda item: (role_rank.get(item.role, 9), item.joined_at))
    return result


def _hydrate_invitations(
    db: Session, *, team: Team, status_filter: str | None = None
) -> list[TeamInvitationResponse]:
    stmt = select(TeamInvitation).where(TeamInvitation.team_id == team.id)
    if status_filter:
        stmt = stmt.where(TeamInvitation.status == status_filter)
    rows = db.scalars(stmt.order_by(TeamInvitation.created_at.desc()).limit(100)).all()

    inviter_ids = {r.invited_by_user_id for r in rows}
    inviter_map: dict[uuid.UUID, str] = {}
    if inviter_ids:
        for uid, fname in db.execute(
            select(User.id, User.full_name).where(User.id.in_(inviter_ids))
        ).all():
            inviter_map[uid] = fname

    return [
        TeamInvitationResponse(
            id=row.id,
            team_id=row.team_id,
            team_name=team.name,
            email=row.email,
            role=row.role,
            status=row.status,
            expires_at=row.expires_at,
            resend_count=row.resend_count,
            invited_by_name=inviter_map.get(row.invited_by_user_id, "Workspace Admin"),
            created_at=row.created_at,
            responded_at=row.responded_at,
            invitation_token=None,
            invitation_link_path=None,
            delivery_mode="link_only",
        )
        for row in rows
    ]


def _hydrate_incoming_invitations(
    db: Session, *, user: User
) -> list[IncomingInvitationResponse]:
    normalized_email = user.email.strip().lower()
    now = datetime.now(timezone.utc)
    rows = db.scalars(
        select(TeamInvitation)
        .where(
            TeamInvitation.email == normalized_email,
            TeamInvitation.status == "pending",
            TeamInvitation.expires_at > now,
        )
        .order_by(TeamInvitation.created_at.desc())
    ).all()
    if not rows:
        return []

    team_ids = {r.team_id for r in rows}
    inviter_ids = {r.invited_by_user_id for r in rows}
    team_map = {
        tid: tname
        for tid, tname in db.execute(select(Team.id, Team.name).where(Team.id.in_(team_ids))).all()
    }
    inviter_map = {
        uid: fname
        for uid, fname in db.execute(
            select(User.id, User.full_name).where(User.id.in_(inviter_ids))
        ).all()
    }
    return [
        IncomingInvitationResponse(
            id=row.id,
            team_id=row.team_id,
            team_name=team_map.get(row.team_id, "Workspace"),
            email=row.email,
            role=row.role,
            status=row.status,
            expires_at=row.expires_at,
            invited_by_name=inviter_map.get(row.invited_by_user_id, "Workspace Admin"),
            created_at=row.created_at,
        )
        for row in rows
    ]


def get_team_dashboard(
    db: Session,
    *,
    user: User,
    team_id: uuid.UUID | None = None,
    search: str | None = None,
) -> TeamDashboardResponse:
    team, membership = get_or_bootstrap_membership(db, user=user, team_id=team_id)
    _expire_stale_invitations(db, team_id=team.id)

    all_members = _hydrate_members(db, team_id=team.id, current_user_id=user.id)
    visible_members = (
        _hydrate_members(db, team_id=team.id, current_user_id=user.id, search=search)
        if search and search.strip()
        else all_members
    )
    invitations = _hydrate_invitations(db, team=team)
    incoming = _hydrate_incoming_invitations(db, user=user)

    owner_names = [m.full_name for m in all_members if m.role == "owner"]
    active_members = sum(1 for m in all_members if m.status == "active" and m.is_active_account)
    pending_invitations = sum(1 for inv in invitations if inv.status == "pending")

    user_memberships = db.scalars(
        select(TeamMember)
        .where(TeamMember.user_id == user.id, TeamMember.status == "active")
        .order_by(TeamMember.joined_at.desc())
    ).all()
    tids = {m.team_id for m in user_memberships}
    tnames = {
        tid: tname
        for tid, tname in db.execute(select(Team.id, Team.name).where(Team.id.in_(tids))).all()
    }
    available_teams = [
        TeamSummaryOption(
            id=m.team_id,
            name=tnames.get(m.team_id, "Workspace"),
            role=m.role,
        )
        for m in user_memberships
    ]

    logs = db.scalars(
        select(TeamAuditLog)
        .where(TeamAuditLog.team_id == team.id)
        .order_by(TeamAuditLog.created_at.desc())
        .limit(20)
    ).all()

    return TeamDashboardResponse(
        team=TeamInfoResponse(
            id=team.id,
            name=team.name,
            slug=team.slug,
            created_at=team.created_at,
            updated_at=team.updated_at,
            owner_names=owner_names,
            total_members=len(all_members),
            active_members=active_members,
            pending_invitations=pending_invitations,
            current_user_role=membership.role,
            permissions=permissions_for_role(membership.role),
        ),
        available_teams=available_teams,
        role_matrix=ROLE_MATRIX,
        members=visible_members,
        invitations=invitations,
        incoming_invitations=incoming,
        recent_activity=[TeamAuditLogResponse.model_validate(row) for row in logs],
        email_delivery_configured=False,
    )


def create_invitation(
    db: Session,
    *,
    user: User,
    payload: TeamInvitationCreateRequest,
    team_id: uuid.UUID | None = None,
) -> TeamInvitationResponse:
    team, actor_membership = get_or_bootstrap_membership(db, user=user, team_id=team_id)
    _require_manage_members(actor_membership)
    _expire_stale_invitations(db, team_id=team.id)

    if payload.role == "admin" and actor_membership.role != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Workspace Owners can invite Admins.",
        )

    target_email = str(payload.email).strip().lower()
    if target_email == user.email.strip().lower():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You are already a member of this workspace.",
        )

    existing_user = db.scalar(select(User).where(User.email == target_email))
    if existing_user is not None:
        existing_member = db.scalar(
            select(TeamMember).where(
                TeamMember.team_id == team.id,
                TeamMember.user_id == existing_user.id,
                TeamMember.status == "active",
            )
        )
        if existing_member is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This user is already an active member of the workspace.",
            )

    existing_pending = db.scalar(
        select(TeamInvitation).where(
            TeamInvitation.team_id == team.id,
            TeamInvitation.email == target_email,
            TeamInvitation.status == "pending",
        )
    )
    if existing_pending is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active pending invitation already exists for this email address.",
        )

    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_invitation_token(raw_token)
    expires_at = datetime.now(timezone.utc) + timedelta(days=payload.expires_in_days)

    inv = TeamInvitation(
        team_id=team.id,
        invited_by_user_id=user.id,
        email=target_email,
        role=payload.role,
        token_hash=token_hash,
        status="pending",
        expires_at=expires_at,
    )
    db.add(inv)
    _record_audit(
        db,
        team_id=team.id,
        actor=user,
        action="member_invited",
        detail=f"Created {payload.role} invitation link for {target_email}.",
        target_email=target_email,
        metadata={"role": payload.role, "expires_in_days": payload.expires_in_days},
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active pending invitation already exists for this email address.",
        ) from exc
    db.refresh(inv)

    return TeamInvitationResponse(
        id=inv.id,
        team_id=inv.team_id,
        team_name=team.name,
        email=inv.email,
        role=inv.role,
        status=inv.status,
        expires_at=inv.expires_at,
        resend_count=inv.resend_count,
        invited_by_name=user.full_name,
        created_at=inv.created_at,
        responded_at=inv.responded_at,
        invitation_token=raw_token,
        invitation_link_path=f"/team?invite={raw_token}",
        delivery_mode="link_only",
    )


def resend_invitation(
    db: Session,
    *,
    user: User,
    invitation_id: uuid.UUID,
    team_id: uuid.UUID | None = None,
) -> TeamInvitationResponse:
    team, actor_membership = get_or_bootstrap_membership(db, user=user, team_id=team_id)
    _require_manage_members(actor_membership)
    _expire_stale_invitations(db, team_id=team.id)

    inv = db.scalar(
        select(TeamInvitation)
        .where(TeamInvitation.id == invitation_id, TeamInvitation.team_id == team.id)
        .with_for_update()
    )
    if inv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found in this workspace.",
        )
    if inv.role == "admin" and actor_membership.role != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Workspace Owners can manage Admin invitations.",
        )
    if inv.status not in {"pending", "expired"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot resend an invitation with status '{inv.status}'.",
        )

    if inv.status == "expired":
        duplicate_pending = db.scalar(
            select(TeamInvitation).where(
                TeamInvitation.team_id == team.id,
                TeamInvitation.email == inv.email,
                TeamInvitation.status == "pending",
                TeamInvitation.id != inv.id,
            )
        )
        if duplicate_pending is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Another active invitation already exists for this email.",
            )

    raw_token = secrets.token_urlsafe(32)
    inv.token_hash = _hash_invitation_token(raw_token)
    inv.status = "pending"
    inv.expires_at = datetime.now(timezone.utc) + timedelta(days=7)
    inv.resend_count = (inv.resend_count or 0) + 1

    _record_audit(
        db,
        team_id=team.id,
        actor=user,
        action="invitation_resent",
        detail=f"Generated refreshed invitation link for {inv.email}.",
        target_email=inv.email,
        metadata={"resend_count": inv.resend_count},
    )
    db.commit()
    db.refresh(inv)

    return TeamInvitationResponse(
        id=inv.id,
        team_id=inv.team_id,
        team_name=team.name,
        email=inv.email,
        role=inv.role,
        status=inv.status,
        expires_at=inv.expires_at,
        resend_count=inv.resend_count,
        invited_by_name=user.full_name,
        created_at=inv.created_at,
        responded_at=inv.responded_at,
        invitation_token=raw_token,
        invitation_link_path=f"/team?invite={raw_token}",
        delivery_mode="link_only",
    )


def revoke_invitation(
    db: Session,
    *,
    user: User,
    invitation_id: uuid.UUID,
    team_id: uuid.UUID | None = None,
) -> TeamInvitationResponse:
    team, actor_membership = get_or_bootstrap_membership(db, user=user, team_id=team_id)
    _require_manage_members(actor_membership)
    _expire_stale_invitations(db, team_id=team.id)

    inv = db.scalar(
        select(TeamInvitation)
        .where(TeamInvitation.id == invitation_id, TeamInvitation.team_id == team.id)
        .with_for_update()
    )
    if inv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found in this workspace.",
        )
    if inv.role == "admin" and actor_membership.role != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Workspace Owners can revoke Admin invitations.",
        )
    if inv.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot revoke an invitation in '{inv.status}' state.",
        )

    inv.status = "revoked"
    inv.responded_at = datetime.now(timezone.utc)
    _record_audit(
        db,
        team_id=team.id,
        actor=user,
        action="invitation_revoked",
        detail=f"Revoked pending invitation for {inv.email}.",
        target_email=inv.email,
    )
    db.commit()
    db.refresh(inv)

    inviter = db.get(User, inv.invited_by_user_id)
    return TeamInvitationResponse(
        id=inv.id,
        team_id=inv.team_id,
        team_name=team.name,
        email=inv.email,
        role=inv.role,
        status=inv.status,
        expires_at=inv.expires_at,
        resend_count=inv.resend_count,
        invited_by_name=inviter.full_name if inviter else user.full_name,
        created_at=inv.created_at,
        responded_at=inv.responded_at,
        invitation_token=None,
        invitation_link_path=None,
        delivery_mode="link_only",
    )


def _process_invitation_decision(
    db: Session,
    *,
    user: User,
    inv: TeamInvitation,
    accept: bool,
) -> TeamInvitationResponse:
    now = datetime.now(timezone.utc)
    if user.email.strip().lower() != inv.email.strip().lower():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This invitation was issued to a different email address.",
        )
    if inv.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Invitation is no longer active (status: {inv.status}).",
        )
    if inv.expires_at <= now:
        inv.status = "expired"
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="This invitation link has expired.",
        )

    team = db.get(Team, inv.team_id)
    if team is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Associated workspace no longer exists.",
        )

    if not accept:
        inv.status = "rejected"
        inv.responded_at = now
        _record_audit(
            db,
            team_id=team.id,
            actor=user,
            action="invitation_rejected",
            detail=f"{user.full_name} ({user.email}) declined the workspace invitation.",
            target_email=user.email,
            target_name=user.full_name,
        )
        db.commit()
        db.refresh(inv)
        inviter = db.get(User, inv.invited_by_user_id)
        return TeamInvitationResponse(
            id=inv.id,
            team_id=inv.team_id,
            team_name=team.name,
            email=inv.email,
            role=inv.role,
            status=inv.status,
            expires_at=inv.expires_at,
            resend_count=inv.resend_count,
            invited_by_name=inviter.full_name if inviter else "Workspace Admin",
            created_at=inv.created_at,
            responded_at=inv.responded_at,
        )

    already = db.scalar(
        select(TeamMember).where(
            TeamMember.team_id == team.id,
            TeamMember.user_id == user.id,
            TeamMember.status == "active",
        )
    )
    if already is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You are already an active member of this workspace.",
        )

    # Clean up empty solo auto-bootstrapped workspace if the user never invited anyone else
    prior_memberships = db.scalars(
        select(TeamMember).where(TeamMember.user_id == user.id)
    ).all()
    for pm in prior_memberships:
        if pm.team_id != team.id and _is_empty_solo_bootstrap_team(
            db, team_id=pm.team_id, user_id=user.id
        ):
            solo_team = db.get(Team, pm.team_id)
            if solo_team is not None:
                db.delete(solo_team)

    inv.status = "accepted"
    inv.accepted_by_user_id = user.id
    inv.responded_at = now

    new_member = TeamMember(
        team_id=team.id,
        user_id=user.id,
        role=inv.role,
        status="active",
        invited_by_user_id=inv.invited_by_user_id,
        joined_at=now,
    )
    db.add(new_member)
    _record_audit(
        db,
        team_id=team.id,
        actor=user,
        action="invitation_accepted",
        detail=f"{user.full_name} ({user.email}) joined workspace as {inv.role}.",
        target_email=user.email,
        target_name=user.full_name,
        metadata={"role": inv.role},
    )
    db.commit()
    db.refresh(inv)
    inviter = db.get(User, inv.invited_by_user_id)
    return TeamInvitationResponse(
        id=inv.id,
        team_id=inv.team_id,
        team_name=team.name,
        email=inv.email,
        role=inv.role,
        status=inv.status,
        expires_at=inv.expires_at,
        resend_count=inv.resend_count,
        invited_by_name=inviter.full_name if inviter else "Workspace Admin",
        created_at=inv.created_at,
        responded_at=inv.responded_at,
    )


def accept_or_reject_by_token(
    db: Session,
    *,
    user: User,
    raw_token: str,
    accept: bool,
) -> TeamInvitationResponse:
    token_hash = _hash_invitation_token(raw_token.strip())
    inv = db.scalar(
        select(TeamInvitation)
        .where(TeamInvitation.token_hash == token_hash)
        .with_for_update()
    )
    if inv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation link is invalid.",
        )
    return _process_invitation_decision(db, user=user, inv=inv, accept=accept)


def respond_to_incoming_invitation(
    db: Session,
    *,
    user: User,
    invitation_id: uuid.UUID,
    accept: bool,
) -> TeamInvitationResponse:
    inv = db.scalar(
        select(TeamInvitation)
        .where(TeamInvitation.id == invitation_id)
        .with_for_update()
    )
    if inv is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitation not found.",
        )
    return _process_invitation_decision(db, user=user, inv=inv, accept=accept)


def update_member_role(
    db: Session,
    *,
    user: User,
    member_id: uuid.UUID,
    payload: TeamMemberRoleUpdateRequest,
    team_id: uuid.UUID | None = None,
) -> TeamMemberResponse:
    team, actor_membership = get_or_bootstrap_membership(db, user=user, team_id=team_id)
    _require_manage_members(actor_membership)

    locked_members = db.scalars(
        select(TeamMember)
        .where(TeamMember.team_id == team.id, TeamMember.status == "active")
        .order_by(TeamMember.id)
        .with_for_update()
    ).all()

    target = next((m for m in locked_members if m.id == member_id), None)
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Team member not found in this workspace.",
        )

    new_role: TeamRoleLiteral = payload.role
    if actor_membership.role != "owner":
        if target.role == "owner" or new_role in {"owner", "admin"}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Admins cannot modify Owner roles or assign Admin/Owner roles.",
            )

    if target.role == "owner" and new_role != "owner":
        owner_count = sum(1 for m in locked_members if m.role == "owner")
        if owner_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot demote the final workspace owner.",
            )

    old_role = target.role
    target.role = new_role
    target_user = db.get(User, target.user_id)
    _record_audit(
        db,
        team_id=team.id,
        actor=user,
        action="role_updated",
        detail=(
            f"Changed {target_user.full_name if target_user else 'member'}'s role "
            f"from {old_role} to {new_role}."
        ),
        target_email=target_user.email if target_user else None,
        target_name=target_user.full_name if target_user else None,
        metadata={"old_role": old_role, "new_role": new_role},
    )
    db.commit()
    db.refresh(target)

    inviter = db.get(User, target.invited_by_user_id) if target.invited_by_user_id else None
    assert target_user is not None
    return TeamMemberResponse(
        id=target.id,
        user_id=target.user_id,
        full_name=target_user.full_name,
        email=target_user.email,
        role=target.role,
        status=target.status,
        is_active_account=bool(target_user.is_active),
        joined_at=target.joined_at,
        invited_by_name=inviter.full_name if inviter else None,
        is_current_user=target.user_id == user.id,
    )


def remove_member(
    db: Session,
    *,
    user: User,
    member_id: uuid.UUID,
    team_id: uuid.UUID | None = None,
) -> None:
    team, actor_membership = get_or_bootstrap_membership(db, user=user, team_id=team_id)
    _require_manage_members(actor_membership)

    locked_members = db.scalars(
        select(TeamMember)
        .where(TeamMember.team_id == team.id, TeamMember.status == "active")
        .order_by(TeamMember.id)
        .with_for_update()
    ).all()

    target = next((m for m in locked_members if m.id == member_id), None)
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Team member not found in this workspace.",
        )

    if actor_membership.role != "owner" and target.role in {"owner", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Workspace Owners can remove Owners or Admins.",
        )

    if target.role == "owner":
        owner_count = sum(1 for m in locked_members if m.role == "owner")
        if owner_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot remove the final workspace owner.",
            )

    target_user = db.get(User, target.user_id)
    _record_audit(
        db,
        team_id=team.id,
        actor=user,
        action="member_removed",
        detail=(
            f"Removed {target_user.full_name if target_user else 'member'} "
            f"({target_user.email if target_user else ''}) from workspace."
        ),
        target_email=target_user.email if target_user else None,
        target_name=target_user.full_name if target_user else None,
        metadata={"removed_role": target.role},
    )
    db.delete(target)
    db.commit()


def update_team_settings(
    db: Session,
    *,
    user: User,
    payload: TeamSettingsUpdateRequest,
    team_id: uuid.UUID | None = None,
) -> TeamInfoResponse:
    team, actor_membership = get_or_bootstrap_membership(db, user=user, team_id=team_id)
    if not permissions_for_role(actor_membership.role).manage_team_settings:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Workspace Owners can update workspace settings.",
        )

    old_name = team.name
    team.name = payload.name
    _record_audit(
        db,
        team_id=team.id,
        actor=user,
        action="team_updated",
        detail=f"Renamed workspace from '{old_name}' to '{payload.name}'.",
    )
    db.commit()
    db.refresh(team)

    dash = get_team_dashboard(db, user=user, team_id=team.id)
    return dash.team
