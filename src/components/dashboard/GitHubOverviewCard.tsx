"use client";

import React from "react";
import Link from "next/link";
import {
  AlertCircle,
  ArrowRight,
  GitBranch,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { CosmicBackdrop } from "@/components/brand/CosmicBackdrop";
import { StatusPill, TypeBadge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { GitHubMarkIcon } from "@/components/ui/GitHubMarkIcon";
import { Skeleton } from "@/components/ui/Skeleton";
import type { DashboardGitHubSummary } from "@/lib/dashboard/dashboardMetrics";
import { formatRelativeTime } from "@/utils/format";

interface GitHubOverviewCardProps {
  summary: DashboardGitHubSummary;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
}

export function GitHubOverviewCard({
  summary,
  loading,
  error,
  onRetry,
}: GitHubOverviewCardProps) {
  const conn = summary.connection;

  return (
    <Card variant="glass" className="relative flex h-full flex-col overflow-hidden p-5">
      <CosmicBackdrop variant="planetary-horizon" placement="corner" withFlares={false} />

      <div className="relative z-10 mb-3.5 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--bg-surface)]">
            <GitHubMarkIcon className="h-4 w-4 text-[var(--text-strong)]" />
          </div>
          <div>
            <h2 className="text-[15px] font-semibold text-[var(--text-strong)]">
              GitHub Intelligence
            </h2>
            <p className="text-[11px] text-[var(--text-muted)]">
              {conn?.connected
                ? `Connected${conn.github_username ? ` as @${conn.github_username}` : ""}`
                : "Repository sync & security telemetry"}
            </p>
          </div>
        </div>

        <Link
          href="/github-analysis"
          className="text-xs font-medium text-[var(--text-muted)] transition-colors hover:text-[var(--text-primary)]"
        >
          Open
        </Link>
      </div>

      <div className="relative z-10 flex-1 flex flex-col justify-between space-y-3">
        {loading && !conn ? (
          <div className="space-y-3">
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-9 w-full" />
          </div>
        ) : error && !conn ? (
          <div className="flex flex-1 flex-col items-center justify-center rounded-xl border border-[#EF4444]/35 bg-[#EF4444]/8 p-5 text-center">
            <AlertCircle className="h-5 w-5 text-[#EF4444]" />
            <p className="mt-2 text-xs font-medium text-[var(--text-primary)]">
              GitHub telemetry unavailable
            </p>
            <p className="mt-1 text-[11px] text-[var(--text-muted)]">{error}</p>
            <Button variant="secondary" size="sm" className="mt-3" onClick={onRetry}>
              <RefreshCw className="h-3.5 w-3.5" />
              Retry
            </Button>
          </div>
        ) : !conn?.connected && summary.repositories.length === 0 ? (
          <EmptyState
            title="GitHub not connected"
            description="Connect your GitHub App account to index source code, dependencies, and OSV security findings."
            icon={<GitHubMarkIcon className="h-5 w-5" />}
            action={
              <Link href="/github-analysis">
                <Button variant="primary" size="sm">
                  Connect GitHub
                </Button>
              </Link>
            }
          />
        ) : (
          <>
            {error && (
              <div
                role="alert"
                className="flex items-center justify-between gap-2 rounded-lg border border-[#EF4444]/35 bg-[#EF4444]/10 px-3 py-2 text-[11px] text-[#EF4444]"
              >
                <span className="truncate">{error}</span>
                <button
                  type="button"
                  onClick={onRetry}
                  className="shrink-0 font-medium underline hover:no-underline cursor-pointer"
                >
                  Retry
                </button>
              </div>
            )}

            {/* Status Strip */}
            <div className="flex flex-wrap items-center gap-2">
              <StatusPill
                dot
                tone={
                  conn?.reconnect_required
                    ? "warning"
                    : conn?.connected
                      ? "success"
                      : "neutral"
                }
                label={
                  conn?.reconnect_required
                    ? "Reconnect Required"
                    : conn?.connected
                      ? "Connected"
                      : "Disconnected"
                }
              />
              <TypeBadge
                label={`${summary.repositories.length} Repositor${
                  summary.repositories.length === 1 ? "y" : "ies"
                }`}
              />
              {summary.lastSyncedAt ? (
                <span className="text-[11px] text-[var(--text-muted)]">
                  Synced {formatRelativeTime(summary.lastSyncedAt)}
                </span>
              ) : null}
            </div>

            {/* Registered Repositories Snapshot */}
            {summary.repositories.length === 0 ? (
              <div className="rounded-xl border border-dashed border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] p-4 text-center">
                <p className="text-xs font-medium text-[var(--text-primary)]">
                  No repositories registered
                </p>
                <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                  Select a repository in GitHub Intelligence to synchronize source files.
                </p>
              </div>
            ) : (
              <div className="space-y-2">
                {summary.repositories.slice(0, 3).map((repo) => (
                  <div
                    key={repo.id}
                    className="flex items-center justify-between gap-2.5 rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-2"
                  >
                    <div className="min-w-0">
                      <p className="truncate text-xs font-medium text-[var(--text-strong)]">
                        {repo.full_name}
                      </p>
                      <p className="mt-0.5 flex items-center gap-1.5 text-[10.5px] text-[var(--text-muted)]">
                        <GitBranch className="h-3 w-3 shrink-0" />
                        <span>{repo.default_branch}</span>
                        <span>•</span>
                        <span>
                          {repo.last_synced_at
                            ? `Synced ${formatRelativeTime(repo.last_synced_at)}`
                            : "Not synced yet"}
                        </span>
                      </p>
                    </div>
                    <StatusPill
                      tone={
                        repo.sync_status === "completed" || repo.sync_status === "indexed"
                          ? "success"
                          : repo.sync_status === "failed"
                            ? "danger"
                            : "neutral"
                      }
                      label={repo.sync_status ?? "registered"}
                    />
                  </div>
                ))}
              </div>
            )}

            {/* Security Summary & CTA */}
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-divider)] pt-3">
              <div className="flex items-center gap-2 text-[11px]">
                {summary.totalVulnerabilityFindings !== null ? (
                  <StatusPill
                    icon={
                      summary.totalVulnerabilityFindings > 0 ? (
                        <ShieldAlert className="h-3 w-3" />
                      ) : (
                        <ShieldCheck className="h-3 w-3" />
                      )
                    }
                    tone={
                      (summary.criticalHighFindings ?? 0) > 0
                        ? "danger"
                        : summary.totalVulnerabilityFindings > 0
                          ? "warning"
                          : "success"
                    }
                    label={`${summary.totalVulnerabilityFindings} finding${
                      summary.totalVulnerabilityFindings === 1 ? "" : "s"
                    } across ${summary.scannedReposCount} repo${
                      summary.scannedReposCount === 1 ? "" : "s"
                    }`}
                  />
                ) : (
                  <span className="text-[var(--text-muted)]">
                    Security findings unavailable until scanned
                  </span>
                )}
              </div>

              <Link href="/github-analysis">
                <Button variant="secondary" size="sm">
                  <span>GitHub Intelligence</span>
                  <ArrowRight className="h-3.5 w-3.5" />
                </Button>
              </Link>
            </div>
          </>
        )}
      </div>
    </Card>
  );
}
