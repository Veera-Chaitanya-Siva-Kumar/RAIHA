"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertCircle,
  Ban,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  Crown,
  Eye,
  Info,
  Link2,
  Mail,
  RefreshCw,
  Search,
  Settings,
  Shield,
  Trash2,
  UserCheck,
  UserPlus,
  Users,
  X,
} from "lucide-react";
import { CosmicBackdrop } from "@/components/brand/CosmicBackdrop";
import { CosmicPageHero } from "@/components/brand/CosmicPageHero";
import { InviteMemberModal } from "@/components/team/InviteMemberModal";
import { StatusPill, TypeBadge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { CosmicTabs } from "@/components/ui/CosmicTabs";
import { Dropdown, type DropdownOption } from "@/components/ui/Dropdown";
import { EmptyState } from "@/components/ui/EmptyState";
import { Modal } from "@/components/ui/Modal";
import { Skeleton } from "@/components/ui/Skeleton";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
import { ApiError } from "@/lib/api/client";
import {
  acceptTeamInvitationByTokenApi,
  createTeamInvitationApi,
  fetchTeamDashboard,
  rejectTeamInvitationByTokenApi,
  removeTeamMemberApi,
  resendTeamInvitationApi,
  respondIncomingInvitationApi,
  revokeTeamInvitationApi,
  updateTeamMemberRoleApi,
  updateTeamSettingsApi,
} from "@/lib/api/team";
import type {
  ApiTeamDashboard,
  ApiTeamInvitation,
  ApiTeamMember,
  InviteRole,
  TeamRole,
} from "@/lib/api/types";
import { formatRelativeTime } from "@/utils/format";

type TeamTab = "members" | "invitations" | "roles" | "activity";

const ROLE_FILTER_OPTIONS: DropdownOption[] = [
  { label: "All Roles", value: "all" },
  { label: "Owner", value: "owner" },
  { label: "Admin", value: "admin" },
  { label: "Member", value: "member" },
];

function RoleBadge({ role }: { role: string }) {
  const styles: Record<string, string> = {
    owner: "border-amber-500/40 bg-amber-500/10 text-amber-400",
    admin: "border-sky-500/40 bg-sky-500/10 text-sky-400",
    member: "border-[var(--border-default)] bg-[var(--bg-surface)] text-[var(--text-secondary)]",
  };
  const label = role.charAt(0).toUpperCase() + role.slice(1);
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
        styles[role] ?? styles.member
      }`}
    >
      {role === "owner" && <Crown className="h-3 w-3" />}
      {role === "admin" && <Shield className="h-3 w-3" />}
      {label}
    </span>
  );
}

function InvitationStatusBadge({ status }: { status: string }) {
  const toneMap: Record<string, "warning" | "success" | "neutral" | "danger"> = {
    pending: "warning",
    accepted: "success",
    revoked: "neutral",
    rejected: "danger",
    expired: "danger",
  };
  const label = status.charAt(0).toUpperCase() + status.slice(1);
  return (
    <StatusPill
      tone={toneMap[status] ?? "warning"}
      dot
      label={label}
    />
  );
}

export function TeamView() {
  const { isAuthenticated, isInitializing } = useAuth();
  const { addToast } = useApp();

  const [tab, setTab] = useState<TeamTab>("members");
  const [activeTeamId, setActiveTeamId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [dashboard, setDashboard] = useState<ApiTeamDashboard | null>(null);

  // Filters & Modals
  const [searchQuery, setSearchQuery] = useState("");
  const [roleFilter, setRoleFilter] = useState("all");
  const [inviteModalOpen, setInviteModalOpen] = useState(false);
  const [inspectingMember, setInspectingMember] =
    useState<ApiTeamMember | null>(null);
  const [removingMember, setRemovingMember] = useState<ApiTeamMember | null>(
    null
  );

  // Resent invitation banner & token acceptance
  const [resentInvitation, setResentInvitation] =
    useState<ApiTeamInvitation | null>(null);
  const [copiedResent, setCopiedResent] = useState(false);
  const [urlInviteToken, setUrlInviteToken] = useState<string | null>(null);
  const [manualInviteToken, setManualInviteToken] = useState("");
  const [respondingInvite, setRespondingInvite] = useState(false);

  // Team settings edit
  const [workspaceNameInput, setWorkspaceNameInput] = useState("");
  const [savingSettings, setSavingSettings] = useState(false);

  const loadTeamData = useCallback(
    async (teamIdOverride?: string | null, silent = false) => {
      if (!silent) setLoading(true);
      setLoadError(null);
      try {
        const res = await fetchTeamDashboard({
          teamId: teamIdOverride ?? activeTeamId,
        });
        setDashboard(res);
        setWorkspaceNameInput(res.team.name);
        setActiveTeamId(res.team.id);
      } catch (err) {
        setLoadError(
          err instanceof ApiError
            ? err.message
            : "Unable to load Team workspace."
        );
      } finally {
        setLoading(false);
      }
    },
    [activeTeamId]
  );

  useEffect(() => {
    if (isInitializing || !isAuthenticated) return;
    let active = true;
    const params =
      typeof window !== "undefined"
        ? new URLSearchParams(window.location.search)
        : null;
    const inviteParam = params?.get("invite")?.trim() || null;

    fetchTeamDashboard({ teamId: activeTeamId })
      .then((res) => {
        if (!active) return;
        setDashboard(res);
        setWorkspaceNameInput(res.team.name);
        if (!activeTeamId) setActiveTeamId(res.team.id);
        if (inviteParam) setUrlInviteToken(inviteParam);
        setLoadError(null);
      })
      .catch((err) => {
        if (!active) return;
        setLoadError(
          err instanceof ApiError
            ? err.message
            : "Unable to load Team workspace."
        );
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
    };
  }, [isInitializing, isAuthenticated, activeTeamId]);

  const filteredMembers = useMemo(() => {
    const members = dashboard?.members ?? [];
    const q = searchQuery.trim().toLowerCase();
    return members.filter((m) => {
      if (roleFilter !== "all" && m.role !== roleFilter) return false;
      if (q) {
        const hay = `${m.full_name} ${m.email} ${m.role}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [dashboard?.members, searchQuery, roleFilter]);

  const ownerCount = useMemo(
    () => (dashboard?.members ?? []).filter((m) => m.role === "owner").length,
    [dashboard?.members]
  );

  const permissions = dashboard?.team.permissions;

  function clearInviteQueryParam() {
    setUrlInviteToken(null);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      url.searchParams.delete("invite");
      window.history.replaceState({}, "", url.toString());
    }
  }

  async function handleTokenDecision(rawToken: string, accept: boolean) {
    const cleaned = extractTokenFromInput(rawToken);
    if (!cleaned) {
      addToast({ title: "Please enter a valid invitation token or link.", variant: "error" });
      return;
    }
    setRespondingInvite(true);
    try {
      const res = accept
        ? await acceptTeamInvitationByTokenApi(cleaned)
        : await rejectTeamInvitationByTokenApi(cleaned);
      clearInviteQueryParam();
      setManualInviteToken("");
      addToast({
        title: accept
          ? `Joined workspace "${res.team_name}"`
          : `Declined invitation to "${res.team_name}"`,
        variant: accept ? "success" : "default",
      });
      await loadTeamData(accept ? res.team_id : activeTeamId, false);
    } catch (err) {
      addToast({
        title: err instanceof Error ? err.message : "Failed to process invitation.",
        variant: "error",
      });
    } finally {
      setRespondingInvite(false);
    }
  }

  async function handleIncomingResponse(
    invitationId: string,
    action: "accept" | "reject"
  ) {
    setRespondingInvite(true);
    try {
      const res = await respondIncomingInvitationApi(invitationId, action);
      addToast({
        title:
          action === "accept"
            ? `Joined workspace "${res.team_name}"`
            : `Declined invitation to "${res.team_name}"`,
        variant: action === "accept" ? "success" : "default",
      });
      await loadTeamData(action === "accept" ? res.team_id : activeTeamId, false);
    } catch (err) {
      addToast({
        title: err instanceof Error ? err.message : "Failed to respond to invitation.",
        variant: "error",
      });
    } finally {
      setRespondingInvite(false);
    }
  }

  async function handleInviteCreate(payload: {
    email: string;
    role: InviteRole;
    expires_in_days: number;
  }) {
    const created = await createTeamInvitationApi(payload, activeTeamId);
    addToast({
      title: `Created invitation link for ${created.email}`,
      variant: "success",
    });
    await loadTeamData(activeTeamId, true);
    return created;
  }

  async function handleResendInvitation(inv: ApiTeamInvitation) {
    try {
      const updated = await resendTeamInvitationApi(inv.id, activeTeamId);
      setResentInvitation(updated);
      setCopiedResent(false);
      addToast({
        title: `Refreshed invitation link for ${updated.email}`,
        variant: "success",
      });
      await loadTeamData(activeTeamId, true);
    } catch (err) {
      addToast({
        title: err instanceof Error ? err.message : "Failed to resend invitation.",
        variant: "error",
      });
    }
  }

  async function handleRevokeInvitation(inv: ApiTeamInvitation) {
    try {
      await revokeTeamInvitationApi(inv.id, activeTeamId);
      if (resentInvitation?.id === inv.id) setResentInvitation(null);
      addToast({
        title: `Revoked invitation for ${inv.email}`,
        variant: "default",
      });
      await loadTeamData(activeTeamId, true);
    } catch (err) {
      addToast({
        title: err instanceof Error ? err.message : "Failed to revoke invitation.",
        variant: "error",
      });
    }
  }

  async function handleRoleChange(member: ApiTeamMember, newRole: TeamRole) {
    if (member.role === newRole) return;
    try {
      const updated = await updateTeamMemberRoleApi(
        member.id,
        newRole,
        activeTeamId
      );
      addToast({
        title: `Updated ${updated.full_name} to ${updated.role}`,
        variant: "success",
      });
      if (inspectingMember?.id === updated.id) {
        setInspectingMember(updated);
      }
      await loadTeamData(activeTeamId, true);
    } catch (err) {
      addToast({
        title: err instanceof Error ? err.message : "Failed to update role.",
        variant: "error",
      });
    }
  }

  async function handleConfirmRemoveMember() {
    if (!removingMember) return;
    const target = removingMember;
    try {
      await removeTeamMemberApi(target.id, activeTeamId);
      setRemovingMember(null);
      if (inspectingMember?.id === target.id) setInspectingMember(null);
      addToast({
        title: `Removed ${target.full_name} from workspace`,
        variant: "default",
      });
      await loadTeamData(activeTeamId, true);
    } catch (err) {
      addToast({
        title: err instanceof Error ? err.message : "Failed to remove member.",
        variant: "error",
      });
    }
  }

  async function handleSaveSettings(e: React.FormEvent) {
    e.preventDefault();
    const cleaned = workspaceNameInput.trim();
    if (cleaned.length < 2) {
      addToast({
        title: "Workspace name must be at least 2 characters.",
        variant: "error",
      });
      return;
    }
    setSavingSettings(true);
    try {
      const updated = await updateTeamSettingsApi(cleaned, activeTeamId);
      addToast({
        title: `Updated workspace name to "${updated.name}"`,
        variant: "success",
      });
      await loadTeamData(activeTeamId, true);
    } catch (err) {
      addToast({
        title:
          err instanceof Error ? err.message : "Failed to save team settings.",
        variant: "error",
      });
    } finally {
      setSavingSettings(false);
    }
  }

  async function handleCopyResentLink() {
    if (!resentInvitation?.invitation_link_path) return;
    const origin =
      typeof window !== "undefined" ? window.location.origin : "http://localhost:3000";
    try {
      await navigator.clipboard.writeText(
        `${origin}${resentInvitation.invitation_link_path}`
      );
      setCopiedResent(true);
      setTimeout(() => setCopiedResent(false), 2000);
    } catch {
      setCopiedResent(false);
    }
  }

  const teamSwitcherOptions: DropdownOption[] = useMemo(
    () =>
      (dashboard?.available_teams ?? []).map((t) => ({
        label: `${t.name} (${t.role})`,
        value: t.id,
      })),
    [dashboard?.available_teams]
  );

  return (
    <div className="space-y-6">
      {/* Cosmic Planetary Hero */}
      <CosmicPageHero
        title="Team"
        description={
          dashboard
            ? `${dashboard.team.name} — Manage workspace members, single-use link invitations, RBAC permissions, and audit history.`
            : "Manage workspace members, invitations, and role permissions."
        }
        artwork="planetary-horizon"
        eyebrow={
          <>
            <span>Workspace RBAC</span>
            <span>•</span>
            <span>{dashboard?.team.name ?? "Enterprise Team"}</span>
          </>
        }
        actions={
          <>
            {teamSwitcherOptions.length > 1 && activeTeamId && (
              <Dropdown
                size="sm"
                value={activeTeamId}
                onChange={(val) => setActiveTeamId(val)}
                options={teamSwitcherOptions}
              />
            )}
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => void loadTeamData(activeTeamId, false)}
            >
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              Refresh
            </Button>
            {permissions?.manage_members && (
              <Button
                type="button"
                variant="primary"
                size="sm"
                onClick={() => setInviteModalOpen(true)}
              >
                <UserPlus className="h-3.5 w-3.5" />
                Invite Member
              </Button>
            )}
          </>
        }
      />

      {/* URL Token Invitation Prompt */}
      {urlInviteToken && (
        <Card className="border-amber-500/40 bg-amber-500/10 p-4">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-2.5 text-xs">
              <Link2 className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
              <div>
                <p className="font-semibold text-[var(--text-primary)]">
                  Workspace Invitation Link Detected
                </p>
                <p className="mt-0.5 text-[11px] text-[var(--text-secondary)]">
                  Accept this single-use invitation to join the workspace, or decline it.
                </p>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                size="sm"
                variant="secondary"
                disabled={respondingInvite}
                onClick={() => void handleTokenDecision(urlInviteToken, false)}
              >
                Decline
              </Button>
              <Button
                type="button"
                size="sm"
                variant="primary"
                disabled={respondingInvite}
                onClick={() => void handleTokenDecision(urlInviteToken, true)}
              >
                {respondingInvite ? "Processing..." : "Accept Invitation"}
              </Button>
            </div>
          </div>
        </Card>
      )}

      {/* Incoming Pending Invitations for Current User */}
      {dashboard && dashboard.incoming_invitations.length > 0 && (
        <div className="space-y-2">
          {dashboard.incoming_invitations.map((inc) => (
            <Card key={inc.id} className="border-emerald-500/40 bg-emerald-500/10 p-4">
              <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <div className="flex items-start gap-2.5 text-xs">
                  <Mail className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                  <div>
                    <p className="font-semibold text-[var(--text-primary)]">
                      Invitation to join &ldquo;{inc.team_name}&rdquo; as {inc.role}
                    </p>
                    <p className="mt-0.5 text-[11px] text-[var(--text-secondary)]">
                      Invited by {inc.invited_by_name} • Expires{" "}
                      {new Date(inc.expires_at).toLocaleDateString()}
                    </p>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    disabled={respondingInvite}
                    onClick={() => void handleIncomingResponse(inc.id, "reject")}
                  >
                    Reject
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="primary"
                    disabled={respondingInvite}
                    onClick={() => void handleIncomingResponse(inc.id, "accept")}
                  >
                    Accept
                  </Button>
                </div>
              </div>
            </Card>
          ))}
        </div>
      )}

      {/* Load Error */}
      {loadError && (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-xs text-red-400"
        >
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{loadError}</span>
          </div>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            onClick={() => void loadTeamData(activeTeamId, false)}
          >
            Retry
          </Button>
        </div>
      )}

      {/* Dashboard KPIs */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {loading ? (
          Array.from({ length: 4 }).map((_, idx) => (
            <Skeleton key={idx} className="h-24 rounded-xl" />
          ))
        ) : (
          <>
            <Card variant="interactive" className="p-4">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                  Total Members
                </span>
                <Users className="h-4 w-4 text-[var(--text-muted)]" />
              </div>
              <p className="mt-2 text-2xl font-semibold tabular-nums text-[var(--text-strong)]">
                {dashboard?.team.total_members ?? 0}
              </p>
              <p className="mt-1 text-[11px] text-[var(--text-muted)] truncate">
                Workspace: {dashboard?.team.name ?? "—"}
              </p>
            </Card>

            <Card variant="interactive" className="p-4">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                  Active Members
                </span>
                <UserCheck className="h-4 w-4 text-[#10B981]" />
              </div>
              <p className="mt-2 text-2xl font-semibold tabular-nums text-[var(--text-strong)]">
                {dashboard?.team.active_members ?? 0}
              </p>
              <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                Enabled workspace accounts
              </p>
            </Card>

            <Card variant="interactive" className="p-4">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                  Pending Invitations
                </span>
                <Clock className="h-4 w-4 text-[var(--text-muted)]" />
              </div>
              <p className="mt-2 text-2xl font-semibold tabular-nums text-[var(--text-strong)]">
                {dashboard?.team.pending_invitations ?? 0}
              </p>
              <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                Single-use link tokens
              </p>
            </Card>

            <Card variant="interactive" className="p-4">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                  Roles &amp; Ownership
                </span>
                <Crown className="h-4 w-4 text-[var(--text-muted)]" />
              </div>
              <div className="mt-2 flex items-center gap-2">
                <RoleBadge role={dashboard?.team.current_user_role ?? "member"} />
              </div>
              <p className="mt-1.5 text-[11px] text-[var(--text-muted)] truncate">
                Owner: {dashboard?.team.owner_names.join(", ") || "—"}
              </p>
            </Card>
          </>
        )}
      </div>

      {/* Cosmic Navigation Tabs */}
      <CosmicTabs<TeamTab>
        ariaLabel="Team Workspace Sections"
        value={tab}
        onChange={setTab}
        items={[
          {
            id: "members",
            label: "Members",
            icon: <Users className="h-3.5 w-3.5" />,
            badge: dashboard?.team.total_members ?? 0,
          },
          {
            id: "invitations",
            label: "Invitations",
            icon: <Mail className="h-3.5 w-3.5" />,
            badge: dashboard?.invitations.length ?? 0,
          },
          {
            id: "roles",
            label: "Roles & Permissions",
            icon: <Settings className="h-3.5 w-3.5" />,
          },
          {
            id: "activity",
            label: "Activity",
            icon: <Activity className="h-3.5 w-3.5" />,
            badge: dashboard?.recent_activity.length ?? 0,
          },
        ]}
      />

      {/* Tab 1: Members Directory */}
      {tab === "members" && (
        <Card variant="glass" className="p-4 space-y-4">
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <div className="relative flex-1 max-w-md">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search members by name, email, or role..."
                aria-label="Search members"
                className="w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] py-1.5 pl-8 pr-3 text-xs text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
              />
            </div>
            <Dropdown
              size="sm"
              value={roleFilter}
              onChange={setRoleFilter}
              options={ROLE_FILTER_OPTIONS}
            />
          </div>

          {loading ? (
            <div className="space-y-2.5">
              <Skeleton className="h-16 rounded-xl" />
              <Skeleton className="h-16 rounded-xl" />
            </div>
          ) : filteredMembers.length === 0 ? (
            <EmptyState
              icon={<Users className="h-5 w-5" />}
              title="No Matching Members"
              description="Try clearing your search or role filter."
            />
          ) : (
            <>
              <div className="hidden md:block overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-[var(--border-divider)] text-[11px] uppercase tracking-wider text-[var(--text-muted)]">
                      <th className="py-2 pr-3 font-medium">Member</th>
                      <th className="py-2 pr-3 font-medium">Role</th>
                      <th className="py-2 pr-3 font-medium">Status</th>
                      <th className="py-2 pr-3 font-medium">Joined</th>
                      <th className="py-2 text-right font-medium">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border-divider)]">
                    {filteredMembers.map((member) => {
                      const isFinalOwner =
                        member.role === "owner" && ownerCount <= 1;
                      const canModifyTarget =
                        Boolean(permissions?.manage_members) &&
                        (dashboard?.team.current_user_role === "owner" ||
                          member.role === "member");
                      const activeAccount =
                        member.status === "active" && member.is_active_account;

                      return (
                        <tr key={member.id} className="hover:bg-[var(--bg-hover)]/50 transition-colors">
                          <td className="py-3 pr-3">
                            <div className="flex items-center gap-2.5">
                              <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-[var(--cosmic-rim-border)] bg-[var(--bg-surface)] text-[11px] font-semibold text-[var(--text-strong)]">
                                {member.full_name
                                  .split(/\s+/)
                                  .map((p) => p[0])
                                  .join("")
                                  .slice(0, 2)
                                  .toUpperCase()}
                              </div>
                              <div className="min-w-0">
                                <p className="font-medium text-[var(--text-strong)] truncate">
                                  {member.full_name}{" "}
                                  {member.is_current_user && (
                                    <span className="text-[10px] text-[var(--text-muted)]">
                                      (You)
                                    </span>
                                  )}
                                </p>
                                <p className="text-[11px] text-[var(--text-muted)] truncate">
                                  {member.email}
                                </p>
                              </div>
                            </div>
                          </td>
                          <td className="py-3 pr-3">
                            {canModifyTarget && !isFinalOwner ? (
                              <select
                                aria-label={`Role for ${member.full_name}`}
                                value={member.role}
                                onChange={(e) =>
                                  void handleRoleChange(
                                    member,
                                    e.target.value as TeamRole
                                  )
                                }
                                className="rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-2.5 py-1 text-xs text-[var(--text-primary)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
                              >
                                <option value="member">Member</option>
                                {permissions?.can_invite_admin && (
                                  <option value="admin">Admin</option>
                                )}
                                {permissions?.can_assign_owner && (
                                  <option value="owner">Owner</option>
                                )}
                              </select>
                            ) : (
                              <RoleBadge role={member.role} />
                            )}
                          </td>
                          <td className="py-3 pr-3">
                            <StatusPill
                              dot
                              tone={activeAccount ? "success" : "neutral"}
                              label={activeAccount ? "Active" : "Inactive"}
                            />
                          </td>
                          <td className="py-3 pr-3 text-[var(--text-muted)] whitespace-nowrap">
                            {formatRelativeTime(member.joined_at)}
                          </td>
                          <td className="py-3 text-right whitespace-nowrap">
                            <div className="inline-flex items-center gap-1">
                              <Button
                                type="button"
                                size="sm"
                                variant="secondary"
                                onClick={() => setInspectingMember(member)}
                              >
                                <Eye className="h-3 w-3" />
                                Details
                              </Button>
                              {canModifyTarget && !isFinalOwner && (
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="danger"
                                  aria-label={`Remove ${member.full_name}`}
                                  onClick={() => setRemovingMember(member)}
                                >
                                  <Trash2 className="h-3 w-3" />
                                </Button>
                              )}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {/* Mobile Member Cards */}
              <div className="space-y-3 md:hidden">
                {filteredMembers.map((member) => {
                  const isFinalOwner = member.role === "owner" && ownerCount <= 1;
                  const canModifyTarget =
                    Boolean(permissions?.manage_members) &&
                    (dashboard?.team.current_user_role === "owner" ||
                      member.role === "member");
                  const activeAccount =
                    member.status === "active" && member.is_active_account;

                  return (
                    <div
                      key={member.id}
                      className="cosmic-card rounded-xl border p-3.5 space-y-2.5 text-xs"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex items-center gap-2.5 min-w-0">
                          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-[var(--cosmic-rim-border)] bg-[var(--bg-surface)] text-[11px] font-semibold text-[var(--text-strong)]">
                            {member.full_name
                              .split(/\s+/)
                              .map((p) => p[0])
                              .join("")
                              .slice(0, 2)
                              .toUpperCase()}
                          </div>
                          <div className="min-w-0">
                            <p className="font-medium text-[var(--text-strong)] truncate">
                              {member.full_name}{" "}
                              {member.is_current_user && (
                                <span className="text-[10px] text-[var(--text-muted)]">
                                  (You)
                                </span>
                              )}
                            </p>
                            <p className="text-[11px] text-[var(--text-muted)] truncate">
                              {member.email}
                            </p>
                          </div>
                        </div>
                        <StatusPill
                          dot
                          tone={activeAccount ? "success" : "neutral"}
                          label={activeAccount ? "Active" : "Inactive"}
                        />
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-divider)] pt-2">
                        <RoleBadge role={member.role} />
                        <div className="inline-flex items-center gap-1.5">
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            onClick={() => setInspectingMember(member)}
                          >
                            <Eye className="h-3 w-3" />
                            Details
                          </Button>
                          {canModifyTarget && !isFinalOwner && (
                            <Button
                              type="button"
                              size="sm"
                              variant="danger"
                              aria-label={`Remove ${member.full_name}`}
                              onClick={() => setRemovingMember(member)}
                            >
                              <Trash2 className="h-3 w-3" />
                            </Button>
                          )}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </>
          )}
        </Card>
      )}

      {/* Tab 2: Invitations */}
      {tab === "invitations" && (
        <div className="space-y-4">
          <Card variant="glass" className="flex flex-col gap-3 p-4 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-2.5 text-xs">
              <Info className="mt-0.5 h-4 w-4 shrink-0 text-[var(--text-secondary)]" />
              <div>
                <p className="font-semibold text-[var(--text-primary)]">
                  Link-Based Invitation Delivery
                </p>
                <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                  Email delivery is not configured on this server. Invitations issue cryptographically random single-use tokens stored as SHA-256 hashes; share generated links directly with invitees.
                </p>
              </div>
            </div>
            {permissions?.manage_members && (
              <Button
                type="button"
                size="sm"
                variant="primary"
                onClick={() => setInviteModalOpen(true)}
              >
                <UserPlus className="h-3.5 w-3.5" />
                Invite Member
              </Button>
            )}
          </Card>

          {resentInvitation?.invitation_link_path && (
            <Card className="border-emerald-500/40 bg-emerald-500/10 p-4 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-[var(--text-primary)]">
                  Refreshed Single-Use Invitation Link for {resentInvitation.email}
                </span>
                <button
                  type="button"
                  onClick={() => setResentInvitation(null)}
                  className="text-[var(--text-muted)] hover:text-[var(--text-primary)] cursor-pointer"
                  aria-label="Dismiss link banner"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  readOnly
                  value={`${typeof window !== "undefined" ? window.location.origin : ""}${resentInvitation.invitation_link_path}`}
                  className="flex-1 rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-1.5 font-mono text-[11px] text-[var(--text-primary)]"
                />
                <Button
                  type="button"
                  size="sm"
                  variant="primary"
                  onClick={() => void handleCopyResentLink()}
                >
                  {copiedResent ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                  {copiedResent ? "Copied" : "Copy Link"}
                </Button>
              </div>
            </Card>
          )}

          {/* Join / Respond via Token */}
          <Card variant="glass" className="p-4 space-y-2.5">
            <h2 className="text-xs font-semibold text-[var(--text-strong)]">
              Have an Invitation Link or Token?
            </h2>
            <div className="flex flex-col gap-2 sm:flex-row">
              <input
                type="text"
                value={manualInviteToken}
                onChange={(e) => setManualInviteToken(e.target.value)}
                placeholder="Paste invitation URL or token..."
                aria-label="Paste invitation token or URL"
                className="flex-1 rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-1.5 text-xs text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
              />
              <div className="flex items-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  disabled={respondingInvite || !manualInviteToken.trim()}
                  onClick={() => void handleTokenDecision(manualInviteToken, false)}
                >
                  Decline
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="primary"
                  disabled={respondingInvite || !manualInviteToken.trim()}
                  onClick={() => void handleTokenDecision(manualInviteToken, true)}
                >
                  Accept Invite
                </Button>
              </div>
            </div>
          </Card>

          <Card variant="glass" className="p-4">
            {!dashboard || dashboard.invitations.length === 0 ? (
              <EmptyState
                icon={<Mail className="h-5 w-5" />}
                title="No Workspace Invitations Yet"
                description="Create an invitation to generate a single-use onboarding link for a teammate."
              />
            ) : (
              <>
                <div className="hidden md:block overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-[var(--border-divider)] text-[11px] uppercase tracking-wider text-[var(--text-muted)]">
                        <th className="py-2 pr-3 font-medium">Email</th>
                        <th className="py-2 pr-3 font-medium">Role</th>
                        <th className="py-2 pr-3 font-medium">Status</th>
                        <th className="py-2 pr-3 font-medium">Expires</th>
                        <th className="py-2 pr-3 font-medium">Invited By</th>
                        <th className="py-2 text-right font-medium">Actions</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border-divider)]">
                      {dashboard.invitations.map((inv) => {
                        const canManageInv =
                          Boolean(permissions?.manage_members) &&
                          (dashboard.team.current_user_role === "owner" ||
                            inv.role === "member");
                        return (
                          <tr key={inv.id} className="hover:bg-[var(--bg-hover)]/50 transition-colors">
                            <td className="py-2.5 pr-3 font-medium text-[var(--text-strong)]">
                              {inv.email}
                            </td>
                            <td className="py-2.5 pr-3">
                              <RoleBadge role={inv.role} />
                            </td>
                            <td className="py-2.5 pr-3">
                              <InvitationStatusBadge status={inv.status} />
                            </td>
                            <td className="py-2.5 pr-3 text-[var(--text-muted)] whitespace-nowrap">
                              {new Date(inv.expires_at).toLocaleDateString()}
                            </td>
                            <td className="py-2.5 pr-3 text-[var(--text-muted)]">
                              {inv.invited_by_name}
                              {inv.resend_count > 0 && ` (resent ${inv.resend_count}x)`}
                            </td>
                            <td className="py-2.5 text-right whitespace-nowrap">
                              {canManageInv ? (
                                <div className="inline-flex items-center gap-1.5">
                                  {(inv.status === "pending" ||
                                    inv.status === "expired") && (
                                    <Button
                                      type="button"
                                      size="sm"
                                      variant="secondary"
                                      onClick={() => void handleResendInvitation(inv)}
                                    >
                                      <RefreshCw className="h-3 w-3" />
                                      Resend
                                    </Button>
                                  )}
                                  {inv.status === "pending" && (
                                    <Button
                                      type="button"
                                      size="sm"
                                      variant="danger"
                                      onClick={() => void handleRevokeInvitation(inv)}
                                    >
                                      <Ban className="h-3 w-3" />
                                      Revoke
                                    </Button>
                                  )}
                                </div>
                              ) : (
                                <span className="text-[11px] text-[var(--text-muted)]">
                                  —
                                </span>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>

                {/* Mobile Invitation Cards */}
                <div className="space-y-2.5 md:hidden">
                  {dashboard.invitations.map((inv) => {
                    const canManageInv =
                      Boolean(permissions?.manage_members) &&
                      (dashboard.team.current_user_role === "owner" ||
                        inv.role === "member");
                    return (
                      <div key={inv.id} className="cosmic-card rounded-xl border p-3.5 space-y-2 text-xs">
                        <div className="flex items-start justify-between gap-2">
                          <span className="font-medium text-[var(--text-strong)] truncate">{inv.email}</span>
                          <InvitationStatusBadge status={inv.status} />
                        </div>
                        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--text-muted)]">
                          <RoleBadge role={inv.role} />
                          <span>Expires {new Date(inv.expires_at).toLocaleDateString()}</span>
                        </div>
                        {canManageInv && (
                          <div className="flex items-center justify-end gap-1.5 border-t border-[var(--border-divider)] pt-2">
                            {(inv.status === "pending" || inv.status === "expired") && (
                              <Button
                                type="button"
                                size="sm"
                                variant="secondary"
                                onClick={() => void handleResendInvitation(inv)}
                              >
                                <RefreshCw className="h-3 w-3" />
                                Resend
                              </Button>
                            )}
                            {inv.status === "pending" && (
                              <Button
                                type="button"
                                size="sm"
                                variant="danger"
                                onClick={() => void handleRevokeInvitation(inv)}
                              >
                                <Ban className="h-3 w-3" />
                                Revoke
                              </Button>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </>
            )}
          </Card>
        </div>
      )}

      {/* Tab 3: Roles & Ownership Settings */}
      {tab === "roles" && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
          {/* Role Permissions Matrix */}
          <Card variant="glass" className="p-5 space-y-3 lg:col-span-7">
            <h2 className="text-sm font-semibold text-[var(--text-strong)]">
              Workspace Role Permissions
            </h2>
            <div className="space-y-3">
              {(dashboard?.role_matrix ?? []).map((item) => (
                <div
                  key={item.role}
                  className="cosmic-card relative overflow-hidden rounded-xl border p-3.5 space-y-2"
                >
                  <div className="flex items-center justify-between gap-2">
                    <RoleBadge role={item.role} />
                    <span className="text-[11px] text-[var(--text-muted)]">
                      {item.role === dashboard?.team.current_user_role
                        ? "Your current role"
                        : ""}
                    </span>
                  </div>
                  <p className="text-xs text-[var(--text-secondary)]">
                    {item.description}
                  </p>
                  <div className="flex flex-wrap gap-1.5 pt-1">
                    {item.permissions.manage_team_settings && (
                      <TypeBadge label="Team Settings" />
                    )}
                    {item.permissions.manage_members && (
                      <TypeBadge label="Manage Members" />
                    )}
                    {item.permissions.can_invite_admin && (
                      <TypeBadge label="Invite Admins" />
                    )}
                    {item.permissions.manage_projects && (
                      <TypeBadge label="Manage Projects" />
                    )}
                    {item.permissions.access_shared_documents && (
                      <TypeBadge label="Shared Documents" />
                    )}
                    {item.permissions.use_ai_features && (
                      <TypeBadge label="AI & RAG" />
                    )}
                  </div>
                </div>
              ))}
            </div>
          </Card>

          {/* Workspace Ownership & Settings */}
          <Card variant="glass" className="relative overflow-hidden p-5 space-y-3 lg:col-span-5">
            <CosmicBackdrop variant="planetary-horizon" placement="corner" withFlares={false} />
            <div className="relative z-10 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[var(--text-strong)]">
                Team Ownership &amp; Settings
              </h2>
              <TypeBadge label="Final Owner Protected" />
            </div>
            <p className="relative z-10 text-xs text-[var(--text-muted)]">
              Current Workspace Owners:{" "}
              <span className="font-medium text-[var(--text-primary)]">
                {dashboard?.team.owner_names.join(", ") || "—"}
              </span>
              . The final Owner cannot be demoted or removed until another Owner is assigned.
            </p>

            <form onSubmit={handleSaveSettings} className="relative z-10 space-y-3 pt-1">
              <div>
                <label
                  htmlFor="team-settings-name"
                  className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
                >
                  Workspace Name
                </label>
                <input
                  id="team-settings-name"
                  type="text"
                  value={workspaceNameInput}
                  onChange={(e) => setWorkspaceNameInput(e.target.value)}
                  disabled={!permissions?.manage_team_settings || savingSettings}
                  maxLength={150}
                  className="w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-2 text-xs text-[var(--text-primary)] disabled:opacity-60 focus:border-[var(--cosmic-rim-active)] focus:outline-none"
                />
              </div>
              {permissions?.manage_team_settings ? (
                <div className="flex justify-end">
                  <Button
                    type="submit"
                    size="sm"
                    variant="primary"
                    disabled={savingSettings}
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    {savingSettings ? "Saving..." : "Save Workspace Name"}
                  </Button>
                </div>
              ) : (
                <p className="text-[11px] text-[var(--text-muted)]">
                  Only Workspace Owners can rename the workspace.
                </p>
              )}
            </form>
          </Card>
        </div>
      )}

      {/* Tab 4: Membership & RBAC Activity Audit Log */}
      {tab === "activity" && (
        <Card variant="glass" className="p-5 space-y-4">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Activity className="h-4 w-4 text-[var(--text-secondary)]" />
              <div>
                <h2 className="text-sm font-semibold text-[var(--text-strong)]">
                  Membership &amp; Audit Activity Log
                </h2>
                <p className="text-[11px] text-[var(--text-muted)]">
                  Chronological workspace invitations, role changes, and ownership events.
                </p>
              </div>
            </div>
            <TypeBadge label={`${dashboard?.recent_activity.length ?? 0} Events`} />
          </div>

          {!dashboard || dashboard.recent_activity.length === 0 ? (
            <EmptyState
              icon={<Activity className="h-5 w-5" />}
              title="No Recorded Activity"
              description="Membership changes, invitations, and role updates appear here."
            />
          ) : (
            <div className="space-y-2.5 max-h-[560px] overflow-y-auto pr-1">
              {dashboard.recent_activity.map((log) => (
                <div
                  key={log.id}
                  className="cosmic-card rounded-xl border p-3.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <TypeBadge label={log.action.replace(/_/g, " ")} />
                    <span className="text-[11px] text-[var(--text-muted)]">
                      {formatRelativeTime(log.created_at)}
                    </span>
                  </div>
                  <p className="mt-1.5 text-xs text-[var(--text-primary)]">
                    {log.detail}
                  </p>
                  <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                    Actor: <span className="text-[var(--text-secondary)]">{log.actor_name}</span>
                  </p>
                </div>
              ))}
            </div>
          )}
        </Card>
      )}

      {/* Invite Modal */}
      <InviteMemberModal
        open={inviteModalOpen}
        onClose={() => setInviteModalOpen(false)}
        canInviteAdmin={Boolean(permissions?.can_invite_admin)}
        emailDeliveryConfigured={Boolean(dashboard?.email_delivery_configured)}
        onInvite={handleInviteCreate}
      />

      {/* Member Detail Modal */}
      <Modal
        open={Boolean(inspectingMember)}
        onClose={() => setInspectingMember(null)}
        title={inspectingMember ? inspectingMember.full_name : "Member Details"}
        subtitle={inspectingMember?.email}
        maxWidthClass="max-w-md"
      >
        {inspectingMember && (
          <div className="space-y-3 text-xs">
            <div className="flex items-center justify-between rounded-lg border border-[var(--border-default)] bg-[var(--bg-recessed)] p-3">
              <span className="text-[var(--text-muted)]">Workspace Role</span>
              <RoleBadge role={inspectingMember.role} />
            </div>
            <div className="flex items-center justify-between rounded-lg border border-[var(--border-default)] bg-[var(--bg-recessed)] p-3">
              <span className="text-[var(--text-muted)]">Status</span>
              <span className="font-medium text-[var(--text-primary)]">
                {inspectingMember.status === "active" &&
                inspectingMember.is_active_account
                  ? "Active"
                  : "Inactive"}
              </span>
            </div>
            <div className="flex items-center justify-between rounded-lg border border-[var(--border-default)] bg-[var(--bg-recessed)] p-3">
              <span className="text-[var(--text-muted)]">Joined</span>
              <span className="text-[var(--text-primary)]">
                {new Date(inspectingMember.joined_at).toLocaleString()}
              </span>
            </div>
            {inspectingMember.invited_by_name && (
              <div className="flex items-center justify-between rounded-lg border border-[var(--border-default)] bg-[var(--bg-recessed)] p-3">
                <span className="text-[var(--text-muted)]">Invited By</span>
                <span className="text-[var(--text-primary)]">
                  {inspectingMember.invited_by_name}
                </span>
              </div>
            )}
            <div className="flex justify-end pt-2">
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={() => setInspectingMember(null)}
              >
                Close
              </Button>
            </div>
          </div>
        )}
      </Modal>

      {/* Remove Member Confirmation Modal */}
      <Modal
        open={Boolean(removingMember)}
        onClose={() => setRemovingMember(null)}
        title="Remove Team Member"
        subtitle="Revoke workspace access for this member."
        maxWidthClass="max-w-md"
      >
        {removingMember && (
          <div className="space-y-4">
            <p className="text-xs text-[var(--text-secondary)]">
              Are you sure you want to remove{" "}
              <span className="font-semibold text-[var(--text-primary)]">
                {removingMember.full_name} ({removingMember.email})
              </span>{" "}
              from this workspace? They will require a new invitation to rejoin.
            </p>
            <div className="flex items-center justify-end gap-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => setRemovingMember(null)}
              >
                Cancel
              </Button>
              <Button
                type="button"
                variant="danger"
                size="sm"
                onClick={() => void handleConfirmRemoveMember()}
              >
                Confirm Remove
              </Button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}

function extractTokenFromInput(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return "";
  try {
    if (trimmed.includes("://") || trimmed.includes("invite=")) {
      const url = new URL(
        trimmed.startsWith("http") ? trimmed : `http://localhost${trimmed.startsWith("/") ? "" : "/"}${trimmed}`
      );
      const token = url.searchParams.get("invite");
      if (token) return token.trim();
    }
  } catch {
    // Fallback to raw token string
  }
  return trimmed;
}
