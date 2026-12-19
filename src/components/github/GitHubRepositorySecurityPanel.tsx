"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowDownUp,
  ChevronLeft,
  ChevronRight,
  Clock,
  Info,
  Loader2,
  Package,
  RefreshCw,
  RotateCw,
  Search,
  Shield,
  ShieldAlert,
  ShieldCheck,
  X,
  XCircle,
} from "lucide-react";
import { GitHubVulnerabilityDetailModal } from "@/components/github/GitHubVulnerabilityDetailModal";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Dropdown, type DropdownOption } from "@/components/ui/Dropdown";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import {
  fetchGitHubDependencySummary,
  fetchGitHubVulnerabilities,
  fetchGitHubVulnerabilitySummary,
  type GitHubVulnerabilitySortBy,
} from "@/lib/api/github";
import type {
  ApiGitHubDependencySummaryResponse,
  ApiGitHubRepository,
  ApiGitHubRepositorySyncStatusResponse,
  ApiGitHubVulnerabilityFindingItem,
  ApiGitHubVulnerabilitySummaryResponse,
} from "@/lib/api/types";
import {
  formatCvssScoreLabel,
  formatSkipReasonLabel,
  formatVulnerabilityScanStatusDisplay,
  getEcosystemDisplayLabel,
  getSeverityBadgeClasses,
  getSeverityLabel,
  getStatusToneBadgeClasses,
  parseGitHubSecurityApiError,
  type ParsedGitHubSecurityError,
} from "@/lib/github/githubHelpers";
import { formatRelativeTime } from "@/utils/format";

export interface GitHubRepositorySecurityPanelProps {
  repository: ApiGitHubRepository;
  syncStatusDetail?: ApiGitHubRepositorySyncStatusResponse | null;
  isScanTriggering?: boolean;
  isDependencyTriggering?: boolean;
  isSyncCancelling?: boolean;
  externalRefreshToken?: number;
  onTriggerScan?: (options?: { force?: boolean; force_refresh?: boolean }) => void;
  onTriggerDependencyAnalysis?: () => void;
  onTriggerSync?: () => void;
  onCancelJob?: () => void;
  onSwitchTab?: (tab: "files" | "dependencies" | "security") => void;
  onClose?: () => void;
}

const PAGE_LIMIT = 25;

const SEVERITY_OPTIONS: DropdownOption[] = [
  { label: "All Severities", value: "" },
  { label: "Critical", value: "CRITICAL" },
  { label: "High", value: "HIGH" },
  { label: "Medium", value: "MEDIUM" },
  { label: "Low", value: "LOW" },
  { label: "Unknown", value: "UNKNOWN" },
];

const SORT_OPTIONS: DropdownOption[] = [
  { label: "Sort: Severity", value: "severity" },
  { label: "Sort: CVSS Score", value: "cvss_score" },
  { label: "Sort: Package Name", value: "package_name" },
  { label: "Sort: Ecosystem", value: "ecosystem" },
  { label: "Sort: Advisory ID", value: "osv_id" },
];

const FALLBACK_ECOSYSTEMS = ["npm", "PyPI", "crates.io", "Go", "Packagist", "Maven", "NuGet"];

export function GitHubRepositorySecurityPanel({
  repository,
  syncStatusDetail = null,
  isScanTriggering = false,
  isDependencyTriggering = false,
  isSyncCancelling = false,
  externalRefreshToken = 0,
  onTriggerScan,
  onTriggerDependencyAnalysis,
  onTriggerSync,
  onCancelJob,
  onSwitchTab,
  onClose,
}: GitHubRepositorySecurityPanelProps) {
  const [summary, setSummary] = useState<ApiGitHubVulnerabilitySummaryResponse | null>(null);
  const [depSummary, setDepSummary] = useState<ApiGitHubDependencySummaryResponse | null>(null);
  const [summaryLoading, setSummaryLoading] = useState<boolean>(true);
  const [summaryError, setSummaryError] = useState<ParsedGitHubSecurityError | null>(null);

  const [findings, setFindings] = useState<ApiGitHubVulnerabilityFindingItem[]>([]);
  const [totalFindings, setTotalFindings] = useState<number>(0);
  const [findingsLoading, setFindingsLoading] = useState<boolean>(false);
  const [findingsError, setFindingsError] = useState<ParsedGitHubSecurityError | null>(null);

  const [severityFilter, setSeverityFilter] = useState<string>("");
  const [ecosystemFilter, setEcosystemFilter] = useState<string>("");
  const [packageInput, setPackageInput] = useState<string>("");
  const [debouncedPackage, setDebouncedPackage] = useState<string>("");
  const [advisoryInput, setAdvisoryInput] = useState<string>("");
  const [debouncedAdvisory, setDebouncedAdvisory] = useState<string>("");
  const [sortBy, setSortBy] = useState<GitHubVulnerabilitySortBy>("severity");
  const [sortOrder, setSortOrder] = useState<"asc" | "desc">("desc");
  const [offset, setOffset] = useState<number>(0);

  const [forceRefreshCache, setForceRefreshCache] = useState<boolean>(false);
  const [pinnedSyncId, setPinnedSyncId] = useState<string | null>(
    syncStatusDetail?.active_sync_id ?? null
  );
  const [snapshotConflict, setSnapshotConflict] = useState<string | null>(null);
  const [selectedFinding, setSelectedFinding] =
    useState<ApiGitHubVulnerabilityFindingItem | null>(null);
  const [reloadNonce, setReloadNonce] = useState<number>(0);

  const summaryAbortRef = useRef<AbortController | null>(null);
  const findingsAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    const t = setTimeout(() => {
      setDebouncedPackage(packageInput.trim());
      setOffset(0);
    }, 250);
    return () => clearTimeout(t);
  }, [packageInput]);

  useEffect(() => {
    const t = setTimeout(() => {
      setDebouncedAdvisory(advisoryInput.trim());
      setOffset(0);
    }, 250);
    return () => clearTimeout(t);
  }, [advisoryInput]);

  const activeJob = syncStatusDetail?.active_job ?? null;
  const latestJob = syncStatusDetail?.latest_job ?? null;
  const isVulnJobActive =
    activeJob?.job_scope === "vulnerability_scan" &&
    (activeJob.status === "queued" || activeJob.status === "processing");
  const isDepJobActive =
    activeJob?.job_scope === "dependency_analysis" &&
    (activeJob.status === "queued" || activeJob.status === "processing");

  const statusDisplay = useMemo(
    () =>
      formatVulnerabilityScanStatusDisplay(
        summary,
        activeJob ?? latestJob,
        isScanTriggering
      ),
    [summary, activeJob, latestJob, isScanTriggering]
  );

  // Load vulnerability summary + dependency summary (NEVER triggers a scan automatically).
  useEffect(() => {
    summaryAbortRef.current?.abort();
    const controller = new AbortController();
    summaryAbortRef.current = controller;

    async function loadSummary() {
      setSummaryLoading(true);
      setSummaryError(null);
      try {
        const [vulnResult, depResult] = await Promise.allSettled([
          fetchGitHubVulnerabilitySummary(
            repository.id,
            pinnedSyncId ? { sync_id: pinnedSyncId } : undefined,
            { signal: controller.signal }
          ),
          fetchGitHubDependencySummary(
            repository.id,
            pinnedSyncId ? { sync_id: pinnedSyncId } : undefined,
            { signal: controller.signal }
          ),
        ]);
        if (controller.signal.aborted) return;

        if (vulnResult.status === "rejected") {
          const parsed = parseGitHubSecurityApiError(vulnResult.reason);
          if (parsed.kind === "snapshot_changed") {
            setSnapshotConflict(parsed.message);
          } else {
            setSummaryError(parsed);
          }
          return;
        }

        const res = vulnResult.value;
        setSummary(res);
        setSnapshotConflict(null);
        if (res.sync_id && !pinnedSyncId) {
          setPinnedSyncId(res.sync_id);
        }
        if (depResult.status === "fulfilled") {
          setDepSummary(depResult.value);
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

  // Load paginated findings when repository has a dependency run & completed/partial scan.
  useEffect(() => {
    findingsAbortRef.current?.abort();
    const controller = new AbortController();
    findingsAbortRef.current = controller;

    if (!summary || !summary.has_dependency_run || !summary.scan_id) {
      void Promise.resolve().then(() => {
        if (controller.signal.aborted) return;
        setFindings([]);
        setTotalFindings(0);
        setFindingsLoading(false);
      });
      return () => controller.abort();
    }

    async function loadFindings() {
      setFindingsLoading(true);
      setFindingsError(null);
      try {
        const res = await fetchGitHubVulnerabilities(
          repository.id,
          {
            sync_id: pinnedSyncId || summary?.sync_id || undefined,
            severity: severityFilter || undefined,
            ecosystem: ecosystemFilter || undefined,
            package: debouncedPackage || undefined,
            vuln_id: debouncedAdvisory || undefined,
            sort_by: sortBy,
            sort_order: sortOrder,
            limit: PAGE_LIMIT,
            offset,
          },
          { signal: controller.signal }
        );
        if (controller.signal.aborted) return;
        setFindings(res.items);
        setTotalFindings(res.total);
      } catch (err) {
        if (controller.signal.aborted) return;
        const parsed = parseGitHubSecurityApiError(err);
        if (parsed.kind === "snapshot_changed") {
          setSnapshotConflict(parsed.message);
        } else {
          setFindingsError(parsed);
        }
      } finally {
        if (!controller.signal.aborted) {
          setFindingsLoading(false);
        }
      }
    }

    void loadFindings();
    return () => controller.abort();
  }, [
    repository.id,
    pinnedSyncId,
    summary,
    severityFilter,
    ecosystemFilter,
    debouncedPackage,
    debouncedAdvisory,
    sortBy,
    sortOrder,
    offset,
    externalRefreshToken,
    reloadNonce,
  ]);

  const ecosystemOptions: DropdownOption[] = useMemo(() => {
    const breakdown = depSummary?.ecosystem_breakdown ?? {};
    const keysFromDep = Object.keys(breakdown);
    const keysFromFindings = Array.from(new Set(findings.map((f) => f.ecosystem)));
    const combined = Array.from(
      new Set([...keysFromDep, ...keysFromFindings])
    ).sort();
    const finalKeys = combined.length > 0 ? combined : FALLBACK_ECOSYSTEMS;

    return [
      { label: "All Ecosystems", value: "" },
      ...finalKeys.map((eco) => ({
        label:
          typeof breakdown[eco] === "number"
            ? `${getEcosystemDisplayLabel(eco)} (${breakdown[eco]})`
            : getEcosystemDisplayLabel(eco),
        value: eco,
      })),
    ];
  }, [depSummary?.ecosystem_breakdown, findings]);

  const hasActiveFilters = Boolean(
    severityFilter || ecosystemFilter || debouncedPackage || debouncedAdvisory
  );

  const handleResetFilters = useCallback(() => {
    setSeverityFilter("");
    setEcosystemFilter("");
    setPackageInput("");
    setDebouncedPackage("");
    setAdvisoryInput("");
    setDebouncedAdvisory("");
    setOffset(0);
  }, []);

  const handleReloadLatestSnapshot = useCallback(() => {
    setPinnedSyncId(null);
    setSnapshotConflict(null);
    setOffset(0);
    setReloadNonce((n) => n + 1);
  }, []);

  const handleTriggerScanClick = useCallback(() => {
    const alreadyScanned =
      summary?.scan_status === "completed" ||
      summary?.scan_status === "completed_with_warnings";
    onTriggerScan?.({
      force: alreadyScanned || forceRefreshCache,
      force_refresh: forceRefreshCache,
    });
  }, [summary?.scan_status, forceRefreshCache, onTriggerScan]);

  const currentPage = Math.floor(offset / PAGE_LIMIT) + 1;
  const totalPages = Math.max(1, Math.ceil(totalFindings / PAGE_LIMIT));

  const skipEntries = useMemo(
    () =>
      Object.entries(summary?.skip_reason_counts ?? {}).filter(
        ([, count]) => typeof count === "number" && count > 0
      ),
    [summary?.skip_reason_counts]
  );

  const isNotScanned = !summary?.scanned && !summary?.scan_id;

  return (
    <>
      <Card variant="glass" className="p-0 overflow-hidden">
        {/* Header */}
        <div className="px-4 py-3.5 border-b border-[var(--border-divider)] flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <Shield className="h-4 w-4 shrink-0 text-[var(--text-primary)]" />
              <h3 className="text-[14px] font-medium text-[var(--text-strong)] truncate">
                Vulnerability Intelligence — {repository.full_name}
              </h3>
              <span
                className={`inline-flex items-center rounded-md border px-2 py-0.5 text-[11px] font-medium ${getStatusToneBadgeClasses(
                  statusDisplay.tone
                )}`}
              >
                {statusDisplay.label}
              </span>
              {summary?.has_dependency_run && summary.commit_sha && (
                <span className="inline-flex items-center rounded border border-[var(--border-divider)] bg-[var(--bg-recessed)] px-2 py-0.5 text-[11px] font-mono text-[var(--text-muted)]">
                  {summary.commit_sha.slice(0, 8)}
                </span>
              )}
            </div>
            <p className="mt-1 text-[12px] text-[var(--text-muted)]">
              {summary?.has_dependency_run
                ? `Evaluates resolved dependencies against Google OSV advisories. ${
                    summary.scan_completed_at
                      ? `Last scan completed ${formatRelativeTime(summary.scan_completed_at)}.`
                      : "Manual scan required to query OSV advisories."
                  }`
                : "OSV vulnerability scanning requires completed repository source indexing and dependency analysis."}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2 shrink-0">
            {summary?.has_dependency_run && !statusDisplay.isActive && onTriggerScan && (
              <>
                <label
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] px-2.5 py-1.5 text-[11px] text-[var(--text-body)] cursor-pointer select-none"
                  title="Bypass the 24h local OSV cache and query upstream OSV directly for this scan"
                >
                  <input
                    type="checkbox"
                    checked={forceRefreshCache}
                    onChange={(e) => setForceRefreshCache(e.target.checked)}
                    className="h-3.5 w-3.5 accent-[var(--text-primary)] cursor-pointer"
                  />
                  <span>Force Refresh OSV Cache</span>
                </label>

                <Button
                  variant={isNotScanned || statusDisplay.isRetry ? "primary" : "secondary"}
                  size="sm"
                  onClick={handleTriggerScanClick}
                  disabled={isScanTriggering || isDepJobActive}
                >
                  {isScanTriggering ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <ShieldAlert className="h-3.5 w-3.5" />
                  )}
                  {isNotScanned
                    ? "Scan Vulnerabilities"
                    : statusDisplay.isRetry
                    ? "Retry Scan"
                    : "Re-scan Vulnerabilities"}
                </Button>
              </>
            )}

            {isVulnJobActive && onCancelJob && (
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
                Cancel Scan
              </Button>
            )}

            <Button
              variant="secondary"
              size="sm"
              onClick={() => setReloadNonce((n) => n + 1)}
              disabled={summaryLoading || findingsLoading}
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${summaryLoading || findingsLoading ? "animate-spin" : ""}`}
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

        {/* Active Job Progress Banner */}
        {(isVulnJobActive || isScanTriggering || isDepJobActive || isDependencyTriggering) && (
          <div className="px-4 py-2.5 border-b border-[var(--border-divider)] bg-[var(--bg-recessed)] flex flex-wrap items-center justify-between gap-2 text-[12px]">
            <div className="flex items-center gap-2 text-[var(--text-body)]">
              <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--text-primary)] shrink-0" />
              <span className="font-medium text-[var(--text-strong)]">
                {isDepJobActive || isDependencyTriggering
                  ? "Analyzing repository dependencies..."
                  : statusDisplay.progressText || "Vulnerability scan in progress..."}
              </span>
              {activeJob && activeJob.attempt_count > 1 && (
                <span className="text-[11px] text-[var(--text-muted)]">
                  (Attempt {activeJob.attempt_count})
                </span>
              )}
            </div>
            <span className="text-[11px] text-[var(--text-muted)]">
              Results refresh automatically upon completion.
            </span>
          </div>
        )}

        {/* Snapshot Conflict Banner */}
        {snapshotConflict && (
          <div className="px-4 py-3 border-b border-[var(--border-divider)] bg-[#F59E0B]/10 flex flex-wrap items-center justify-between gap-3 text-[12px]">
            <div className="flex items-center gap-2 text-[var(--text-body)]">
              <AlertTriangle className="h-4 w-4 text-[#F59E0B] shrink-0" />
              <span>{snapshotConflict}</span>
            </div>
            <Button variant="secondary" size="sm" onClick={handleReloadLatestSnapshot}>
              <RotateCw className="h-3.5 w-3.5" />
              Reload Latest Snapshot
            </Button>
          </div>
        )}

        {/* Warnings / Errors */}
        {summary?.scan_status === "completed_with_warnings" && (
          <div className="px-4 py-3 border-b border-[var(--border-divider)] bg-[#F59E0B]/10 flex items-start gap-2.5 text-[12px] text-[var(--text-body)]">
            <AlertTriangle className="h-4 w-4 text-[#F59E0B] shrink-0 mt-0.5" />
            <div>
              <span className="font-medium text-[var(--text-strong)]">
                Scan completed with OSV batch warnings:{" "}
              </span>
              <span>
                {summary.latest_scan?.error_message ||
                  summary.warnings?.[0] ||
                  "Some OSV queries could not be completed. Confirmed findings are shown below; you may retry the scan."}
              </span>
            </div>
          </div>
        )}

        {(summary?.scan_status === "failed" || summary?.scan_status === "cancelled") && (
          <div className="px-4 py-3 border-b border-[var(--border-divider)] bg-[#EF4444]/10 flex flex-wrap items-center justify-between gap-3 text-[12px] text-[var(--text-body)]">
            <div className="flex items-start gap-2">
              <AlertTriangle className="h-4 w-4 text-[#EF4444] shrink-0 mt-0.5" />
              <div>
                <span className="font-medium text-[var(--text-strong)]">
                  {summary.scan_status === "failed"
                    ? "Latest scan failed: "
                    : "Latest scan cancelled: "}
                </span>
                <span>{statusDisplay.errorText || "Retry scan when ready."}</span>
              </div>
            </div>
            {summary.has_dependency_run && onTriggerScan && (
              <Button variant="secondary" size="sm" onClick={handleTriggerScanClick}>
                <RotateCw className="h-3.5 w-3.5" />
                Retry Scan
              </Button>
            )}
          </div>
        )}

        {/* Loading Skeleton */}
        {summaryLoading && !summary ? (
          <div className="p-5 space-y-4">
            <div className="grid grid-cols-2 lg:grid-cols-6 gap-3">
              {Array.from({ length: 6 }).map((_, idx) => (
                <Skeleton key={idx} className="h-20 rounded-xl" />
              ))}
            </div>
            <Skeleton className="h-10 rounded-lg" />
            <Skeleton className="h-64 rounded-xl" />
          </div>
        ) : summaryError ? (
          <div className="p-8">
            <EmptyState
              icon={<AlertTriangle className="h-5 w-5" />}
              title="Unable to Load Vulnerability Summary"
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
              icon={<Shield className="h-5 w-5" />}
              title="No Indexed Source Snapshot Yet"
              description="Synchronize this repository's source files first before analyzing dependencies or scanning for vulnerabilities."
              action={
                <div className="flex flex-wrap items-center justify-center gap-2">
                  {onTriggerSync && (
                    <Button variant="primary" size="sm" onClick={onTriggerSync}>
                      Sync Repository
                    </Button>
                  )}
                  {onSwitchTab && (
                    <Button variant="secondary" size="sm" onClick={() => onSwitchTab("files")}>
                      Open File Intelligence
                    </Button>
                  )}
                </div>
              }
            />
          </div>
        ) : !summary.has_dependency_run ? (
          <div className="p-8">
            <EmptyState
              icon={<Package className="h-5 w-5" />}
              title="Dependency Analysis Required"
              description="Analyze manifests and lockfiles in this snapshot before running an OSV vulnerability scan."
              action={
                <div className="flex flex-wrap items-center justify-center gap-2">
                  {onTriggerDependencyAnalysis && (
                    <Button
                      variant="primary"
                      size="sm"
                      onClick={onTriggerDependencyAnalysis}
                      disabled={isDependencyTriggering || isDepJobActive}
                    >
                      {isDependencyTriggering || isDepJobActive ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Package className="h-3.5 w-3.5" />
                      )}
                      {isDepJobActive ? "Analyzing Dependencies..." : "Analyze Dependencies"}
                    </Button>
                  )}
                  {onSwitchTab && (
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => onSwitchTab("dependencies")}
                    >
                      Open Dependencies Tab
                    </Button>
                  )}
                </div>
              }
            />
          </div>
        ) : (
          <div className="p-4 sm:p-5 space-y-5">
            {/* Security Overview KPI Strip */}
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
              <div className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3.5">
                <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                  Deps Evaluated
                </div>
                <div className="mt-1.5 text-[20px] font-semibold text-[var(--text-strong)]">
                  {summary.eligible_exact_dependencies_count}
                </div>
                <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                  {summary.skipped_dependencies_count > 0
                    ? `${summary.skipped_dependencies_count} unpinned skipped`
                    : "All pinned evaluated"}
                </div>
              </div>

              <div className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3.5">
                <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                  Total Findings
                </div>
                <div className="mt-1.5 text-[20px] font-semibold text-[var(--text-strong)]">
                  {isNotScanned ? "—" : summary.total_findings_count}
                </div>
                <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                  {isNotScanned
                    ? "Not scanned yet"
                    : `${summary.scanned_package_versions_count} packages queried`}
                </div>
              </div>

              <div className="rounded-xl border border-[#EF4444]/30 bg-[#EF4444]/[0.06] p-3.5">
                <div className="text-[11px] font-medium uppercase tracking-wider text-[#EF4444]">
                  Critical
                </div>
                <div className="mt-1.5 text-[20px] font-semibold text-[#EF4444]">
                  {isNotScanned ? "—" : summary.severity_counts.critical}
                </div>
                <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">CVSS 9.0–10.0</div>
              </div>

              <div className="rounded-xl border border-[#F97316]/30 bg-[#F97316]/[0.06] p-3.5">
                <div className="text-[11px] font-medium uppercase tracking-wider text-[#F97316]">
                  High
                </div>
                <div className="mt-1.5 text-[20px] font-semibold text-[#F97316]">
                  {isNotScanned ? "—" : summary.severity_counts.high}
                </div>
                <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">CVSS 7.0–8.9</div>
              </div>

              <div className="rounded-xl border border-[#F59E0B]/30 bg-[#F59E0B]/[0.06] p-3.5">
                <div className="text-[11px] font-medium uppercase tracking-wider text-[#F59E0B]">
                  Medium
                </div>
                <div className="mt-1.5 text-[20px] font-semibold text-[#F59E0B]">
                  {isNotScanned ? "—" : summary.severity_counts.medium}
                </div>
                <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">CVSS 4.0–6.9</div>
              </div>

              <div className="rounded-xl border border-[#10B981]/30 bg-[#10B981]/[0.06] p-3.5">
                <div className="text-[11px] font-medium uppercase tracking-wider text-[#10B981]">
                  Low
                </div>
                <div className="mt-1.5 text-[20px] font-semibold text-[#10B981]">
                  {isNotScanned ? "—" : summary.severity_counts.low}
                </div>
                <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                  {summary.severity_counts.unknown > 0
                    ? `+ ${summary.severity_counts.unknown} unknown`
                    : "CVSS 0.1–3.9"}
                </div>
              </div>
            </div>

            {/* Scan Timing & Skipped Unresolved Breakdown */}
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] px-3.5 py-2.5 text-[12px]">
              <div className="flex flex-wrap items-center gap-3 text-[var(--text-body)]">
                <span className="inline-flex items-center gap-1.5">
                  <Clock className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                  <span>
                    Last successful scan:{" "}
                    <span className="font-medium text-[var(--text-strong)]">
                      {summary.scan_completed_at
                        ? formatRelativeTime(summary.scan_completed_at)
                        : "Not yet performed"}
                    </span>
                  </span>
                </span>
                {summary.skipped_dependencies_count > 0 && (
                  <span className="inline-flex items-center gap-1.5 text-[var(--text-muted)]">
                    <Info className="h-3.5 w-3.5 shrink-0" />
                    <span>
                      Skipped {summary.skipped_dependencies_count} unpinned dependencies
                      {skipEntries.length > 0
                        ? ` (${skipEntries
                            .map(([k, v]) => `${formatSkipReasonLabel(k)}: ${v}`)
                            .join(", ")})`
                        : ""}
                    </span>
                  </span>
                )}
              </div>
              {summary.total_dependencies_count > 0 && (
                <span className="text-[11px] text-[var(--text-muted)] font-mono">
                  Snapshot deps: {summary.total_dependencies_count}
                </span>
              )}
            </div>

            {/* Not Scanned Yet State */}
            {isNotScanned ? (
              <div className="rounded-xl border border-dashed border-[var(--border-default)] bg-[var(--bg-recessed)] p-6">
                <EmptyState
                  icon={<Shield className="h-5 w-5" />}
                  title="Vulnerability Scan Not Performed"
                  description="This repository snapshot has resolved dependencies ready to evaluate against Google OSV advisories. Click Scan Vulnerabilities to start a manual scan."
                  action={
                    onTriggerScan ? (
                      <Button
                        variant="primary"
                        size="sm"
                        onClick={handleTriggerScanClick}
                        disabled={isScanTriggering || isVulnJobActive}
                      >
                        {isScanTriggering || isVulnJobActive ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <ShieldAlert className="h-3.5 w-3.5" />
                        )}
                        Scan Vulnerabilities
                      </Button>
                    ) : undefined
                  }
                />
              </div>
            ) : (
              <>
                {/* Filters & Sort Controls */}
                <div className="flex flex-col xl:flex-row xl:items-center gap-2.5">
                  <div className="flex flex-wrap items-center gap-2 flex-1">
                    <Dropdown
                      size="sm"
                      options={SEVERITY_OPTIONS}
                      value={severityFilter}
                      onChange={(val) => {
                        setSeverityFilter(val);
                        setOffset(0);
                      }}
                      className="w-full sm:w-40"
                    />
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

                    <div className="relative flex-1 min-w-[160px]">
                      <Search className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-[var(--text-muted)]" />
                      <input
                        type="text"
                        value={packageInput}
                        onChange={(e) => setPackageInput(e.target.value)}
                        placeholder="Filter by package name..."
                        className="h-8 w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-card)] pl-8 pr-3 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--border-active)] focus:outline-none"
                      />
                    </div>

                    <div className="relative flex-1 min-w-[160px]">
                      <Search className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-[var(--text-muted)]" />
                      <input
                        type="text"
                        value={advisoryInput}
                        onChange={(e) => setAdvisoryInput(e.target.value)}
                        placeholder="Search CVE / GHSA / OSV ID..."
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
                        setSortBy(val as GitHubVulnerabilitySortBy);
                        setOffset(0);
                      }}
                      className="w-44"
                    />
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => {
                        setSortOrder((prev) => (prev === "desc" ? "asc" : "desc"));
                        setOffset(0);
                      }}
                      aria-label={`Sort direction: ${sortOrder}`}
                      title={`Currently sorted ${sortOrder === "desc" ? "descending" : "ascending"}`}
                    >
                      <ArrowDownUp className="h-3.5 w-3.5" />
                      {sortOrder === "desc" ? "Desc" : "Asc"}
                    </Button>
                    {hasActiveFilters && (
                      <Button variant="ghost" size="sm" onClick={handleResetFilters}>
                        Reset
                      </Button>
                    )}
                  </div>
                </div>

                {/* Findings List / Table */}
                {findingsLoading ? (
                  <div className="space-y-2">
                    {Array.from({ length: 5 }).map((_, idx) => (
                      <Skeleton key={idx} className="h-14 rounded-lg" />
                    ))}
                  </div>
                ) : findingsError ? (
                  <div className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-6">
                    <EmptyState
                      icon={<AlertTriangle className="h-5 w-5" />}
                      title="Failed to Load Findings"
                      description={findingsError.message}
                      action={
                        <Button
                          variant="secondary"
                          size="sm"
                          onClick={() => setReloadNonce((n) => n + 1)}
                        >
                          <RefreshCw className="h-3.5 w-3.5" />
                          Retry
                        </Button>
                      }
                    />
                  </div>
                ) : findings.length === 0 ? (
                  hasActiveFilters ? (
                    <div className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-8">
                      <EmptyState
                        icon={<Search className="h-5 w-5" />}
                        title="No Matching Vulnerability Findings"
                        description="No findings in this scan match your current severity, ecosystem, package, or advisory ID filters."
                        action={
                          <Button variant="secondary" size="sm" onClick={handleResetFilters}>
                            Reset Filters
                          </Button>
                        }
                      />
                    </div>
                  ) : (
                    <div className="rounded-xl border border-[#10B981]/30 bg-[#10B981]/[0.05] p-6">
                      <EmptyState
                        icon={<ShieldCheck className="h-5 w-5 text-[#10B981]" />}
                        title="No Known Vulnerabilities Found"
                        description={`All ${summary.eligible_exact_dependencies_count} resolved dependencies passed OSV advisory evaluation without known vulnerabilities.${
                          summary.skipped_dependencies_count > 0
                            ? ` (${summary.skipped_dependencies_count} unpinned dependencies could not be evaluated.)`
                            : ""
                        }`}
                      />
                    </div>
                  )
                ) : (
                  <>
                    {/* Desktop Table */}
                    <div className="hidden md:block rounded-xl border border-[var(--border-divider)] overflow-hidden">
                      <div className="overflow-x-auto">
                        <table className="w-full text-left border-collapse">
                          <thead>
                            <tr className="border-b border-[var(--border-divider)] bg-[var(--bg-recessed)] text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                              <th className="py-2.5 px-3.5">Package</th>
                              <th className="py-2.5 px-3">Ecosystem</th>
                              <th className="py-2.5 px-3">Resolved Version</th>
                              <th className="py-2.5 px-3">Vulnerability ID</th>
                              <th className="py-2.5 px-3">Severity</th>
                              <th className="py-2.5 px-3">CVSS</th>
                              <th className="py-2.5 px-3">Fixed Version</th>
                              <th className="py-2.5 px-3.5">Published</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[var(--border-divider)] text-[12px]">
                            {findings.map((finding) => {
                              const primaryAlias =
                                finding.cve_ids[0] ||
                                finding.aliases.find((a) => a.startsWith("CVE-")) ||
                                finding.aliases[0];
                              const primaryFixed = finding.fixed_versions[0];
                              const extraFixed =
                                finding.fixed_versions.length > 1
                                  ? finding.fixed_versions.length - 1
                                  : 0;
                              return (
                                <tr
                                  key={finding.id}
                                  onClick={() => setSelectedFinding(finding)}
                                  className="cursor-pointer transition-colors hover:bg-[var(--bg-hover)]"
                                >
                                  <td className="py-2.5 px-3.5 align-top">
                                    <div className="font-mono font-medium text-[var(--text-strong)]">
                                      {finding.package_name}
                                    </div>
                                    <div className="mt-0.5 text-[11px] text-[var(--text-muted)] capitalize">
                                      {finding.dependency_depth || "unknown"} ·{" "}
                                      {finding.dependency_scope || "runtime"}
                                    </div>
                                  </td>
                                  <td className="py-2.5 px-3 align-top text-[var(--text-body)] whitespace-nowrap">
                                    {getEcosystemDisplayLabel(finding.ecosystem)}
                                  </td>
                                  <td className="py-2.5 px-3 align-top">
                                    <div className="font-mono text-[var(--text-primary)] whitespace-nowrap">
                                      {finding.resolved_version}
                                    </div>
                                    {finding.version_source && (
                                      <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                                        {finding.version_source}
                                      </div>
                                    )}
                                  </td>
                                  <td className="py-2.5 px-3 align-top">
                                    <div className="font-mono font-medium text-[var(--text-primary)] whitespace-nowrap">
                                      {finding.osv_id}
                                    </div>
                                    {primaryAlias && (
                                      <div className="mt-0.5 text-[11px] font-mono text-[var(--text-muted)]">
                                        {primaryAlias}
                                      </div>
                                    )}
                                  </td>
                                  <td className="py-2.5 px-3 align-top whitespace-nowrap">
                                    <span
                                      className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[11px] font-medium uppercase ${getSeverityBadgeClasses(
                                        finding.severity
                                      )}`}
                                    >
                                      {getSeverityLabel(finding.severity)}
                                    </span>
                                  </td>
                                  <td className="py-2.5 px-3 align-top font-mono text-[var(--text-body)] whitespace-nowrap">
                                    {formatCvssScoreLabel(finding.cvss_score)}
                                  </td>
                                  <td className="py-2.5 px-3 align-top font-mono whitespace-nowrap">
                                    {primaryFixed ? (
                                      <span className="text-[#10B981]">
                                        {primaryFixed}
                                        {extraFixed > 0 ? ` (+${extraFixed})` : ""}
                                      </span>
                                    ) : (
                                      <span className="text-[var(--text-muted)] font-sans">
                                        Not supplied
                                      </span>
                                    )}
                                  </td>
                                  <td className="py-2.5 px-3.5 align-top text-[var(--text-muted)] whitespace-nowrap">
                                    {finding.published_at
                                      ? finding.published_at.slice(0, 10)
                                      : "Not supplied"}
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    </div>

                    {/* Mobile Stacked Finding Cards */}
                    <div className="md:hidden space-y-2.5">
                      {findings.map((finding) => {
                        const primaryAlias =
                          finding.cve_ids[0] ||
                          finding.aliases.find((a) => a.startsWith("CVE-")) ||
                          finding.aliases[0];
                        return (
                          <button
                            key={finding.id}
                            type="button"
                            onClick={() => setSelectedFinding(finding)}
                            className="w-full text-left rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3.5 space-y-2 transition-colors hover:border-[var(--border-hover)]"
                          >
                            <div className="flex items-start justify-between gap-2">
                              <div className="min-w-0">
                                <div className="font-mono text-[13px] font-medium text-[var(--text-strong)] break-all">
                                  {finding.package_name}@{finding.resolved_version}
                                </div>
                                <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                                  {getEcosystemDisplayLabel(finding.ecosystem)} ·{" "}
                                  {finding.dependency_depth || "unknown"}
                                </div>
                              </div>
                              <span
                                className={`inline-flex shrink-0 items-center rounded border px-1.5 py-0.5 text-[10px] font-medium uppercase ${getSeverityBadgeClasses(
                                  finding.severity
                                )}`}
                              >
                                {getSeverityLabel(finding.severity)}
                              </span>
                            </div>

                            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                              <span className="font-mono text-[var(--text-primary)]">
                                {finding.osv_id}
                                {primaryAlias ? ` · ${primaryAlias}` : ""}
                              </span>
                              <span className="font-mono text-[var(--text-muted)]">
                                CVSS: {formatCvssScoreLabel(finding.cvss_score)}
                              </span>
                            </div>

                            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--text-muted)]">
                              <span>
                                Fixed:{" "}
                                <span
                                  className={
                                    finding.fixed_versions.length > 0
                                      ? "font-mono text-[#10B981]"
                                      : ""
                                  }
                                >
                                  {finding.fixed_versions[0] || "Not supplied"}
                                </span>
                              </span>
                              <span>
                                {finding.published_at
                                  ? finding.published_at.slice(0, 10)
                                  : "Date n/a"}
                              </span>
                            </div>
                          </button>
                        );
                      })}
                    </div>

                    {/* Pagination Footer */}
                    <div className="flex flex-wrap items-center justify-between gap-3 pt-1 text-[12px] text-[var(--text-muted)]">
                      <div>
                        Showing <span className="text-[var(--text-primary)]">{offset + 1}</span>–
                        <span className="text-[var(--text-primary)]">
                          {Math.min(offset + findings.length, totalFindings)}
                        </span>{" "}
                        of <span className="text-[var(--text-primary)]">{totalFindings}</span>{" "}
                        findings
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
                          disabled={offset + findings.length >= totalFindings}
                        >
                          Next
                          <ChevronRight className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    </div>
                  </>
                )}
              </>
            )}
          </div>
        )}
      </Card>

      <GitHubVulnerabilityDetailModal
        open={selectedFinding !== null}
        finding={selectedFinding}
        repositoryFullName={repository.full_name}
        onClose={() => setSelectedFinding(null)}
      />
    </>
  );
}
