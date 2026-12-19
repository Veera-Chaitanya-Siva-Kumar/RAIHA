"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowDownUp,
  ChevronLeft,
  ChevronRight,
  Layers,
  Loader2,
  Package,
  RefreshCw,
  RotateCw,
  Search,
  ShieldAlert,
  X,
  XCircle,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Dropdown, type DropdownOption } from "@/components/ui/Dropdown";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  fetchGitHubDependencies,
  fetchGitHubDependencySummary,
  type GitHubDependencySortBy,
} from "@/lib/api/github";
import type {
  ApiGitHubDependencySummaryResponse,
  ApiGitHubRepository,
  ApiGitHubRepositoryDependencyItem,
  ApiGitHubRepositorySyncStatusResponse,
} from "@/lib/api/types";
import {
  formatGitHubSyncPhaseLabel,
  getEcosystemDisplayLabel,
  getStatusToneBadgeClasses,
  parseGitHubSecurityApiError,
  type ParsedGitHubSecurityError,
} from "@/lib/github/githubHelpers";
import { formatRelativeTime } from "@/utils/format";

export interface GitHubRepositoryDependenciesPanelProps {
  repository: ApiGitHubRepository;
  syncStatusDetail?: ApiGitHubRepositorySyncStatusResponse | null;
  isDependencyTriggering?: boolean;
  isSyncCancelling?: boolean;
  externalRefreshToken?: number;
  onTriggerDependencyAnalysis?: (force?: boolean) => void;
  onTriggerSync?: () => void;
  onCancelJob?: () => void;
  onSwitchTab?: (tab: "files" | "dependencies" | "security") => void;
  onClose?: () => void;
}

const PAGE_LIMIT = 25;

const DEPTH_OPTIONS: DropdownOption[] = [
  { label: "All Depths", value: "" },
  { label: "Direct", value: "direct" },
  { label: "Transitive", value: "transitive" },
];

const SORT_OPTIONS: DropdownOption[] = [
  { label: "Sort: Package Name", value: "package_name" },
  { label: "Sort: Ecosystem", value: "ecosystem" },
  { label: "Sort: Depth", value: "dependency_depth" },
  { label: "Sort: Resolved Version", value: "resolved_version" },
  { label: "Sort: Scope", value: "dependency_scope" },
];

export function GitHubRepositoryDependenciesPanel({
  repository,
  syncStatusDetail = null,
  isDependencyTriggering = false,
  isSyncCancelling = false,
  externalRefreshToken = 0,
  onTriggerDependencyAnalysis,
  onTriggerSync,
  onCancelJob,
  onSwitchTab,
  onClose,
}: GitHubRepositoryDependenciesPanelProps) {
  const [summary, setSummary] = useState<ApiGitHubDependencySummaryResponse | null>(null);
  const [summaryLoading, setSummaryLoading] = useState<boolean>(true);
  const [summaryError, setSummaryError] = useState<ParsedGitHubSecurityError | null>(null);

  const [items, setItems] = useState<ApiGitHubRepositoryDependencyItem[]>([]);
  const [totalItems, setTotalItems] = useState<number>(0);
  const [listLoading, setListLoading] = useState<boolean>(false);
  const [listError, setListError] = useState<ParsedGitHubSecurityError | null>(null);

  const [ecosystemFilter, setEcosystemFilter] = useState<string>("");
  const [depthFilter, setDepthFilter] = useState<string>("");
  const [searchInput, setSearchInput] = useState<string>("");
  const [debouncedSearch, setDebouncedSearch] = useState<string>("");
  const [sortBy, setSortBy] = useState<GitHubDependencySortBy>("package_name");
  const [sortOrder, setSortOrder] = useState<"asc" | "desc">("asc");
  const [offset, setOffset] = useState<number>(0);

  const [pinnedSyncId, setPinnedSyncId] = useState<string | null>(
    syncStatusDetail?.active_sync_id ?? null
  );
  const [snapshotConflict, setSnapshotConflict] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState<number>(0);

  const summaryAbortRef = useRef<AbortController | null>(null);
  const listAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    const t = setTimeout(() => {
      setDebouncedSearch(searchInput.trim());
      setOffset(0);
    }, 250);
    return () => clearTimeout(t);
  }, [searchInput]);

  const activeJob = syncStatusDetail?.active_job ?? null;
  const isDepJobActive =
    activeJob?.job_scope === "dependency_analysis" &&
    (activeJob.status === "queued" || activeJob.status === "processing");

  useEffect(() => {
    summaryAbortRef.current?.abort();
    const controller = new AbortController();
    summaryAbortRef.current = controller;

    async function loadSummary() {
      setSummaryLoading(true);
      setSummaryError(null);
      try {
        const res = await fetchGitHubDependencySummary(
          repository.id,
          pinnedSyncId ? { sync_id: pinnedSyncId } : undefined,
          { signal: controller.signal }
        );
        if (controller.signal.aborted) return;
        setSummary(res);
        setSnapshotConflict(null);
        if (res.sync_id && !pinnedSyncId) {
          setPinnedSyncId(res.sync_id);
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        const parsed = parseGitHubSecurityApiError(err);
        if (parsed.kind === "snapshot_changed") {
          setSnapshotConflict(parsed.message);
        } else {
          setSummaryError(parsed);
        }
      } finally {
        if (!controller.signal.aborted) {
          setSummaryLoading(false);
        }
      }
    }

    void loadSummary();
    return () => controller.abort();
  }, [repository.id, pinnedSyncId, externalRefreshToken, reloadNonce]);

  useEffect(() => {
    listAbortRef.current?.abort();
    const controller = new AbortController();
    listAbortRef.current = controller;

    if (!summary || !summary.analyzed) {
      void Promise.resolve().then(() => {
        if (controller.signal.aborted) return;
        setItems([]);
        setTotalItems(0);
        setListLoading(false);
      });
      return () => controller.abort();
    }

    async function loadList() {
      setListLoading(true);
      setListError(null);
      try {
        const res = await fetchGitHubDependencies(
          repository.id,
          {
            sync_id: pinnedSyncId || summary?.sync_id || undefined,
            ecosystem: ecosystemFilter || undefined,
            depth: depthFilter || undefined,
            search: debouncedSearch || undefined,
            sort_by: sortBy,
            sort_order: sortOrder,
            limit: PAGE_LIMIT,
            offset,
          },
          { signal: controller.signal }
        );
        if (controller.signal.aborted) return;
        setItems(res.items);
        setTotalItems(res.total);
      } catch (err) {
        if (controller.signal.aborted) return;
        const parsed = parseGitHubSecurityApiError(err);
        if (parsed.kind === "snapshot_changed") {
          setSnapshotConflict(parsed.message);
        } else {
          setListError(parsed);
        }
      } finally {
        if (!controller.signal.aborted) {
          setListLoading(false);
        }
      }
    }

    void loadList();
    return () => controller.abort();
  }, [
    repository.id,
    pinnedSyncId,
    summary,
    ecosystemFilter,
    depthFilter,
    debouncedSearch,
    sortBy,
    sortOrder,
    offset,
    externalRefreshToken,
    reloadNonce,
  ]);

  const ecosystemOptions: DropdownOption[] = useMemo(() => {
    const breakdown = summary?.ecosystem_breakdown ?? {};
    const keys = Object.keys(breakdown).sort();
    return [
      { label: "All Ecosystems", value: "" },
      ...keys.map((eco) => ({
        label: `${getEcosystemDisplayLabel(eco)} (${breakdown[eco] ?? 0})`,
        value: eco,
      })),
    ];
  }, [summary?.ecosystem_breakdown]);

  const hasActiveFilters = Boolean(ecosystemFilter || depthFilter || debouncedSearch);
  const currentPage = Math.floor(offset / PAGE_LIMIT) + 1;
  const totalPages = Math.max(1, Math.ceil(totalItems / PAGE_LIMIT));

  const badgeTone = isDepJobActive ? "info" : summary?.analyzed ? "success" : "neutral";

  return (
    <Card variant="glass" className="p-0 overflow-hidden">
      <div className="px-4 py-3.5 border-b border-[var(--border-divider)] flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <Package className="h-4 w-4 shrink-0 text-[var(--text-primary)]" />
            <h3 className="text-[14px] font-medium text-[var(--text-strong)] truncate">
              Dependency Inventory — {repository.full_name}
            </h3>
            <span
              className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-medium ${getStatusToneBadgeClasses(
                badgeTone
              )}`}
            >
              {isDepJobActive
                ? "Analyzing"
                : summary?.analyzed
                ? `${summary.total_dependencies_count} Dependencies`
                : "Not Analyzed"}
            </span>
            {summary?.commit_sha && (
              <span className="inline-flex items-center rounded border border-[var(--border-divider)] bg-[var(--bg-recessed)] px-2 py-0.5 text-[11px] font-mono text-[var(--text-muted)]">
                {summary.commit_sha.slice(0, 8)}
              </span>
            )}
          </div>
          <p className="mt-1 text-[12px] text-[var(--text-muted)]">
            {summary?.analyzed_at
              ? `Last dependency analysis completed ${formatRelativeTime(summary.analyzed_at)}.`
              : "Parses manifests and lockfiles inside the verified sanitized repository snapshot."}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          {summary?.has_source_snapshot && !isDepJobActive && onTriggerDependencyAnalysis && (
            <Button
              variant={summary.analyzed ? "secondary" : "primary"}
              size="sm"
              onClick={() => onTriggerDependencyAnalysis(summary.analyzed)}
              disabled={isDependencyTriggering}
            >
              {isDependencyTriggering ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Layers className="h-3.5 w-3.5" />
              )}
              {summary.analyzed ? "Re-analyze Dependencies" : "Analyze Dependencies"}
            </Button>
          )}

          {summary?.analyzed && onSwitchTab && (
            <Button variant="secondary" size="sm" onClick={() => onSwitchTab("security")}>
              <ShieldAlert className="h-3.5 w-3.5" />
              View Vulnerabilities
            </Button>
          )}

          {isDepJobActive && onCancelJob && (
            <Button
              variant="danger"
              size="sm"
              onClick={onCancelJob}
              disabled={isSyncCancelling}
            >
              {isSyncCancelling ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <XCircle className="h-3.5 w-3.5" />
              )}
              Cancel
            </Button>
          )}

          <Button
            variant="secondary"
            size="sm"
            onClick={() => setReloadNonce((n) => n + 1)}
            disabled={summaryLoading || listLoading}
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${summaryLoading || listLoading ? "animate-spin" : ""}`}
            />
            Refresh
          </Button>

          {onClose && (
            <Button variant="ghost" size="sm" onClick={onClose} aria-label="Close workspace">
              <X className="h-4 w-4" />
            </Button>
          )}
        </div>
      </div>

      {(isDepJobActive || isDependencyTriggering) && (
        <div className="px-4 py-2.5 border-b border-[var(--border-divider)] bg-[var(--bg-recessed)] flex items-center justify-between gap-2 text-[12px]">
          <div className="flex items-center gap-2 text-[var(--text-body)]">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--text-primary)] shrink-0" />
            <span className="font-medium text-[var(--text-strong)]">
              {formatGitHubSyncPhaseLabel(activeJob?.progress_phase)}
              {activeJob && activeJob.progress_total > 0
                ? ` (${activeJob.progress_completed}/${activeJob.progress_total})`
                : "..."}
            </span>
          </div>
          <span className="text-[11px] text-[var(--text-muted)]">
            Inventory updates automatically when finished.
          </span>
        </div>
      )}

      {snapshotConflict && (
        <div className="px-4 py-3 border-b border-[var(--border-divider)] bg-[#F59E0B]/10 flex flex-wrap items-center justify-between gap-3 text-[12px]">
          <div className="flex items-center gap-2 text-[var(--text-body)]">
            <AlertTriangle className="h-4 w-4 text-[#F59E0B] shrink-0" />
            <span>{snapshotConflict}</span>
          </div>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => {
              setPinnedSyncId(null);
              setSnapshotConflict(null);
              setOffset(0);
              setReloadNonce((n) => n + 1);
            }}
          >
            <RotateCw className="h-3.5 w-3.5" />
            Reload Latest Snapshot
          </Button>
        </div>
      )}

      {summaryLoading && !summary ? (
        <div className="p-5 space-y-4">
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
            {Array.from({ length: 5 }).map((_, idx) => (
              <Skeleton key={idx} className="h-20 rounded-xl" />
            ))}
          </div>
          <Skeleton className="h-64 rounded-xl" />
        </div>
      ) : summaryError ? (
        <div className="p-8">
          <EmptyState
            icon={<AlertTriangle className="h-5 w-5" />}
            title="Unable to Load Dependency Summary"
            description={summaryError.message}
            action={
              <Button variant="secondary" size="sm" onClick={() => setReloadNonce((n) => n + 1)}>
                <RefreshCw className="h-3.5 w-3.5" />
                Retry
              </Button>
            }
          />
        </div>
      ) : !summary?.has_source_snapshot ? (
        <div className="p-8">
          <EmptyState
            icon={<Package className="h-5 w-5" />}
            title="No Indexed Source Snapshot Yet"
            description="Synchronize this repository first to index manifests and lockfiles."
            action={
              onTriggerSync ? (
                <Button variant="primary" size="sm" onClick={onTriggerSync}>
                  Sync Repository
                </Button>
              ) : undefined
            }
          />
        </div>
      ) : !summary.analyzed ? (
        <div className="p-8">
          <EmptyState
            icon={<Layers className="h-5 w-5" />}
            title="Dependencies Not Analyzed Yet"
            description="Run deterministic dependency parsing on this snapshot's manifests and lockfiles."
            action={
              onTriggerDependencyAnalysis ? (
                <Button
                  variant="primary"
                  size="sm"
                  onClick={() => onTriggerDependencyAnalysis(false)}
                  disabled={isDependencyTriggering || isDepJobActive}
                >
                  {isDependencyTriggering || isDepJobActive ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Layers className="h-3.5 w-3.5" />
                  )}
                  Analyze Dependencies
                </Button>
              ) : undefined
            }
          />
        </div>
      ) : (
        <div className="p-4 sm:p-5 space-y-5">
          {summary.partial_reasons && summary.partial_reasons.length > 0 && (
            <div className="rounded-lg border border-[#F59E0B]/30 bg-[#F59E0B]/10 px-3.5 py-2.5 text-[12px] text-[var(--text-body)] flex items-start gap-2">
              <AlertTriangle className="h-4 w-4 text-[#F59E0B] shrink-0 mt-0.5" />
              <div>
                <span className="font-medium text-[var(--text-strong)]">
                  Partial manifest warnings:{" "}
                </span>
                <span>{summary.partial_reasons.join(" · ")}</span>
              </div>
            </div>
          )}
          {/* Dependency Overview Metrics */}
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
            <div className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3.5">
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                Total Dependencies
              </div>
              <div className="mt-1.5 text-[20px] font-semibold text-[var(--text-strong)]">
                {summary.total_dependencies_count}
              </div>
            </div>
            <div className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3.5">
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                Direct
              </div>
              <div className="mt-1.5 text-[20px] font-semibold text-[var(--text-strong)]">
                {summary.direct_dependencies_count}
              </div>
            </div>
            <div className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3.5">
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                Transitive
              </div>
              <div className="mt-1.5 text-[20px] font-semibold text-[var(--text-strong)]">
                {summary.transitive_dependencies_count}
              </div>
            </div>
            <div className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3.5">
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                Manifests Parsed
              </div>
              <div className="mt-1.5 text-[20px] font-semibold text-[var(--text-strong)]">
                {summary.manifests_parsed_count}
              </div>
            </div>
            <div className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3.5">
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                Lockfiles Parsed
              </div>
              <div className="mt-1.5 text-[20px] font-semibold text-[var(--text-strong)]">
                {summary.lockfiles_parsed_count}
              </div>
            </div>
          </div>

          {/* Filter Bar */}
          <div className="flex flex-col xl:flex-row xl:items-center gap-2.5">
            <div className="flex flex-wrap items-center gap-2 flex-1">
              <Dropdown
                size="sm"
                options={ecosystemOptions}
                value={ecosystemFilter}
                onChange={(val) => {
                  setEcosystemFilter(val);
                  setOffset(0);
                }}
                className="w-full sm:w-44"
              />
              <Dropdown
                size="sm"
                options={DEPTH_OPTIONS}
                value={depthFilter}
                onChange={(val) => {
                  setDepthFilter(val);
                  setOffset(0);
                }}
                className="w-full sm:w-36"
              />
              <div className="relative flex-1 min-w-[200px]">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-[var(--text-muted)]" />
                <input
                  type="text"
                  value={searchInput}
                  onChange={(e) => setSearchInput(e.target.value)}
                  placeholder="Search packages or manifests..."
                  className="h-8 w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-card)] pl-8 pr-3 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--border-active)] focus:outline-none"
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2 shrink-0">
              <Dropdown
                size="sm"
                options={SORT_OPTIONS}
                value={sortBy}
                onChange={(val) => {
                  setSortBy(val as GitHubDependencySortBy);
                  setOffset(0);
                }}
                className="w-48"
              />
              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  setSortOrder((prev) => (prev === "asc" ? "desc" : "asc"));
                  setOffset(0);
                }}
              >
                <ArrowDownUp className="h-3.5 w-3.5" />
                {sortOrder === "asc" ? "Asc" : "Desc"}
              </Button>
              {hasActiveFilters && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setEcosystemFilter("");
                    setDepthFilter("");
                    setSearchInput("");
                    setDebouncedSearch("");
                    setOffset(0);
                  }}
                >
                  Reset
                </Button>
              )}
            </div>
          </div>

          {listLoading ? (
            <div className="space-y-2">
              {Array.from({ length: 5 }).map((_, idx) => (
                <Skeleton key={idx} className="h-12 rounded-lg" />
              ))}
            </div>
          ) : listError ? (
            <EmptyState
              icon={<AlertTriangle className="h-5 w-5" />}
              title="Failed to Load Dependencies"
              description={listError.message}
            />
          ) : items.length === 0 ? (
            <EmptyState
              icon={<Package className="h-5 w-5" />}
              title={
                hasActiveFilters
                  ? "No Matching Dependencies"
                  : "No Supported Package Dependencies Found"
              }
              description={
                hasActiveFilters
                  ? "No dependencies match your current filter selection."
                  : "No supported manifest or lockfile dependencies were extracted from this snapshot."
              }
            />
          ) : (
            <>
              <div className="hidden md:block rounded-xl border border-[var(--border-divider)] overflow-hidden">
                <div className="overflow-x-auto">
                  <table className="w-full text-left border-collapse">
                    <thead>
                      <tr className="border-b border-[var(--border-divider)] bg-[var(--bg-recessed)] text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                        <th className="py-2.5 px-3.5">Package</th>
                        <th className="py-2.5 px-3">Ecosystem</th>
                        <th className="py-2.5 px-3">Version</th>
                        <th className="py-2.5 px-3">Depth / Scope</th>
                        <th className="py-2.5 px-3">Source</th>
                        <th className="py-2.5 px-3.5">Manifest / Lockfile</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border-divider)] text-[12px]">
                      {items.map((dep) => (
                        <tr key={dep.id} className="hover:bg-[var(--bg-hover)] transition-colors">
                          <td className="py-2.5 px-3.5 font-mono font-medium text-[var(--text-strong)]">
                            {dep.package_name}
                          </td>
                          <td className="py-2.5 px-3 text-[var(--text-body)] whitespace-nowrap">
                            {getEcosystemDisplayLabel(dep.ecosystem)}
                          </td>
                          <td className="py-2.5 px-3 font-mono text-[var(--text-primary)] whitespace-nowrap">
                            {dep.resolved_version || dep.declared_requirement || "Unresolved"}
                          </td>
                          <td className="py-2.5 px-3 text-[var(--text-muted)] capitalize whitespace-nowrap">
                            {dep.dependency_depth} · {dep.dependency_scope}
                          </td>
                          <td className="py-2.5 px-3 text-[var(--text-muted)] whitespace-nowrap">
                            {dep.version_source}
                          </td>
                          <td className="py-2.5 px-3.5 font-mono text-[11px] text-[var(--text-muted)] break-all">
                            {dep.lockfile_path || dep.manifest_path || "Not supplied"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="md:hidden space-y-2">
                {items.map((dep) => (
                  <div
                    key={dep.id}
                    className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3 text-[12px] space-y-1"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <span className="font-mono font-medium text-[var(--text-strong)] break-all">
                        {dep.package_name}
                      </span>
                      <span className="font-mono text-[var(--text-primary)] shrink-0">
                        {dep.resolved_version || dep.declared_requirement || "Unresolved"}
                      </span>
                    </div>
                    <div className="text-[11px] text-[var(--text-muted)]">
                      {getEcosystemDisplayLabel(dep.ecosystem)} · {dep.dependency_depth} ·{" "}
                      {dep.version_source}
                    </div>
                  </div>
                ))}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 pt-1 text-[12px] text-[var(--text-muted)]">
                <div>
                  Showing <span className="text-[var(--text-primary)]">{offset + 1}</span>–
                  <span className="text-[var(--text-primary)]">
                    {Math.min(offset + items.length, totalItems)}
                  </span>{" "}
                  of <span className="text-[var(--text-primary)]">{totalItems}</span> dependencies
                </div>
                <div className="flex items-center gap-2">
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_LIMIT))}
                    disabled={offset === 0}
                  >
                    <ChevronLeft className="h-3.5 w-3.5" />
                    Previous
                  </Button>
                  <span className="px-1.5 text-[11px] font-mono text-[var(--text-body)]">
                    Page {currentPage} / {totalPages}
                  </span>
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => setOffset((prev) => prev + PAGE_LIMIT)}
                    disabled={offset + items.length >= totalItems}
                  >
                    Next
                    <ChevronRight className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </div>
            </>
          )}
        </div>
      )}
    </Card>
  );
}
