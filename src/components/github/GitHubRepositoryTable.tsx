"use client";

import React from "react";
import {
  ExternalLink,
  FolderGit2,
  GitBranch,
  Loader2,
  Lock,
  Plus,
  Search,
  Trash2,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import type { ApiGitHubRepository } from "@/lib/api/types";
import { isSafeGitHubHtmlUrl } from "@/lib/github/githubHelpers";
import { formatRelativeTime } from "@/utils/format";

interface GitHubRepositoryTableProps {
  repositories: ApiGitHubRepository[];
  totalCount: number;
  isLoading: boolean;
  isConnected: boolean;
  searchQuery: string;
  visibilityFilter: "all" | "private" | "public";
  removingRepoId: string | null;
  onSearchChange: (value: string) => void;
  onVisibilityFilterChange: (value: "all" | "private" | "public") => void;
  onOpenSelector: () => void;
  onConnect: () => void;
  onRemoveRepository: (repo: ApiGitHubRepository) => void;
}

export function GitHubRepositoryTable({
  repositories,
  totalCount,
  isLoading,
  isConnected,
  searchQuery,
  visibilityFilter,
  removingRepoId,
  onSearchChange,
  onVisibilityFilterChange,
  onOpenSelector,
  onConnect,
  onRemoveRepository,
}: GitHubRepositoryTableProps) {
  return (
    <Card className="overflow-hidden">
      {/* Toolbar */}
      <div className="flex flex-col gap-3 border-b border-[var(--border-divider)] px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="text-sm font-semibold text-[var(--text-primary)]">
            Selected Repositories
          </h2>
          <p className="mt-0.5 text-xs text-[var(--text-muted)]">
            {totalCount} {totalCount === 1 ? "repository" : "repositories"} registered for
            your RAIHA account
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <div className="relative flex-1 sm:w-56 sm:flex-none">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => onSearchChange(e.target.value)}
              placeholder="Filter selected..."
              aria-label="Filter registered repositories"
              className="h-8 w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-recessed)] pl-8 pr-3 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--border-active)] focus:outline-none"
            />
          </div>

          <div
            className="inline-flex rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-recessed)] p-0.5 text-xs"
            role="group"
            aria-label="Filter repositories by visibility"
          >
            {(["all", "private", "public"] as const).map((mode) => (
              <button
                key={mode}
                type="button"
                onClick={() => onVisibilityFilterChange(mode)}
                className={`rounded-lg px-2.5 py-1 capitalize transition-colors cursor-pointer ${
                  visibilityFilter === mode
                    ? "bg-[var(--bg-card)] font-medium text-[var(--text-primary)]"
                    : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                }`}
              >
                {mode}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Body */}
      {isLoading ? (
        <div className="space-y-3 p-5">
          {[1, 2, 3].map((idx) => (
            <div
              key={idx}
              className="flex items-center justify-between rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3.5"
            >
              <div className="space-y-2">
                <Skeleton className="h-4 w-44" />
                <Skeleton className="h-3 w-64" />
              </div>
              <Skeleton className="h-8 w-20 rounded-[10px]" />
            </div>
          ))}
        </div>
      ) : repositories.length === 0 ? (
        <div className="p-5">
          {totalCount === 0 ? (
            <EmptyState
              icon={<FolderGit2 className="h-5 w-5" />}
              title="No Repositories Registered Yet"
              description={
                isConnected
                  ? "Browse your authorized GitHub App installations and select repositories to register with RAIHA."
                  : "Connect your GitHub account first to discover and register repositories into your workspace."
              }
              action={
                isConnected ? (
                  <Button type="button" variant="primary" size="sm" onClick={onOpenSelector}>
                    <Plus className="h-3.5 w-3.5" />
                    Select Repositories
                  </Button>
                ) : (
                  <Button type="button" variant="primary" size="sm" onClick={onConnect}>
                    <GitBranch className="h-3.5 w-3.5" />
                    Connect GitHub
                  </Button>
                )
              }
            />
          ) : (
            <EmptyState
              icon={<Search className="h-5 w-5" />}
              title="No Matching Registered Repositories"
              description="No saved repositories match your active search or visibility filter."
              action={
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => {
                    onSearchChange("");
                    onVisibilityFilterChange("all");
                  }}
                >
                  Reset Filters
                </Button>
              }
            />
          )}
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[680px] border-collapse text-left">
            <thead>
              <tr className="border-b border-[var(--border-divider)] bg-[var(--bg-recessed)] text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                <th className="px-5 py-3">Repository</th>
                <th className="px-4 py-3">Visibility</th>
                <th className="px-4 py-3">Branch</th>
                <th className="px-4 py-3">Language</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Added</th>
                <th className="px-5 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-divider)] text-xs">
              {repositories.map((repo) => {
                const isRemoving = removingRepoId === repo.id;
                const safeUrl = isSafeGitHubHtmlUrl(repo.html_url);

                return (
                  <tr
                    key={repo.id}
                    className="transition-colors hover:bg-[var(--bg-hover)]"
                  >
                    <td className="px-5 py-3.5">
                      <div className="max-w-xs space-y-0.5">
                        <div className="flex items-center gap-1.5">
                          <span className="truncate font-semibold text-[var(--text-primary)]">
                            {repo.full_name}
                          </span>
                          {safeUrl && (
                            <a
                              href={repo.html_url}
                              target="_blank"
                              rel="noopener noreferrer"
                              aria-label={`Open ${repo.full_name} on GitHub`}
                              className="shrink-0 text-[var(--text-muted)] hover:text-[var(--text-primary)] transition-colors"
                            >
                              <ExternalLink className="h-3 w-3" />
                            </a>
                          )}
                        </div>
                        {repo.description && (
                          <p className="line-clamp-1 text-[11px] text-[var(--text-muted)]">
                            {repo.description}
                          </p>
                        )}
                      </div>
                    </td>

                    <td className="px-4 py-3.5">
                      <span className="inline-flex items-center gap-1 rounded border border-[var(--border-default)] bg-[var(--bg-surface)] px-2 py-0.5 text-[11px] font-medium capitalize text-[var(--text-body)]">
                        {repo.is_private && <Lock className="h-2.5 w-2.5" />}
                        {repo.visibility}
                      </span>
                    </td>

                    <td className="px-4 py-3.5">
                      <span className="inline-flex items-center gap-1 font-mono text-[11px] text-[var(--text-body)]">
                        <GitBranch className="h-3 w-3 text-[var(--text-muted)]" />
                        {repo.default_branch}
                      </span>
                    </td>

                    <td className="px-4 py-3.5 text-[var(--text-body)]">
                      {repo.primary_language || "—"}
                    </td>

                    <td className="px-4 py-3.5">
                      {repo.is_accessible ? (
                        <span className="inline-flex items-center rounded-md border border-[#10B981]/30 bg-[#10B981]/10 px-2 py-0.5 text-[11px] font-medium text-[#10B981]">
                          Active
                        </span>
                      ) : (
                        <span className="inline-flex items-center rounded-md border border-[#F59E0B]/30 bg-[#F59E0B]/10 px-2 py-0.5 text-[11px] font-medium text-[#F59E0B]">
                          Inactive
                        </span>
                      )}
                    </td>

                    <td className="px-4 py-3.5 text-[var(--text-muted)] whitespace-nowrap">
                      {formatRelativeTime(repo.created_at)}
                    </td>

                    <td className="px-5 py-3.5 text-right">
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        disabled={isRemoving}
                        onClick={() => onRemoveRepository(repo)}
                        aria-label={`Remove ${repo.full_name}`}
                        className="text-[var(--text-muted)] hover:text-[#EF4444]"
                      >
                        {isRemoving ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Trash2 className="h-3.5 w-3.5" />
                        )}
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
