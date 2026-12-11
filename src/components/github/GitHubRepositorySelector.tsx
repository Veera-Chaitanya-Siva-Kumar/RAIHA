"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  Check,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  FolderGit2,
  Loader2,
  Lock,
  Plus,
  Search,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Modal } from "@/components/ui/Modal";
import { Skeleton } from "@/components/ui/Skeleton";
import { ApiError } from "@/lib/api/client";
import {
  fetchRemoteGitHubRepositories,
  selectGitHubRepository,
} from "@/lib/api/github";
import type {
  ApiGitHubRemoteRepositoryItem,
  ApiGitHubRepository,
} from "@/lib/api/types";

interface GitHubRepositorySelectorProps {
  open: boolean;
  appInstallUrl: string | null;
  onClose: () => void;
  onRepositorySelected: (repo: ApiGitHubRepository) => void;
  onErrorNotification: (title: string, message: string) => void;
}

const PER_PAGE = 10;

export function GitHubRepositorySelector({
  open,
  appInstallUrl,
  onClose,
  onRepositorySelected,
  onErrorNotification,
}: GitHubRepositorySelectorProps) {
  const [items, setItems] = useState<ApiGitHubRemoteRepositoryItem[]>([]);
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [hasNext, setHasNext] = useState(false);
  const [installationCount, setInstallationCount] = useState(0);
  const [searchInput, setSearchInput] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selectingFullName, setSelectingFullName] = useState<string | null>(null);

  const loadRemoteRepos = useCallback(
    async (targetPage: number, query: string) => {
      setIsLoading(true);
      setLoadError(null);
      try {
        const res = await fetchRemoteGitHubRepositories({
          page: targetPage,
          per_page: PER_PAGE,
          search: query || undefined,
        });
        setItems(res.items);
        setPage(res.page);
        setTotal(res.total);
        setHasNext(res.has_next);
        setInstallationCount(res.installation_count);
      } catch (err) {
        const msg =
          err instanceof ApiError
            ? err.message
            : "Unable to load authorized repositories from GitHub.";
        setLoadError(msg);
      } finally {
        setIsLoading(false);
      }
    },
    []
  );

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    void Promise.resolve()
      .then(() => loadRemoteRepos(1, appliedSearch))
      .catch(() => {
        if (!cancelled) setLoadError("Unable to load authorized repositories from GitHub.");
      });
    return () => {
      cancelled = true;
    };
  }, [open, appliedSearch, loadRemoteRepos]);

  function handleSearchSubmit(e: React.FormEvent) {
    e.preventDefault();
    setPage(1);
    setAppliedSearch(searchInput.trim());
  }

  async function handleSelectRepo(item: ApiGitHubRemoteRepositoryItem) {
    setSelectingFullName(item.full_name);
    try {
      const created = await selectGitHubRepository(item.full_name);
      setItems((prev) =>
        prev.map((row) =>
          row.github_repo_id === item.github_repo_id
            ? { ...row, already_imported: true }
            : row
        )
      );
      onRepositorySelected(created);
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : `Failed to register ${item.full_name}.`;
      onErrorNotification("Repository Selection Failed", msg);
    } finally {
      setSelectingFullName(null);
    }
  }

  const safeInstallUrl =
    appInstallUrl && appInstallUrl.startsWith("https://github.com/")
      ? appInstallUrl
      : null;

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Discover GitHub Repositories"
      subtitle="Select authorized repositories to register into your RAIHA workspace"
      maxWidthClass="max-w-2xl"
    >
      <div className="space-y-4">
        <form onSubmit={handleSearchSubmit} className="flex items-center gap-2">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--text-muted)]" />
            <input
              type="text"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Search repositories by owner/name, language, or description..."
              aria-label="Search remote repositories"
              className="h-9 w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-recessed)] pl-9 pr-3 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--border-active)] focus:outline-none"
            />
          </div>
          <Button type="submit" variant="secondary" size="sm" disabled={isLoading}>
            Search
          </Button>
          {appliedSearch && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => {
                setSearchInput("");
                setAppliedSearch("");
                setPage(1);
              }}
            >
              Clear
            </Button>
          )}
        </form>

        {loadError ? (
          <div className="rounded-lg border border-[#EF4444]/35 bg-[#EF4444]/10 p-3.5 text-xs text-[#EF4444]">
            {loadError}
          </div>
        ) : isLoading ? (
          <div className="space-y-2.5">
            {[1, 2, 3, 4].map((idx) => (
              <div
                key={idx}
                className="flex items-center justify-between rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3"
              >
                <div className="space-y-1.5">
                  <Skeleton className="h-4 w-48" />
                  <Skeleton className="h-3 w-72" />
                </div>
                <Skeleton className="h-8 w-20 rounded-[10px]" />
              </div>
            ))}
          </div>
        ) : items.length === 0 ? (
          <EmptyState
            icon={<FolderGit2 className="h-5 w-5" />}
            title={
              installationCount === 0
                ? "No GitHub App Installations Found"
                : "No Matching Repositories"
            }
            description={
              installationCount === 0
                ? "Install RAIHA's GitHub App on at least one repository or organization on GitHub to make it discoverable here."
                : "Try adjusting your search query or verify repository selection in GitHub App settings."
            }
            action={
              safeInstallUrl ? (
                <a
                  href={safeInstallUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex h-8 items-center gap-1.5 rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-card)] px-3 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-surface)] transition-colors"
                >
                  Configure on GitHub
                  <ExternalLink className="h-3.5 w-3.5" />
                </a>
              ) : undefined
            }
          />
        ) : (
          <div className="max-h-[380px] space-y-2 overflow-y-auto pr-1">
            {items.map((repo) => {
              const isBusy = selectingFullName === repo.full_name;
              return (
                <div
                  key={repo.github_repo_id}
                  className="flex flex-col gap-3 rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3.5 sm:flex-row sm:items-center sm:justify-between"
                >
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate text-[13px] font-semibold text-[var(--text-primary)]">
                        {repo.full_name}
                      </span>
                      <span className="inline-flex items-center gap-1 rounded border border-[var(--border-divider)] bg-[var(--bg-card)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-muted)]">
                        {repo.is_private && <Lock className="h-2.5 w-2.5" />}
                        {repo.visibility}
                      </span>
                      {repo.primary_language && (
                        <span className="rounded border border-[var(--border-divider)] bg-[var(--bg-card)] px-1.5 py-0.5 text-[10px] text-[var(--text-secondary)]">
                          {repo.primary_language}
                        </span>
                      )}
                    </div>
                    {repo.description && (
                      <p className="line-clamp-1 text-xs text-[var(--text-muted)]">
                        {repo.description}
                      </p>
                    )}
                    <p className="text-[11px] text-[var(--text-muted)]">
                      Default branch: <code className="text-[var(--text-body)]">{repo.default_branch}</code>
                    </p>
                  </div>

                  <div className="shrink-0">
                    {repo.already_imported ? (
                      <span className="inline-flex h-8 items-center gap-1.5 rounded-[10px] border border-[#10B981]/30 bg-[#10B981]/10 px-3 text-xs font-medium text-[#10B981]">
                        <Check className="h-3.5 w-3.5" />
                        Added
                      </span>
                    ) : (
                      <Button
                        type="button"
                        variant="primary"
                        size="sm"
                        disabled={Boolean(selectingFullName)}
                        onClick={() => void handleSelectRepo(repo)}
                        data-testid={`select-repo-${repo.name}`}
                      >
                        {isBusy ? (
                          <>
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            Adding...
                          </>
                        ) : (
                          <>
                            <Plus className="h-3.5 w-3.5" />
                            Select
                          </>
                        )}
                      </Button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {/* Pagination Footer */}
        <div className="flex items-center justify-between border-t border-[var(--border-divider)] pt-3 text-xs text-[var(--text-muted)]">
          <span>
            {total} {total === 1 ? "repository" : "repositories"} discovered
          </span>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={page <= 1 || isLoading}
              onClick={() => void loadRemoteRepos(page - 1, appliedSearch)}
            >
              <ChevronLeft className="h-3.5 w-3.5" />
              Prev
            </Button>
            <span className="px-1 text-[var(--text-body)]">Page {page}</span>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={!hasNext || isLoading}
              onClick={() => void loadRemoteRepos(page + 1, appliedSearch)}
            >
              Next
              <ChevronRight className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      </div>
    </Modal>
  );
}
