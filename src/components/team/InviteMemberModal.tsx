"use client";

import React, { useState } from "react";
import { AlertCircle, Check, Copy, Info, Link2, UserPlus } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import type { ApiTeamInvitation, InviteRole } from "@/lib/api/types";

interface InviteMemberModalProps {
  open: boolean;
  onClose: () => void;
  canInviteAdmin: boolean;
  emailDeliveryConfigured: boolean;
  onInvite: (payload: {
    email: string;
    role: InviteRole;
    expires_in_days: number;
  }) => Promise<ApiTeamInvitation>;
}

function InviteFormBody({
  onClose,
  canInviteAdmin,
  emailDeliveryConfigured,
  onInvite,
}: Omit<InviteMemberModalProps, "open">) {
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<InviteRole>("member");
  const [expiresInDays, setExpiresInDays] = useState("7");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [createdInvitation, setCreatedInvitation] =
    useState<ApiTeamInvitation | null>(null);
  const [copied, setCopied] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const trimmedEmail = email.trim();
    if (!trimmedEmail || !trimmedEmail.includes("@")) {
      setError("Please enter a valid email address.");
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      const created = await onInvite({
        email: trimmedEmail,
        role,
        expires_in_days: Number.parseInt(expiresInDays, 10) || 7,
      });
      setCreatedInvitation(created);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to create invitation."
      );
    } finally {
      setSubmitting(false);
    }
  }

  async function handleCopyLink() {
    if (!createdInvitation?.invitation_link_path) return;
    const origin =
      typeof window !== "undefined" ? window.location.origin : "http://localhost:3000";
    const fullUrl = `${origin}${createdInvitation.invitation_link_path}`;
    try {
      await navigator.clipboard.writeText(fullUrl);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  }

  if (createdInvitation) {
    const origin =
      typeof window !== "undefined" ? window.location.origin : "http://localhost:3000";
    const fullUrl = createdInvitation.invitation_link_path
      ? `${origin}${createdInvitation.invitation_link_path}`
      : "";

    return (
      <div className="space-y-4">
        <div className="flex items-start gap-2.5 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-300">
          <Info className="mt-0.5 h-4 w-4 shrink-0" />
          <div>
            <p className="font-semibold">
              {emailDeliveryConfigured
                ? "Invitation Created"
                : "Manual Invitation Link Workflow (Email Not Configured)"}
            </p>
            <p className="mt-1 text-[11px] opacity-90">
              No outbound email was sent. Copy and share this single-use invitation link with{" "}
              <span className="font-semibold">{createdInvitation.email}</span>. It expires on{" "}
              {new Date(createdInvitation.expires_at).toLocaleDateString()}.
            </p>
          </div>
        </div>

        {fullUrl && (
          <div>
            <label
              htmlFor="generated-invite-link"
              className="mb-1 flex items-center gap-1.5 text-xs font-medium text-[var(--text-secondary)]"
            >
              <Link2 className="h-3.5 w-3.5" />
              Single-Use Invitation Link
            </label>
            <div className="flex items-center gap-2">
              <input
                id="generated-invite-link"
                type="text"
                readOnly
                value={fullUrl}
                className="flex-1 rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-2 font-mono text-[11px] text-[var(--text-primary)] focus:outline-none"
              />
              <Button
                type="button"
                size="sm"
                variant="primary"
                onClick={() => void handleCopyLink()}
              >
                {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                {copied ? "Copied" : "Copy Link"}
              </Button>
            </div>
          </div>
        )}

        <div className="flex items-center justify-end border-t border-[var(--border-divider)] pt-3">
          <Button type="button" size="sm" variant="secondary" onClick={onClose}>
            Done
          </Button>
        </div>
      </div>
    );
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      {!emailDeliveryConfigured && (
        <div className="flex items-start gap-2 rounded-lg border border-[var(--border-default)] bg-[var(--bg-recessed)] p-3 text-[11px] text-[var(--text-muted)]">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--text-secondary)]" />
          <span>
            Outbound SMTP/email delivery is not configured. Creating an invitation generates a secure single-use invitation link for you to share directly.
          </span>
        </div>
      )}

      {error && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-400"
        >
          <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      <div>
        <label
          htmlFor="invite-email-input"
          className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
        >
          Email Address *
        </label>
        <input
          id="invite-email-input"
          type="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          placeholder="colleague@company.com"
          className="w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-2 text-xs text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
        />
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="invite-role-select"
            className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
          >
            Assigned Role
          </label>
          <select
            id="invite-role-select"
            value={role}
            onChange={(e) => setRole(e.target.value as InviteRole)}
            className="w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
          >
            <option value="member">Member</option>
            {canInviteAdmin && <option value="admin">Admin</option>}
          </select>
        </div>

        <div>
          <label
            htmlFor="invite-expiry-select"
            className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
          >
            Expires After
          </label>
          <select
            id="invite-expiry-select"
            value={expiresInDays}
            onChange={(e) => setExpiresInDays(e.target.value)}
            className="w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
          >
            <option value="1">1 Day</option>
            <option value="3">3 Days</option>
            <option value="7">7 Days (Default)</option>
            <option value="14">14 Days</option>
            <option value="30">30 Days</option>
          </select>
        </div>
      </div>

      <div className="flex items-center justify-end gap-2 border-t border-[var(--border-divider)] pt-3">
        <Button type="button" variant="ghost" size="sm" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" size="sm" disabled={submitting}>
          <UserPlus className="h-3.5 w-3.5" />
          {submitting ? "Generating Link..." : "Generate Invitation Link"}
        </Button>
      </div>
    </form>
  );
}

export function InviteMemberModal({
  open,
  onClose,
  ...rest
}: InviteMemberModalProps) {
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Invite Team Member"
      subtitle="Generate a single-use, time-limited workspace invitation link."
      maxWidthClass="max-w-lg"
    >
      <InviteFormBody
        key={open ? "invite-open" : "invite-closed"}
        onClose={onClose}
        {...rest}
      />
    </Modal>
  );
}
