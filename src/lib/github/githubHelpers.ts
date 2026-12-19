import { ApiError } from "@/lib/api/client";
import type {
  ApiGitHubFileClassificationSummary,
  ApiGitHubRepository,
  ApiGitHubRepositoryFileItem,
  ApiGitHubRepositorySyncStatusResponse,
  ApiGitHubSyncJobResponse,
  ApiGitHubVulnerabilitySummaryResponse,
} from "@/lib/api/types";

export interface GitHubCallbackBannerResult {
  status: "connected" | "error" | null;
  reason: string | null;
  message: string | null;
}

const CALLBACK_REASON_MESSAGES: Record<string, string> = {
  access_denied: "GitHub authorization was cancelled before granting access.",
  invalid_or_expired_state:
    "The GitHub authorization session expired or was already used. Please try connecting again.",
  invalid_state:
    "Invalid GitHub authorization state. Please initiate the connection again from RAIHA.",
  missing_state: "Missing authorization state parameter from GitHub callback.",
  missing_code: "GitHub did not return an authorization code.",
  github_oauth_exchange_failed:
    "GitHub rejected or failed the authorization code exchange. Please try again.",
};

export function parseGitHubOAuthCallbackParams(params: {
  get(name: string): string | null;
}): GitHubCallbackBannerResult {
  const rawStatus = params.get("github_status");
  if (rawStatus === "connected") {
    return {
      status: "connected",
      reason: null,
      message: "GitHub account connected with read-only App permissions.",
    };
  }
  if (rawStatus === "error") {
    const rawReason = (params.get("reason") || "oauth_failed").trim().toLowerCase();
    const message =
      CALLBACK_REASON_MESSAGES[rawReason] ||
      "Unable to complete GitHub authorization. Please try connecting again.";
    return {
      status: "error",
      reason: rawReason,
      message,
    };
  }
  return { status: null, reason: null, message: null };
}

export function formatGitHubPermissions(
  permissions: Record<string, unknown> | null | undefined
): string[] {
  if (!permissions) return [];
  const labels: string[] = [];
  if (permissions.metadata) {
    labels.push(`Metadata: ${formatAccessLevel(permissions.metadata)}`);
  }
  if (permissions.contents) {
    labels.push(`Contents: ${formatAccessLevel(permissions.contents)}`);
  }
  for (const [key, val] of Object.entries(permissions)) {
    if (key === "metadata" || key === "contents" || key === "installation_count") {
      continue;
    }
    if (typeof val === "string" && val.trim()) {
      const title = key.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
      labels.push(`${title}: ${formatAccessLevel(val)}`);
    }
  }
  return labels;
}

function formatAccessLevel(level: unknown): string {
  const s = String(level || "").toLowerCase();
  if (s === "read") return "Read-only";
  if (s === "write") return "Read & Write";
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : "Configured";
}

export function filterRegisteredRepositories(
  repositories: ApiGitHubRepository[],
  searchQuery: string,
  visibilityFilter: "all" | "private" | "public"
): ApiGitHubRepository[] {
  const needle = searchQuery.trim().toLowerCase();
  return repositories.filter((repo) => {
    if (visibilityFilter === "private" && !repo.is_private) return false;
    if (visibilityFilter === "public" && repo.is_private) return false;
    if (!needle) return true;
    return (
      repo.full_name.toLowerCase().includes(needle) ||
      (repo.description || "").toLowerCase().includes(needle) ||
      (repo.primary_language || "").toLowerCase().includes(needle)
    );
  });
}

export function isSafeGitHubHtmlUrl(url: string | null | undefined): boolean {
  if (!url) return false;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" && parsed.hostname === "github.com";
  } catch {
    return false;
  }
}

export type GitHubFileErrorKind =
  | "snapshot_changed"
  | "rate_limited"
  | "unsupported_encoding"
  | "content_unavailable"
  | "file_unavailable"
  | "invalid_path"
  | "not_found"
  | "network"
  | "server";

export interface ParsedGitHubFileError {
  kind: GitHubFileErrorKind;
  message: string;
  retryAfterSeconds: number | null;
  activeSyncId: string | null;
}

export function parseGitHubFileApiError(err: unknown): ParsedGitHubFileError {
  if (!(err instanceof ApiError)) {
    return {
      kind: "server",
      message: "Unexpected error while loading repository file data.",
      retryAfterSeconds: null,
      activeSyncId: null,
    };
  }

  const detail = err.message || "";
  const code = err.code || "";

  if (err.status === 0 || code === "NETWORK_ERROR") {
    return {
      kind: "network",
      message: detail || "Unable to reach RAIHA backend service.",
      retryAfterSeconds: null,
      activeSyncId: null,
    };
  }

  if (
    err.status === 409 &&
    (code === "GITHUB_SNAPSHOT_CHANGED" || detail.includes("GITHUB_SNAPSHOT_CHANGED"))
  ) {
    const activeMatch = detail.match(/active_sync_id=([0-9a-f-]{36})/i);
    return {
      kind: "snapshot_changed",
      message:
        "This repository snapshot was updated during your session. Reload the latest snapshot to continue.",
      retryAfterSeconds: null,
      activeSyncId: err.activeSyncId || activeMatch?.[1] || null,
    };
  }

  if (err.status === 429) {
    const retrySec = err.retryAfterSeconds;
    return {
      kind: "rate_limited",
      message: retrySec
        ? `File content rate limit reached. Try again in ${retrySec} second${retrySec === 1 ? "" : "s"}.`
        : "File content rate limit reached. Please wait briefly and try again.",
      retryAfterSeconds: retrySec,
      activeSyncId: null,
    };
  }

  if (
    err.status === 415 ||
    code === "GITHUB_UNSUPPORTED_ENCODING" ||
    detail.includes("GITHUB_UNSUPPORTED_ENCODING")
  ) {
    return {
      kind: "unsupported_encoding",
      message: "This file does not use supported UTF-8 text encoding.",
      retryAfterSeconds: null,
      activeSyncId: null,
    };
  }

  if (
    err.status === 422 &&
    (code === "GITHUB_INVALID_PATH" || detail.includes("GITHUB_INVALID_PATH"))
  ) {
    return {
      kind: "invalid_path",
      message: "The requested repository directory path is not valid.",
      retryAfterSeconds: null,
      activeSyncId: null,
    };
  }

  if (
    err.status === 422 ||
    code === "GITHUB_FILE_CONTENT_UNAVAILABLE" ||
    detail.includes("GITHUB_FILE_CONTENT_UNAVAILABLE")
  ) {
    return {
      kind: "file_unavailable",
      message:
        "Sanitized text content is unavailable for this entry (binary, symlink, submodule, quarantined, or skipped).",
      retryAfterSeconds: null,
      activeSyncId: null,
    };
  }

  if (
    err.status === 409 &&
    (code === "GITHUB_CONTENT_UNAVAILABLE" || detail.includes("GITHUB_CONTENT_UNAVAILABLE"))
  ) {
    return {
      kind: "content_unavailable",
      message:
        "Stored sanitized file content is unavailable or failed integrity verification.",
      retryAfterSeconds: null,
      activeSyncId: null,
    };
  }

  if (err.status === 404) {
    return {
      kind: "not_found",
      message: "Requested repository file was not found in the active snapshot.",
      retryAfterSeconds: null,
      activeSyncId: null,
    };
  }

  return {
    kind: "server",
    message: detail || "Unable to complete repository file request.",
    retryAfterSeconds: null,
    activeSyncId: null,
  };
}

export function getBreadcrumbSegments(
  dirPath: string
): Array<{ label: string; path: string }> {
  if (!dirPath) return [];
  const parts = dirPath.split("/").filter(Boolean);
  const crumbs: Array<{ label: string; path: string }> = [];
  for (let i = 0; i < parts.length; i++) {
    crumbs.push({
      label: parts[i],
      path: parts.slice(0, i + 1).join("/"),
    });
  }
  return crumbs;
}

export function isLikelyContentReadableFile(
  item: Pick<
    ApiGitHubRepositoryFileItem,
    "retrieval_status" | "redaction_status" | "is_binary" | "is_symlink" | "is_submodule"
  >
): boolean {
  return (
    item.retrieval_status === "retrieved" &&
    (item.redaction_status === "clean" || item.redaction_status === "redacted") &&
    !item.is_binary &&
    !item.is_symlink &&
    !item.is_submodule
  );
}

export function getClassificationRoleTags(
  cls: ApiGitHubFileClassificationSummary | null | undefined
): string[] {
  if (!cls) return [];
  const tags: string[] = [];
  if (cls.is_test) tags.push("Test");
  if (cls.is_config) tags.push("Config");
  if (cls.is_infrastructure) tags.push("Infrastructure");
  if (cls.is_documentation) tags.push("Docs");
  if (cls.is_build) tags.push("Build");
  if (cls.is_manifest) tags.push("Manifest");
  if (cls.is_generated) tags.push("Generated");
  return tags;
}

export function getFileBaseName(path: string): string {
  const idx = path.lastIndexOf("/");
  return idx >= 0 ? path.slice(idx + 1) : path;
}

export type GitHubSyncBadgeTone = "success" | "info" | "warning" | "error" | "neutral";

export interface GitHubSyncStatusDisplay {
  label: string;
  tone: GitHubSyncBadgeTone;
  isActive: boolean;
  canSync: boolean;
  isRetry: boolean;
  progressText: string | null;
  errorText: string | null;
  summaryText: string | null;
}

const SYNC_PHASE_LABELS: Record<string, string> = {
  queued: "Queued",
  claiming: "Discovering",
  discovering: "Discovering",
  fetching_metadata: "Discovering",
  resolving_branch: "Discovering",
  walking_tree: "Discovering",
  walking_tree_bfs: "Discovering",
  retrieving: "Retrieving",
  retrieving_sources: "Retrieving",
  scanning_and_redacting: "Scanning and redacting",
  retrieving_and_redacting: "Scanning and redacting",
  verifying: "Verifying",
  finalizing: "Finalizing",
  sources_retrieved: "Finalizing",
  classifying_files: "Finalizing",
  discovering_dependencies: "Discovering dependencies",
  parsing_dependencies: "Parsing dependencies",
  persisting_dependencies: "Saving dependencies",
  evaluating_dependencies: "Evaluating dependencies",
  querying_osv: "Querying OSV advisories",
  persisting_findings: "Saving findings",
  retrying: "Retrying",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
};

const SYNC_ERROR_CODE_LABELS: Record<string, string> = {
  GITHUB_RECONNECT_REQUIRED: "GitHub authorization expired or was revoked. Reconnect GitHub to sync.",
  GITHUB_NOT_CONNECTED: "Connect your GitHub account before syncing.",
  GITHUB_FORBIDDEN: "GitHub App lacks permission to read this repository.",
  GITHUB_NOT_FOUND: "Repository or target branch was not found on GitHub.",
  GITHUB_RATE_LIMITED: "GitHub API rate limit reached. Retry after a brief wait.",
  GITHUB_REPOSITORY_NOT_ACCESSIBLE: "Repository is marked inaccessible. Refresh GitHub connection.",
  GITHUB_CLASSIFICATION_FAILED: "Source classification failed; retry synchronization.",
  GITHUB_SYNC_UNEXPECTED_ERROR: "Synchronization encountered an unexpected backend error.",
  GIT_TREE_TRUNCATED: "Repository tree exceeded size or entry limits; full synchronization requires complete tree discovery.",
  RETRIEVAL_BUDGET_REACHED: "Synchronization hit bounded retrieval limits before covering every eligible file.",
  RETRIEVAL_BUDGET_EXCEEDED: "Synchronization hit bounded retrieval limits before covering every eligible file.",
  INVALID_GIT_PATH: "Repository contains invalid or unsafe Git paths and failed validation.",
  UNSUPPORTED_ENCODING: "One or more source files use an unsupported or corrupt text encoding.",
  SECRET_REDACTION_FAILED: "One or more files failed secret redaction verification and were quarantined; snapshot activation aborted.",
  GITHUB_SYNC_RETRIEVAL_INCOMPLETE: "One or more repository files could not be retrieved or verified.",
  GITHUB_DEPENDENCY_REQUIRES_SOURCES: "Repository requires an active classified source snapshot before dependency analysis can run.",
  GITHUB_DEPENDENCIES_ALREADY_ANALYZED: "Dependencies are already analyzed for the current snapshot.",
  GITHUB_VULN_REQUIRES_DEPENDENCIES: "Repository requires completed dependency analysis before vulnerability scanning can run.",
  GITHUB_VULN_ALREADY_SCANNED: "This dependency snapshot already has a completed vulnerability scan.",
  OSV_UPSTREAM_ERROR: "OSV advisory service returned an upstream error. Retry the scan shortly.",
  OSV_RATE_LIMITED: "OSV API rate limit reached. Retry after a brief wait.",
  OSV_UNAVAILABLE: "OSV advisory service is temporarily unavailable.",
  OSV_TIMEOUT: "OSV advisory request timed out before completing.",
};

export function isGitHubSyncJobActiveStatus(status: string | null | undefined): boolean {
  return status === "queued" || status === "processing";
}

export function isGitHubRepoSyncActive(
  repo: Pick<ApiGitHubRepository, "sync_status">,
  statusDetail?: Pick<ApiGitHubRepositorySyncStatusResponse, "sync_status" | "active_job"> | null
): boolean {
  if (statusDetail?.active_job && isGitHubSyncJobActiveStatus(statusDetail.active_job.status)) {
    return true;
  }
  const effectiveStatus = statusDetail?.sync_status ?? repo.sync_status;
  return (
    effectiveStatus === "queued" ||
    effectiveStatus === "synchronizing" ||
    effectiveStatus === "retrying"
  );
}

export function formatGitHubSyncPhaseLabel(phase: string | null | undefined): string {
  if (!phase) return "Discovering";
  return SYNC_PHASE_LABELS[phase] || phase.replace(/_/g, " ");
}

function formatSyncProgress(job: ApiGitHubSyncJobResponse | null | undefined): string | null {
  if (!job) return null;
  const phaseLabel = formatGitHubSyncPhaseLabel(job.progress_phase);
  if (job.progress_total > 0) {
    return `${phaseLabel} (${job.progress_completed}/${job.progress_total})`;
  }
  return phaseLabel;
}

function getNumericSummaryField(
  summary: Record<string, unknown> | undefined,
  key: string
): number | null {
  if (!summary) return null;
  const value = summary[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function formatReasonCounts(
  summary: Record<string, unknown> | undefined,
  key: "failure_reason_counts" | "quarantine_reason_counts"
): string | null {
  const raw = summary?.[key];
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const entries = Object.entries(raw as Record<string, unknown>)
    .filter(([, count]) => typeof count === "number" && count > 0)
    .map(([code, count]) => `${code}: ${count}`);
  return entries.length > 0 ? entries.join(", ") : null;
}

function buildSyncSummaryText(
  summary: Record<string, unknown> | undefined,
  { isActive = false }: { isActive?: boolean } = {}
): string | null {
  if (!summary) return null;
  const discovered =
    getNumericSummaryField(summary, "files_discovered") ??
    getNumericSummaryField(summary, "blobs_discovered");
  const retrieved = getNumericSummaryField(summary, "files_retrieved");
  const clean = getNumericSummaryField(summary, "files_clean");
  const redacted = getNumericSummaryField(summary, "files_redacted");
  const binaryAssets = getNumericSummaryField(summary, "binary_assets_processed");
  const retrying = getNumericSummaryField(summary, "files_retrying");
  const remaining = getNumericSummaryField(summary, "files_remaining");
  const skipped = getNumericSummaryField(summary, "files_skipped");
  const failed = getNumericSummaryField(summary, "files_failed");
  const quarantined = getNumericSummaryField(summary, "files_quarantined");

  if (discovered === null && retrieved === null && remaining === null) return null;

  const parts: string[] = [];
  if (retrieved !== null && discovered !== null) {
    parts.push(`${retrieved}/${discovered} retrieved`);
  } else if (retrieved !== null) {
    parts.push(`${retrieved} retrieved`);
  } else if (discovered !== null) {
    parts.push(`${discovered} discovered`);
  }

  if (clean !== null && clean > 0) {
    parts.push(`${clean} clean`);
  }
  if (redacted !== null && redacted > 0) {
    parts.push(`${redacted} redacted`);
  }
  if (binaryAssets !== null && binaryAssets > 0) {
    parts.push(`${binaryAssets} binary`);
  }
  if (retrying !== null && retrying > 0) {
    parts.push(`${retrying} retrying`);
  }
  if (isActive && remaining !== null && remaining > 0) {
    parts.push(`${remaining} remaining`);
  }
  if (failed !== null && failed > 0) {
    parts.push(`${failed} failed`);
  }
  if (quarantined !== null && quarantined > 0) {
    parts.push(`${quarantined} quarantined`);
  }
  if (skipped !== null && skipped > 0) {
    parts.push(`${skipped} policy skipped`);
  }
  return parts.join(" · ");
}

export function formatGitHubSyncStatusDisplay(
  repo: Pick<
    ApiGitHubRepository,
    "is_accessible" | "sync_status" | "intelligence_level" | "last_sync_error_code"
  >,
  statusDetail?: ApiGitHubRepositorySyncStatusResponse | null
): GitHubSyncStatusDisplay {
  const isAccessible = statusDetail?.is_accessible ?? repo.is_accessible;
  const effectiveStatus = statusDetail?.sync_status ?? repo.sync_status ?? "not_synced";
  const intelligenceLevel = statusDetail?.intelligence_level ?? repo.intelligence_level ?? "none";
  const activeJob = statusDetail?.active_job ?? null;
  const latestJob = statusDetail?.latest_job ?? null;
  const summary = statusDetail?.sync_summary;
  const activeFlag =
    Boolean(activeJob) ||
    effectiveStatus === "queued" ||
    effectiveStatus === "synchronizing" ||
    effectiveStatus === "retrying";
  const summaryText = buildSyncSummaryText(summary, { isActive: activeFlag });

  if (activeFlag) {
    const isRetrying =
      effectiveStatus === "retrying" ||
      activeJob?.progress_phase === "retrying" ||
      ((activeJob?.attempt_count ?? 1) > 1 && activeJob?.status === "queued");
    const queuedOnly =
      !isRetrying &&
      (activeJob?.status === "queued" || (!activeJob && effectiveStatus === "queued"));
    const progressLabel =
      formatSyncProgress(activeJob) ||
      (isRetrying ? "Retrying" : queuedOnly ? "Queued" : "Synchronizing");
    const progressText =
      isRetrying && activeJob?.error_message
        ? `${progressLabel} — ${activeJob.error_message}`
        : progressLabel;

    return {
      label: isRetrying ? "Retrying" : queuedOnly ? "Queued" : "Syncing",
      tone: isRetrying ? "warning" : "info",
      isActive: true,
      canSync: false,
      isRetry: false,
      progressText,
      errorText: null,
      summaryText,
    };
  }

  const errorCode =
    latestJob?.status === "failed"
      ? latestJob.error_code ?? statusDetail?.last_sync_error_code ?? repo.last_sync_error_code
      : statusDetail?.last_sync_error_code ?? repo.last_sync_error_code;
  const failureBreakdown =
    formatReasonCounts(summary, "failure_reason_counts") ||
    formatReasonCounts(summary, "quarantine_reason_counts");
  const resolvedErrorText =
    (latestJob?.status === "failed" ? latestJob.error_message : null) ||
    (errorCode ? SYNC_ERROR_CODE_LABELS[errorCode] : null) ||
    (failureBreakdown ? `Synchronization failed (${failureBreakdown}).` : null) ||
    "Repository synchronization failed. Retry synchronization.";

  if (effectiveStatus === "requires_resync") {
    return {
      label: "Resync Required",
      tone: "warning",
      isActive: false,
      canSync: isAccessible,
      isRetry: true,
      progressText: null,
      errorText: resolvedErrorText,
      summaryText,
    };
  }

  const summaryIncomplete =
    summary?.is_partial === true ||
    (getNumericSummaryField(summary, "files_failed") ?? 0) > 0 ||
    (getNumericSummaryField(summary, "files_quarantined") ?? 0) > 0;

  if (
    effectiveStatus === "failed" ||
    effectiveStatus === "partially_completed" ||
    latestJob?.status === "failed" ||
    summaryIncomplete
  ) {
    return {
      label: "Sync Failed",
      tone: "error",
      isActive: false,
      canSync: isAccessible,
      isRetry: true,
      progressText: null,
      errorText: resolvedErrorText,
      summaryText,
    };
  }

  if (!statusDetail?.active_sync_id && latestJob?.status === "cancelled") {
    return {
      label: "Cancelled",
      tone: "neutral",
      isActive: false,
      canSync: isAccessible,
      isRetry: true,
      progressText: "Previous synchronization was cancelled.",
      errorText: null,
      summaryText,
    };
  }

  if (effectiveStatus === "tree_discovered" || intelligenceLevel === "tree_only") {
    return {
      label: "Tree Only",
      tone: "warning",
      isActive: false,
      canSync: isAccessible,
      isRetry: false,
      progressText: "Tree discovered; source retrieval needed.",
      errorText: null,
      summaryText,
    };
  }

  if (effectiveStatus === "sources_retrieved") {
    return {
      label: intelligenceLevel === "classified" ? "Indexed" : "Sources Ready",
      tone: "success",
      isActive: false,
      canSync: isAccessible,
      isRetry: false,
      progressText: null,
      errorText: null,
      summaryText,
    };
  }

  return {
    label: "Not Synced",
    tone: "neutral",
    isActive: false,
    canSync: isAccessible,
    isRetry: false,
    progressText: null,
    errorText: null,
    summaryText,
  };
}

/* ========================================================================
   STAGE 3C & 3E: DEPENDENCY & VULNERABILITY INTELLIGENCE HELPERS
   ======================================================================== */

export function isSafeHttpsUrl(rawUrl: string | null | undefined): boolean {
  if (!rawUrl || typeof rawUrl !== "string") return false;
  const trimmed = rawUrl.trim();
  if (!trimmed) return false;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "https:") return false;
    if (!parsed.hostname) return false;
    if (parsed.username || parsed.password) return false;
    return true;
  } catch {
    return false;
  }
}

export type GitHubSecurityErrorKind =
  | "network"
  | "snapshot_changed"
  | "requires_sources"
  | "requires_dependencies"
  | "already_scanned"
  | "already_analyzed"
  | "job_active"
  | "not_found"
  | "rate_limited"
  | "server";

export interface ParsedGitHubSecurityError {
  kind: GitHubSecurityErrorKind;
  message: string;
  activeSyncId: string | null;
  retryAfterSeconds: number | null;
}

export function parseGitHubSecurityApiError(err: unknown): ParsedGitHubSecurityError {
  if (!(err instanceof ApiError)) {
    return {
      kind: "server",
      message: "Unexpected error while loading repository security data.",
      activeSyncId: null,
      retryAfterSeconds: null,
    };
  }

  const detail = err.message || "";
  const code = err.code || "";

  if (err.status === 0 || code === "NETWORK_ERROR") {
    return {
      kind: "network",
      message: detail || "Unable to reach RAIHA backend service.",
      activeSyncId: null,
      retryAfterSeconds: null,
    };
  }

  if (
    err.status === 409 &&
    (code === "GITHUB_SNAPSHOT_CHANGED" || detail.includes("GITHUB_SNAPSHOT_CHANGED"))
  ) {
    const activeMatch = detail.match(/active_sync_id=([0-9a-f-]{36})/i);
    return {
      kind: "snapshot_changed",
      message:
        "This repository snapshot changed during your session. Reload the latest snapshot to view matching results.",
      activeSyncId: err.activeSyncId || activeMatch?.[1] || null,
      retryAfterSeconds: null,
    };
  }

  if (
    code === "GITHUB_VULN_REQUIRES_DEPENDENCIES" ||
    detail.includes("GITHUB_VULN_REQUIRES_DEPENDENCIES")
  ) {
    return {
      kind: "requires_dependencies",
      message:
        "Dependency analysis has not completed for the current snapshot yet. Analyze dependencies before scanning vulnerabilities.",
      activeSyncId: null,
      retryAfterSeconds: null,
    };
  }

  if (
    code === "GITHUB_DEPENDENCY_REQUIRES_SOURCES" ||
    detail.includes("GITHUB_DEPENDENCY_REQUIRES_SOURCES")
  ) {
    return {
      kind: "requires_sources",
      message:
        "Repository source synchronization must complete before analyzing dependencies or scanning vulnerabilities.",
      activeSyncId: null,
      retryAfterSeconds: null,
    };
  }

  if (
    code === "GITHUB_VULN_ALREADY_SCANNED" ||
    detail.includes("GITHUB_VULN_ALREADY_SCANNED")
  ) {
    return {
      kind: "already_scanned",
      message:
        "This dependency snapshot has already been scanned. Enable Force Refresh OSV Cache or Re-scan to run again.",
      activeSyncId: null,
      retryAfterSeconds: null,
    };
  }

  if (
    code === "GITHUB_DEPENDENCIES_ALREADY_ANALYZED" ||
    detail.includes("GITHUB_DEPENDENCIES_ALREADY_ANALYZED")
  ) {
    return {
      kind: "already_analyzed",
      message:
        "Dependencies have already been analyzed for this snapshot. Use Force Re-analyze to rerun parsing.",
      activeSyncId: null,
      retryAfterSeconds: null,
    };
  }

  if (
    code === "GITHUB_SYNC_ALREADY_ACTIVE" ||
    detail.includes("GITHUB_SYNC_ALREADY_ACTIVE")
  ) {
    return {
      kind: "job_active",
      message: "A background job is already running for this repository. Wait for it to finish or cancel it first.",
      activeSyncId: null,
      retryAfterSeconds: null,
    };
  }

  if (err.status === 429) {
    return {
      kind: "rate_limited",
      message: err.retryAfterSeconds
        ? `Request rate limit reached. Try again in ${err.retryAfterSeconds}s.`
        : "Request rate limit reached. Please wait briefly and try again.",
      activeSyncId: null,
      retryAfterSeconds: err.retryAfterSeconds,
    };
  }

  if (err.status === 404) {
    return {
      kind: "not_found",
      message: detail || "Requested repository security resource was not found.",
      activeSyncId: null,
      retryAfterSeconds: null,
    };
  }

  return {
    kind: "server",
    message: detail || "Unable to complete repository security request.",
    activeSyncId: null,
    retryAfterSeconds: null,
  };
}

export interface VulnerabilityScanStatusDisplay {
  label: string;
  tone: GitHubSyncBadgeTone;
  isActive: boolean;
  canScan: boolean;
  isRetry: boolean;
  progressText: string | null;
  errorText: string | null;
}

export function formatVulnerabilityScanStatusDisplay(
  summary: ApiGitHubVulnerabilitySummaryResponse | null,
  activeJob: ApiGitHubSyncJobResponse | null | undefined,
  isTriggering: boolean
): VulnerabilityScanStatusDisplay {
  const isVulnJobActive =
    activeJob?.job_scope === "vulnerability_scan" &&
    isGitHubSyncJobActiveStatus(activeJob.status);

  if (isTriggering || isVulnJobActive) {
    const isRetrying =
      activeJob?.progress_phase === "retrying" || summary?.scan_status === "retrying";
    return {
      label: isRetrying ? "Retrying Scan" : activeJob?.status === "queued" ? "Queued" : "Scanning",
      tone: isRetrying ? "warning" : "info",
      isActive: true,
      canScan: false,
      isRetry: false,
      progressText: activeJob ? formatSyncProgress(activeJob) : "Queued",
      errorText: null,
    };
  }

  if (!summary) {
    return {
      label: "Not Scanned",
      tone: "neutral",
      isActive: false,
      canScan: true,
      isRetry: false,
      progressText: null,
      errorText: null,
    };
  }

  const scanStatus = summary.scan_status;
  if (scanStatus === "queued" || scanStatus === "running" || scanStatus === "retrying") {
    return {
      label:
        scanStatus === "retrying"
          ? "Retrying Scan"
          : scanStatus === "queued"
          ? "Queued"
          : "Scanning",
      tone: scanStatus === "retrying" ? "warning" : "info",
      isActive: true,
      canScan: false,
      isRetry: false,
      progressText: activeJob ? formatSyncProgress(activeJob) : scanStatus === "queued" ? "Queued" : "Scanning",
      errorText: null,
    };
  }

  if (scanStatus === "completed") {
    return {
      label:
        summary.total_findings_count > 0
          ? `${summary.total_findings_count} Finding${summary.total_findings_count === 1 ? "" : "s"}`
          : "Clean",
      tone: summary.total_findings_count > 0 ? "warning" : "success",
      isActive: false,
      canScan: summary.has_dependency_run,
      isRetry: false,
      progressText: null,
      errorText: null,
    };
  }

  if (scanStatus === "completed_with_warnings") {
    const warnMsg =
      summary.latest_scan?.error_message || summary.warnings?.[0] || null;
    return {
      label: "Completed with Warnings",
      tone: "warning",
      isActive: false,
      canScan: summary.has_dependency_run,
      isRetry: true,
      progressText: null,
      errorText: warnMsg,
    };
  }

  if (scanStatus === "failed") {
    const errCode = summary.latest_scan?.error_code;
    const codeMsg = errCode ? SYNC_ERROR_CODE_LABELS[errCode] : null;
    return {
      label: "Scan Failed",
      tone: "error",
      isActive: false,
      canScan: summary.has_dependency_run,
      isRetry: true,
      progressText: null,
      errorText:
        summary.latest_scan?.error_message ||
        codeMsg ||
        "Vulnerability scan failed.",
    };
  }

  if (scanStatus === "cancelled") {
    return {
      label: "Scan Cancelled",
      tone: "neutral",
      isActive: false,
      canScan: summary.has_dependency_run,
      isRetry: true,
      progressText: null,
      errorText:
        summary.latest_scan?.error_message ||
        "Vulnerability scan was cancelled before completion.",
    };
  }

  return {
    label: "Not Scanned",
    tone: "neutral",
    isActive: false,
    canScan: summary.has_dependency_run,
    isRetry: false,
    progressText: null,
    errorText: null,
  };
}

export function getStatusToneBadgeClasses(tone: GitHubSyncBadgeTone): string {
  switch (tone) {
    case "success":
      return "border-[#10B981]/35 bg-[#10B981]/10 text-[#10B981]";
    case "info":
      return "border-[#38BDF8]/35 bg-[#38BDF8]/10 text-[#38BDF8]";
    case "warning":
      return "border-[#F59E0B]/35 bg-[#F59E0B]/10 text-[#F59E0B]";
    case "error":
      return "border-[#EF4444]/35 bg-[#EF4444]/10 text-[#EF4444]";
    default:
      return "border-[var(--border-default)] bg-[var(--bg-recessed)] text-[var(--text-secondary)]";
  }
}

export function getSeverityBadgeClasses(severity: string): string {
  switch (severity.toLowerCase()) {
    case "critical":
      return "border-[#EF4444]/40 bg-[#EF4444]/12 text-[#EF4444]";
    case "high":
      return "border-[#F97316]/40 bg-[#F97316]/12 text-[#F97316]";
    case "medium":
      return "border-[#F59E0B]/40 bg-[#F59E0B]/12 text-[#F59E0B]";
    case "low":
      return "border-[#10B981]/40 bg-[#10B981]/12 text-[#10B981]";
    default:
      return "border-[var(--border-default)] bg-[var(--bg-recessed)] text-[var(--text-secondary)]";
  }
}

export function getSeverityLabel(severity: string): string {
  const s = severity.toLowerCase();
  if (s === "critical") return "Critical";
  if (s === "high") return "High";
  if (s === "medium") return "Medium";
  if (s === "low") return "Low";
  return "Unknown";
}

export function formatCvssScoreLabel(score: number | null | undefined): string {
  if (typeof score !== "number" || !Number.isFinite(score)) {
    return "Not supplied";
  }
  return score.toFixed(1);
}

export function getEcosystemDisplayLabel(ecosystem: string): string {
  const lower = ecosystem.toLowerCase();
  switch (lower) {
    case "npm":
      return "npm";
    case "pypi":
      return "PyPI";
    case "crates.io":
      return "crates.io";
    case "go":
      return "Go";
    case "packagist":
      return "Packagist";
    case "maven":
      return "Maven";
    case "nuget":
      return "NuGet";
    default:
      return ecosystem;
  }
}

export function formatSkipReasonLabel(reason: string): string {
  return reason
    .replace(/_/g, " ")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}
