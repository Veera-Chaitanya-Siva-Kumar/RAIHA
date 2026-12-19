import { apiFetch } from "@/lib/api/client";
import type {
  ApiGitHubConnection,
  ApiGitHubDependencySummaryResponse,
  ApiGitHubOAuthStartResponse,
  ApiGitHubRemoteRepositoryListResponse,
  ApiGitHubRepository,
  ApiGitHubRepositoryDependencyListResponse,
  ApiGitHubRepositoryFileContentResponse,
  ApiGitHubRepositoryFileDetailResponse,
  ApiGitHubRepositoryFileListResponse,
  ApiGitHubRepositoryListResponse,
  ApiGitHubRepositorySyncStatusResponse,
  ApiGitHubRepositoryTreeResponse,
  ApiGitHubSyncJobResponse,
  ApiGitHubSyncTriggerRequest,
  ApiGitHubVulnerabilityListResponse,
  ApiGitHubVulnerabilityScanTriggerRequest,
  ApiGitHubVulnerabilitySummaryResponse,
} from "@/lib/api/types";

export interface FetchRemoteGitHubRepositoriesParams {
  page?: number;
  per_page?: number;
  search?: string;
}

export type GitHubFileSortBy =
  | "path"
  | "size_bytes"
  | "sanitized_size_bytes"
  | "language"
  | "category";

export interface FetchGitHubRepositoryFilesParams {
  sync_id?: string | null;
  dir_path?: string | null;
  search?: string | null;
  language?: string | null;
  category?: string | null;
  is_generated?: boolean | null;
  is_test?: boolean | null;
  retrieval_status?: string | null;
  sort_by?: GitHubFileSortBy;
  sort_order?: "asc" | "desc";
  limit?: number;
  offset?: number;
}

export interface FetchGitHubRepositoryTreeParams {
  sync_id?: string | null;
  dir_path?: string | null;
}

export interface FetchGitHubFileContentParams {
  sync_id?: string | null;
  max_bytes?: number;
}

export type GitHubDependencySortBy =
  | "package_name"
  | "ecosystem"
  | "resolved_version"
  | "dependency_depth"
  | "dependency_scope";

export interface FetchGitHubDependenciesParams {
  sync_id?: string | null;
  ecosystem?: string | null;
  depth?: string | null;
  scope?: string | null;
  version_source?: string | null;
  search?: string | null;
  sort_by?: GitHubDependencySortBy;
  sort_order?: "asc" | "desc";
  limit?: number;
  offset?: number;
}

export type GitHubVulnerabilitySortBy =
  | "severity"
  | "cvss_score"
  | "package_name"
  | "ecosystem"
  | "osv_id";

export interface FetchGitHubVulnerabilitiesParams {
  sync_id?: string | null;
  severity?: string | null;
  ecosystem?: string | null;
  package?: string | null;
  vuln_id?: string | null;
  dependency_id?: string | null;
  sort_by?: GitHubVulnerabilitySortBy;
  sort_order?: "asc" | "desc";
  limit?: number;
  offset?: number;
}

export interface GitHubRequestOptions {
  signal?: AbortSignal;
}

export async function fetchGitHubConnection(): Promise<ApiGitHubConnection> {
  return apiFetch<ApiGitHubConnection>("/github/connection", {
    method: "GET",
  });
}

export async function startGitHubOAuth(): Promise<ApiGitHubOAuthStartResponse> {
  return apiFetch<ApiGitHubOAuthStartResponse>("/github/oauth/start", {
    method: "POST",
  });
}

export async function disconnectGitHub(): Promise<void> {
  return apiFetch<void>("/github/connection", {
    method: "DELETE",
  });
}

export async function fetchRemoteGitHubRepositories(
  params?: FetchRemoteGitHubRepositoriesParams
): Promise<ApiGitHubRemoteRepositoryListResponse> {
  const qs = new URLSearchParams();
  if (params?.page !== undefined) qs.set("page", String(params.page));
  if (params?.per_page !== undefined) qs.set("per_page", String(params.per_page));
  if (params?.search && params.search.trim()) qs.set("search", params.search.trim());
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ApiGitHubRemoteRepositoryListResponse>(
    `/github/remote-repositories${suffix}`,
    { method: "GET" }
  );
}

export async function selectGitHubRepository(
  fullName: string
): Promise<ApiGitHubRepository> {
  return apiFetch<ApiGitHubRepository>("/github/repositories", {
    method: "POST",
    body: JSON.stringify({ full_name: fullName }),
  });
}

export async function fetchRegisteredGitHubRepositories(): Promise<ApiGitHubRepositoryListResponse> {
  return apiFetch<ApiGitHubRepositoryListResponse>("/github/repositories", {
    method: "GET",
  });
}

export async function removeRegisteredGitHubRepository(
  repoId: string
): Promise<void> {
  return apiFetch<void>(`/github/repositories/${encodeURIComponent(repoId)}`, {
    method: "DELETE",
  });
}

export async function triggerGitHubRepositorySync(
  repoId: string,
  payload?: ApiGitHubSyncTriggerRequest,
  options?: GitHubRequestOptions
): Promise<ApiGitHubSyncJobResponse> {
  const body: ApiGitHubSyncTriggerRequest = {
    mode: payload?.mode ?? "auto",
    scope: payload?.scope ?? "full_pipeline",
  };
  return apiFetch<ApiGitHubSyncJobResponse>(
    `/github/repositories/${encodeURIComponent(repoId)}/sync`,
    {
      method: "POST",
      body: JSON.stringify(body),
      signal: options?.signal,
    }
  );
}

export async function getGitHubRepositorySyncStatus(
  repoId: string,
  options?: GitHubRequestOptions
): Promise<ApiGitHubRepositorySyncStatusResponse> {
  return apiFetch<ApiGitHubRepositorySyncStatusResponse>(
    `/github/repositories/${encodeURIComponent(repoId)}/sync-status`,
    {
      method: "GET",
      signal: options?.signal,
    }
  );
}

export async function cancelGitHubRepositorySync(
  repoId: string,
  options?: GitHubRequestOptions
): Promise<ApiGitHubSyncJobResponse> {
  return apiFetch<ApiGitHubSyncJobResponse>(
    `/github/repositories/${encodeURIComponent(repoId)}/sync/cancel`,
    {
      method: "POST",
      signal: options?.signal,
    }
  );
}

export async function fetchGitHubRepositoryFiles(
  repoId: string,
  params?: FetchGitHubRepositoryFilesParams,
  options?: GitHubRequestOptions
): Promise<ApiGitHubRepositoryFileListResponse> {
  const qs = new URLSearchParams();
  if (params?.sync_id) qs.set("sync_id", params.sync_id);
  if (params?.dir_path) qs.set("dir_path", params.dir_path);
  if (params?.search && params.search.trim()) qs.set("search", params.search.trim());
  if (params?.language) qs.set("language", params.language);
  if (params?.category) qs.set("category", params.category);
  if (params?.is_generated !== undefined && params.is_generated !== null) {
    qs.set("is_generated", String(params.is_generated));
  }
  if (params?.is_test !== undefined && params.is_test !== null) {
    qs.set("is_test", String(params.is_test));
  }
  if (params?.retrieval_status) qs.set("retrieval_status", params.retrieval_status);
  if (params?.sort_by) qs.set("sort_by", params.sort_by);
  if (params?.sort_order) qs.set("sort_order", params.sort_order);
  if (params?.limit !== undefined) qs.set("limit", String(params.limit));
  if (params?.offset !== undefined) qs.set("offset", String(params.offset));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ApiGitHubRepositoryFileListResponse>(
    `/github/repositories/${encodeURIComponent(repoId)}/files${suffix}`,
    { method: "GET", signal: options?.signal }
  );
}

export async function fetchGitHubRepositoryTree(
  repoId: string,
  params?: FetchGitHubRepositoryTreeParams,
  options?: GitHubRequestOptions
): Promise<ApiGitHubRepositoryTreeResponse> {
  const qs = new URLSearchParams();
  if (params?.sync_id) qs.set("sync_id", params.sync_id);
  if (params?.dir_path) qs.set("dir_path", params.dir_path);
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ApiGitHubRepositoryTreeResponse>(
    `/github/repositories/${encodeURIComponent(repoId)}/tree${suffix}`,
    { method: "GET", signal: options?.signal }
  );
}

export async function fetchGitHubRepositoryFileDetail(
  repoId: string,
  fileId: string,
  params?: { sync_id?: string | null },
  options?: GitHubRequestOptions
): Promise<ApiGitHubRepositoryFileDetailResponse> {
  const qs = new URLSearchParams();
  if (params?.sync_id) qs.set("sync_id", params.sync_id);
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ApiGitHubRepositoryFileDetailResponse>(
    `/github/repositories/${encodeURIComponent(repoId)}/files/${encodeURIComponent(fileId)}${suffix}`,
    { method: "GET", signal: options?.signal }
  );
}

export async function fetchGitHubRepositoryFileContent(
  repoId: string,
  fileId: string,
  params?: FetchGitHubFileContentParams,
  options?: GitHubRequestOptions
): Promise<ApiGitHubRepositoryFileContentResponse> {
  const qs = new URLSearchParams();
  if (params?.sync_id) qs.set("sync_id", params.sync_id);
  if (params?.max_bytes !== undefined) qs.set("max_bytes", String(params.max_bytes));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ApiGitHubRepositoryFileContentResponse>(
    `/github/repositories/${encodeURIComponent(repoId)}/files/${encodeURIComponent(fileId)}/content${suffix}`,
    { method: "GET", signal: options?.signal }
  );
}

export async function triggerGitHubDependencyAnalysis(
  repoId: string,
  payload?: { force?: boolean },
  options?: GitHubRequestOptions
): Promise<ApiGitHubSyncJobResponse> {
  return apiFetch<ApiGitHubSyncJobResponse>(
    `/github/repositories/${encodeURIComponent(repoId)}/dependencies/analyze`,
    {
      method: "POST",
      body: JSON.stringify({ force: Boolean(payload?.force) }),
      signal: options?.signal,
    }
  );
}

export async function fetchGitHubDependencySummary(
  repoId: string,
  params?: { sync_id?: string | null },
  options?: GitHubRequestOptions
): Promise<ApiGitHubDependencySummaryResponse> {
  const qs = new URLSearchParams();
  if (params?.sync_id) qs.set("sync_id", params.sync_id);
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ApiGitHubDependencySummaryResponse>(
    `/github/repositories/${encodeURIComponent(repoId)}/dependencies/summary${suffix}`,
    { method: "GET", signal: options?.signal }
  );
}

export async function fetchGitHubDependencies(
  repoId: string,
  params?: FetchGitHubDependenciesParams,
  options?: GitHubRequestOptions
): Promise<ApiGitHubRepositoryDependencyListResponse> {
  const qs = new URLSearchParams();
  if (params?.sync_id) qs.set("sync_id", params.sync_id);
  if (params?.ecosystem) qs.set("ecosystem", params.ecosystem);
  if (params?.depth) qs.set("depth", params.depth);
  if (params?.scope) qs.set("scope", params.scope);
  if (params?.version_source) qs.set("version_source", params.version_source);
  if (params?.search && params.search.trim()) qs.set("search", params.search.trim());
  if (params?.sort_by) qs.set("sort_by", params.sort_by);
  if (params?.sort_order) qs.set("sort_order", params.sort_order);
  if (params?.limit !== undefined) qs.set("limit", String(params.limit));
  if (params?.offset !== undefined) qs.set("offset", String(params.offset));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ApiGitHubRepositoryDependencyListResponse>(
    `/github/repositories/${encodeURIComponent(repoId)}/dependencies${suffix}`,
    { method: "GET", signal: options?.signal }
  );
}

export async function triggerGitHubVulnerabilityScan(
  repoId: string,
  payload?: ApiGitHubVulnerabilityScanTriggerRequest,
  options?: GitHubRequestOptions
): Promise<ApiGitHubSyncJobResponse> {
  const body: ApiGitHubVulnerabilityScanTriggerRequest = {
    force: Boolean(payload?.force),
    force_refresh: Boolean(payload?.force_refresh),
  };
  return apiFetch<ApiGitHubSyncJobResponse>(
    `/github/repositories/${encodeURIComponent(repoId)}/vulnerabilities/scan`,
    {
      method: "POST",
      body: JSON.stringify(body),
      signal: options?.signal,
    }
  );
}

export async function fetchGitHubVulnerabilitySummary(
  repoId: string,
  params?: { sync_id?: string | null },
  options?: GitHubRequestOptions
): Promise<ApiGitHubVulnerabilitySummaryResponse> {
  const qs = new URLSearchParams();
  if (params?.sync_id) qs.set("sync_id", params.sync_id);
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ApiGitHubVulnerabilitySummaryResponse>(
    `/github/repositories/${encodeURIComponent(repoId)}/vulnerabilities/summary${suffix}`,
    { method: "GET", signal: options?.signal }
  );
}

export async function fetchGitHubVulnerabilities(
  repoId: string,
  params?: FetchGitHubVulnerabilitiesParams,
  options?: GitHubRequestOptions
): Promise<ApiGitHubVulnerabilityListResponse> {
  const qs = new URLSearchParams();
  if (params?.sync_id) qs.set("sync_id", params.sync_id);
  if (params?.severity) qs.set("severity", params.severity);
  if (params?.ecosystem) qs.set("ecosystem", params.ecosystem);
  if (params?.package && params.package.trim()) qs.set("package", params.package.trim());
  if (params?.vuln_id && params.vuln_id.trim()) qs.set("vuln_id", params.vuln_id.trim());
  if (params?.dependency_id) qs.set("dependency_id", params.dependency_id);
  if (params?.sort_by) qs.set("sort_by", params.sort_by);
  if (params?.sort_order) qs.set("sort_order", params.sort_order);
  if (params?.limit !== undefined) qs.set("limit", String(params.limit));
  if (params?.offset !== undefined) qs.set("offset", String(params.offset));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ApiGitHubVulnerabilityListResponse>(
    `/github/repositories/${encodeURIComponent(repoId)}/vulnerabilities${suffix}`,
    { method: "GET", signal: options?.signal }
  );
}
