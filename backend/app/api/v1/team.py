"""Authenticated Team Management endpoints: membership, invitations, roles & audit logs."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.common import ErrorResponse
from app.schemas.team import (
    TeamDashboardResponse,
    TeamInfoResponse,
    TeamInvitationCreateRequest,
    TeamInvitationRespondRequest,
    TeamInvitationResponse,
    TeamInvitationTokenRequest,
    TeamMemberResponse,
    TeamMemberRoleUpdateRequest,
    TeamSettingsUpdateRequest,
)
from app.services import team_service

router = APIRouter(prefix="/team", tags=["Team"])


@router.get(
    "",
    response_model=TeamDashboardResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Workspace access forbidden"},
    },
    summary="Get workspace overview, members, invitations, role permissions, and recent activity",
)
def get_team_workspace(
    team_id: uuid.UUID | None = Query(default=None),
    search: str | None = Query(default=None, max_length=150),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return team_service.get_team_dashboard(
        db, user=current_user, team_id=team_id, search=search
    )


@router.patch(
    "/settings",
    response_model=TeamInfoResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Only Owners can update workspace settings"},
    },
    summary="Update workspace name and ownership settings",
)
def update_team_settings(
    payload: TeamSettingsUpdateRequest,
    team_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return team_service.update_team_settings(
        db, user=current_user, payload=payload, team_id=team_id
    )


@router.post(
    "/invitations",
    response_model=TeamInvitationResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Insufficient role permissions"},
        409: {"model": ErrorResponse, "description": "Existing member or duplicate pending invitation"},
    },
    summary="Create a single-use hashed invitation link for a workspace member",
)
def invite_member(
    payload: TeamInvitationCreateRequest,
    team_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return team_service.create_invitation(
        db, user=current_user, payload=payload, team_id=team_id
    )


@router.post(
    "/invitations/accept",
    response_model=TeamInvitationResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Invitation belongs to a different email"},
        404: {"model": ErrorResponse, "description": "Invalid invitation token"},
        409: {"model": ErrorResponse, "description": "Invitation already used or user already a member"},
        410: {"model": ErrorResponse, "description": "Invitation expired"},
    },
    summary="Accept a workspace invitation using a single-use token",
)
def accept_invitation_by_token(
    payload: TeamInvitationTokenRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return team_service.accept_or_reject_by_token(
        db, user=current_user, raw_token=payload.token, accept=True
    )


@router.post(
    "/invitations/reject",
    response_model=TeamInvitationResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Invitation belongs to a different email"},
        404: {"model": ErrorResponse, "description": "Invalid invitation token"},
        409: {"model": ErrorResponse, "description": "Invitation already used or revoked"},
        410: {"model": ErrorResponse, "description": "Invitation expired"},
    },
    summary="Reject a workspace invitation using a single-use token",
)
def reject_invitation_by_token(
    payload: TeamInvitationTokenRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return team_service.accept_or_reject_by_token(
        db, user=current_user, raw_token=payload.token, accept=False
    )


@router.post(
    "/invitations/{invitation_id}/respond",
    response_model=TeamInvitationResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Invitation belongs to a different email"},
        404: {"model": ErrorResponse, "description": "Invitation not found"},
        409: {"model": ErrorResponse, "description": "Invitation already used or revoked"},
        410: {"model": ErrorResponse, "description": "Invitation expired"},
    },
    summary="Accept or reject a pending invitation addressed to the authenticated user",
)
def respond_incoming_invitation(
    invitation_id: uuid.UUID,
    payload: TeamInvitationRespondRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return team_service.respond_to_incoming_invitation(
        db,
        user=current_user,
        invitation_id=invitation_id,
        accept=payload.action == "accept",
    )


@router.post(
    "/invitations/{invitation_id}/resend",
    response_model=TeamInvitationResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Insufficient role permissions"},
        404: {"model": ErrorResponse, "description": "Invitation not found"},
        409: {"model": ErrorResponse, "description": "Invitation already accepted or revoked"},
    },
    summary="Rotate token and refresh expiration for a pending or expired invitation",
)
def resend_invitation(
    invitation_id: uuid.UUID,
    team_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return team_service.resend_invitation(
        db, user=current_user, invitation_id=invitation_id, team_id=team_id
    )


@router.post(
    "/invitations/{invitation_id}/revoke",
    response_model=TeamInvitationResponse,
    responses={
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Insufficient role permissions"},
        404: {"model": ErrorResponse, "description": "Invitation not found"},
        409: {"model": ErrorResponse, "description": "Invitation not pending"},
    },
    summary="Revoke a pending workspace invitation",
)
def revoke_invitation(
    invitation_id: uuid.UUID,
    team_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return team_service.revoke_invitation(
        db, user=current_user, invitation_id=invitation_id, team_id=team_id
    )


@router.patch(
    "/members/{member_id}/role",
    response_model=TeamMemberResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Final owner demotion blocked"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Insufficient permissions or escalation blocked"},
        404: {"model": ErrorResponse, "description": "Team member not found"},
    },
    summary="Update a workspace member's role with privilege escalation and final-owner guards",
)
def update_member_role(
    member_id: uuid.UUID,
    payload: TeamMemberRoleUpdateRequest,
    team_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    return team_service.update_member_role(
        db, user=current_user, member_id=member_id, payload=payload, team_id=team_id
    )


@router.delete(
    "/members/{member_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        400: {"model": ErrorResponse, "description": "Final owner removal blocked"},
        401: {"model": ErrorResponse, "description": "Authentication required"},
        403: {"model": ErrorResponse, "description": "Insufficient permissions"},
        404: {"model": ErrorResponse, "description": "Team member not found"},
    },
    summary="Remove a member from the workspace",
)
def remove_member(
    member_id: uuid.UUID,
    team_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    team_service.remove_member(
        db, user=current_user, member_id=member_id, team_id=team_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
