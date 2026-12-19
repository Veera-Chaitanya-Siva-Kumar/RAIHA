import { apiFetch } from "@/lib/api/client";
import type {
  ApiTeamDashboard,
  ApiTeamInfo,
  ApiTeamInvitation,
  ApiTeamMember,
  InviteRole,
  TeamRole,
} from "@/lib/api/types";

function teamQuerySuffix(params: { teamId?: string | null; search?: string }): string {
  const qs = new URLSearchParams();
  if (params.teamId) qs.set("team_id", params.teamId);
  if (params.search && params.search.trim()) qs.set("search", params.search.trim());
  const str = qs.toString();
  return str ? `?${str}` : "";
}

export async function fetchTeamDashboard(
  params: { teamId?: string | null; search?: string } = {}
): Promise<ApiTeamDashboard> {
  return apiFetch<ApiTeamDashboard>(`/team${teamQuerySuffix(params)}`, {
    method: "GET",
  });
}

export async function updateTeamSettingsApi(
  name: string,
  teamId?: string | null
): Promise<ApiTeamInfo> {
  const qs = teamQuerySuffix({ teamId });
  return apiFetch<ApiTeamInfo>(`/team/settings${qs}`, {
    method: "PATCH",
    body: JSON.stringify({ name }),
  });
}

export async function createTeamInvitationApi(
  payload: { email: string; role: InviteRole; expires_in_days?: number },
  teamId?: string | null
): Promise<ApiTeamInvitation> {
  const qs = teamQuerySuffix({ teamId });
  return apiFetch<ApiTeamInvitation>(`/team/invitations${qs}`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function resendTeamInvitationApi(
  invitationId: string,
  teamId?: string | null
): Promise<ApiTeamInvitation> {
  const qs = teamQuerySuffix({ teamId });
  return apiFetch<ApiTeamInvitation>(
    `/team/invitations/${encodeURIComponent(invitationId)}/resend${qs}`,
    { method: "POST" }
  );
}

export async function revokeTeamInvitationApi(
  invitationId: string,
  teamId?: string | null
): Promise<ApiTeamInvitation> {
  const qs = teamQuerySuffix({ teamId });
  return apiFetch<ApiTeamInvitation>(
    `/team/invitations/${encodeURIComponent(invitationId)}/revoke${qs}`,
    { method: "POST" }
  );
}

export async function acceptTeamInvitationByTokenApi(
  token: string
): Promise<ApiTeamInvitation> {
  return apiFetch<ApiTeamInvitation>("/team/invitations/accept", {
    method: "POST",
    body: JSON.stringify({ token }),
  });
}

export async function rejectTeamInvitationByTokenApi(
  token: string
): Promise<ApiTeamInvitation> {
  return apiFetch<ApiTeamInvitation>("/team/invitations/reject", {
    method: "POST",
    body: JSON.stringify({ token }),
  });
}

export async function respondIncomingInvitationApi(
  invitationId: string,
  action: "accept" | "reject"
): Promise<ApiTeamInvitation> {
  return apiFetch<ApiTeamInvitation>(
    `/team/invitations/${encodeURIComponent(invitationId)}/respond`,
    {
      method: "POST",
      body: JSON.stringify({ action }),
    }
  );
}

export async function updateTeamMemberRoleApi(
  memberId: string,
  role: TeamRole,
  teamId?: string | null
): Promise<ApiTeamMember> {
  const qs = teamQuerySuffix({ teamId });
  return apiFetch<ApiTeamMember>(
    `/team/members/${encodeURIComponent(memberId)}/role${qs}`,
    {
      method: "PATCH",
      body: JSON.stringify({ role }),
    }
  );
}

export async function removeTeamMemberApi(
  memberId: string,
  teamId?: string | null
): Promise<void> {
  const qs = teamQuerySuffix({ teamId });
  await apiFetch<void>(`/team/members/${encodeURIComponent(memberId)}${qs}`, {
    method: "DELETE",
  });
}
