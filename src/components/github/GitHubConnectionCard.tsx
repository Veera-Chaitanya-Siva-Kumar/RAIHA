"use client";

import React, { useMemo, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  ExternalLink,
  GitBranch,
  KeyRound,
  Loader2,
  Plus,
  RefreshCw,
  ShieldCheck,
  Unplug,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";
import type { ApiGitHubConnection } from "@/lib/api/types";
import { formatGitHubPermissions } from "@/lib/github/githubHelpers";

interface GitHubConnectionCardProps {
  connection: ApiGitHubConnection | null;
  isLoading: boolean;
  isStartingOAuth: boolean;
  onConnect: () => void;
  onOpenSelector: () => void;
  onOpenDisconnectModal: () => void;
  onRefreshStatus: () => void;
}

export function GitHubConnectionCard({
  connection,
  isLoading,
  isStartingOAuth,
  onConnect,
  onOpenSelector,
  onOpenDisconnectModal,
  onRefreshStatus,
}: GitHubConnectionCardProps) {
  const [avatarFailed, setAvatarFailed] = useState(false);

  const permissionsList = useMemo(
    () => formatGitHubPermissions(connection?.permissions),
    [connection?.permissions]
  );

  if (isLoading && !connection) {
    return (
      <Card className="p-5">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-3.5">
            <Skeleton className="h-11 w-11 rounded-full" />
            <div className="space-y-2">
              <Skeleton className="h-4 w-44" />
              <Skeleton className="h-3 w-64" />
            </div>
          </div>
          <Skeleton className="h-10 w-36 rounded-[10px]" />
        </div>
      </Card>
    );
  }

  const isConnected = Boolean(connection?.connected);
  const reconnectRequired = Boolean(connection?.reconnect_required);

  const safeAvatarUrl =
    connection?.avatar_url &&
    connection.avatar_url.startsWith("https://") &&
    !avatarFailed
      ? connection.avatar_url
      : null;

  const safeInstallUrl =
    connection?.app_install_url &&
    connection.app_install_url.startsWith("https://github.com/")
      ? connection.app_install_url
      : null;

  return (
    <Card className="p-5">
      <div className="flex flex-col gap-5 lg:flex-row lg:items-center lg:justify-between">
        {/* Identity & Security Status */}
        <div className="flex items-start gap-3.5 min-w-0">
          <div className="flex h-11 w-11 shrink-0 items-center justify-center overflow-hidden rounded-full border border-[var(--border-default)] bg-[var(--bg-surface)] text-[var(--text-primary)]">
            {safeAvatarUrl ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={safeAvatarUrl}
                alt={connection?.github_username || "GitHub user"}
                className="h-full w-full object-cover"
                onError={() => setAvatarFailed(true)}
              />
            ) : (
              <GitBranch className="h-5 w-5 text-[var(--text-body)]" />
            )}
          </div>

          <div className="min-w-0 space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-[15px] font-semibold text-[var(--text-primary)]">
                {isConnected && connection?.github_username
                  ? `@${connection.github_username}`
                  : reconnectRequired
                    ? "GitHub Reconnection Required"
                    : "GitHub App Not Connected"}
              </h2>

              {isConnected ? (
                <span className="inline-flex items-center gap-1 rounded-md border border-[#10B981]/30 bg-[#10B981]/10 px-2 py-0.5 text-[11px] font-medium text-[#10B981]">
                  <CheckCircle2 className="h-3 w-3" />
                  Connected
                </span>
              ) : reconnectRequired ? (
                <span className="inline-flex items-center gap-1 rounded-md border border-[#F59E0B]/30 bg-[#F59E0B]/10 px-2 py-0.5 text-[11px] font-medium text-[#F59E0B]">
                  <AlertCircle className="h-3 w-3" />
                  Reconnect Required
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 rounded-md border border-[var(--border-default)] bg-[var(--bg-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--text-muted)]">
                  Disconnected
                </span>
              )}

              {isConnected && (
                <span className="inline-flex items-center gap-1 rounded-md border border-[var(--border-divider)] bg-[var(--bg-recessed)] px-2 py-0.5 text-[11px] font-medium text-[var(--text-muted)]">
                  <ShieldCheck className="h-3 w-3" />
                  GitHub App
                </span>
              )}
            </div>

            <p className="text-xs leading-relaxed text-[var(--text-muted)]">
              {isConnected
                ? "Authorized via least-privilege GitHub App user authentication. Tokens remain encrypted server-side in RAIHA's AES-256-GCM vault."
                : reconnectRequired
                  ? "Your GitHub authorization expired or was revoked upstream. Reconnect to restore repository discovery."
                  : "Authorize RAIHA's GitHub App with read-only Metadata and Contents permissions to discover and register repositories."}
            </p>

            {/* Permission / Metadata Pills */}
            <div className="flex flex-wrap items-center gap-2 pt-0.5">
              {isConnected && permissionsList.length > 0 ? (
                permissionsList.map((perm) => (
                  <span
                    key={perm}
                    className="inline-flex items-center gap-1 rounded border border-[var(--border-divider)] bg-[var(--bg-recessed)] px-2 py-0.5 text-[11px] text-[var(--text-body)]"
                  >
                    <KeyRound className="h-2.5 w-2.5 text-[var(--text-muted)]" />
                    {perm}
                  </span>
                ))
              ) : (
                <>
                  <span className="inline-flex items-center gap-1 rounded border border-[var(--border-divider)] bg-[var(--bg-recessed)] px-2 py-0.5 text-[11px] text-[var(--text-muted)]">
                    Metadata: Read-only
                  </span>
                  <span className="inline-flex items-center gap-1 rounded border border-[var(--border-divider)] bg-[var(--bg-recessed)] px-2 py-0.5 text-[11px] text-[var(--text-muted)]">
                    Contents: Read-only
                  </span>
                </>
              )}

              {safeInstallUrl && (
                <a
                  href={safeInstallUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 text-[11px] font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] transition-colors"
                >
                  Configure App Installation
                  <ExternalLink className="h-3 w-3" />
                </a>
              )}
            </div>
          </div>
        </div>

        {/* Action Controls */}
        <div className="flex flex-wrap items-center gap-2.5 shrink-0">
          {isConnected ? (
            <>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={onRefreshStatus}
                title="Refresh connection status"
              >
                <RefreshCw className="h-3.5 w-3.5" />
                Refresh
              </Button>
              <Button
                type="button"
                variant="primary"
                size="md"
                onClick={onOpenSelector}
                data-testid="open-repo-selector-btn"
              >
                <Plus className="h-4 w-4" />
                Select Repositories
              </Button>
              <Button
                type="button"
                variant="danger"
                size="md"
                onClick={onOpenDisconnectModal}
                data-testid="open-disconnect-github-btn"
              >
                <Unplug className="h-3.5 w-3.5" />
                Disconnect
              </Button>
            </>
          ) : (
            <Button
              type="button"
              variant="primary"
              size="md"
              onClick={onConnect}
              disabled={isStartingOAuth}
              data-testid="connect-github-btn"
            >
              {isStartingOAuth ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Redirecting to GitHub...
                </>
              ) : (
                <>
                  <GitBranch className="h-4 w-4" />
                  {reconnectRequired ? "Reconnect GitHub" : "Connect GitHub"}
                </>
              )}
            </Button>
          )}
        </div>
      </div>
    </Card>
  );
}
