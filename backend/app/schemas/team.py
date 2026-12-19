from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

TeamRoleLiteral = Literal["owner", "admin", "member"]
InviteRoleLiteral = Literal["admin", "member"]
InvitationStatusLiteral = Literal[
    "pending",
    "accepted",
    "revoked",
    "rejected",
    "expired",
]


class TeamPermissionSummary(BaseModel):
    manage_team_settings: bool
    manage_members: bool
    can_invite_admin: bool
    can_assign_owner: bool
    manage_projects: bool
    access_shared_documents: bool
    use_ai_features: bool


class TeamRoleMatrixItem(BaseModel):
    role: TeamRoleLiteral
    label: str
    description: str
    permissions: TeamPermissionSummary


class TeamInfoResponse(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    created_at: datetime
    updated_at: datetime
    owner_names: list[str]
    total_members: int
    active_members: int
    pending_invitations: int
    current_user_role: TeamRoleLiteral | str
    permissions: TeamPermissionSummary


class TeamSummaryOption(BaseModel):
    id: uuid.UUID
    name: str
    role: TeamRoleLiteral | str


class TeamMemberResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    full_name: str
    email: str
    role: TeamRoleLiteral | str
    status: str
    is_active_account: bool
    joined_at: datetime
    invited_by_name: str | None = None
    is_current_user: bool = False


class TeamInvitationCreateRequest(BaseModel):
    email: EmailStr
    role: InviteRoleLiteral = "member"
    expires_in_days: int = Field(default=7, ge=1, le=30)


class TeamInvitationTokenRequest(BaseModel):
    token: str = Field(..., min_length=16, max_length=256)

    @field_validator("token")
    @classmethod
    def clean_token(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Invitation token is required.")
        return cleaned


class TeamInvitationResponse(BaseModel):
    id: uuid.UUID
    team_id: uuid.UUID
    team_name: str
    email: str
    role: TeamRoleLiteral | str
    status: InvitationStatusLiteral | str
    expires_at: datetime
    resend_count: int
    invited_by_name: str
    created_at: datetime
    responded_at: datetime | None = None
    invitation_token: str | None = None
    invitation_link_path: str | None = None
    delivery_mode: Literal["link_only"] = "link_only"


class IncomingInvitationResponse(BaseModel):
    id: uuid.UUID
    team_id: uuid.UUID
    team_name: str
    email: str
    role: TeamRoleLiteral | str
    status: InvitationStatusLiteral | str
    expires_at: datetime
    invited_by_name: str
    created_at: datetime


class TeamInvitationRespondRequest(BaseModel):
    action: Literal["accept", "reject"]


class TeamMemberRoleUpdateRequest(BaseModel):
    role: TeamRoleLiteral


class TeamSettingsUpdateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=150)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Workspace name must be at least 2 characters.")
        return cleaned


class TeamAuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    actor_name: str
    action: str
    target_email: str | None = None
    target_name: str | None = None
    detail: str
    created_at: datetime


class TeamDashboardResponse(BaseModel):
    team: TeamInfoResponse
    available_teams: list[TeamSummaryOption]
    role_matrix: list[TeamRoleMatrixItem]
    members: list[TeamMemberResponse]
    invitations: list[TeamInvitationResponse]
    incoming_invitations: list[IncomingInvitationResponse]
    recent_activity: list[TeamAuditLogResponse]
    email_delivery_configured: bool = False
