import { apiFetch } from "@/lib/api/client";
import type {
  ApiGitHubConnection,
  ApiGitHubOAuthStartResponse,
  ApiGitHubRemoteRepositoryListResponse,
  ApiGitHubRepository,
  ApiGitHubRepositoryListResponse,
} from "@/lib/api/types";

export interface FetchRemoteGitHubRepositoriesParams {
  page?: number;
  per_page?: number;
  search?: string;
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
