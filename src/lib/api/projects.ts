import { apiFetch } from "@/lib/api/client";
import type {
  ApiDocument,
  ApiProject,
  ApiProjectList,
  ProjectCreatePayload,
  ProjectUpdatePayload,
} from "@/lib/api/types";

export type ProjectSortBy = "updated_at" | "created_at" | "name";

export interface FetchProjectsParams {
  search?: string;
  sort_by?: ProjectSortBy;
  sort_order?: "asc" | "desc";
  limit?: number;
  offset?: number;
}

export async function fetchProjects(
  limitOrParams: number | FetchProjectsParams = 100,
  offsetArg = 0
): Promise<ApiProjectList> {
  const params: FetchProjectsParams =
    typeof limitOrParams === "number"
      ? { limit: limitOrParams, offset: offsetArg }
      : limitOrParams;

  const qs = new URLSearchParams();
  if (params.search && params.search.trim()) qs.set("search", params.search.trim());
  if (params.sort_by) qs.set("sort_by", params.sort_by);
  if (params.sort_order) qs.set("sort_order", params.sort_order);
  if (typeof params.limit === "number") qs.set("limit", String(params.limit));
  if (typeof params.offset === "number") qs.set("offset", String(params.offset));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";

  return apiFetch<ApiProjectList>(`/projects${suffix}`, {
    method: "GET",
  });
}

export async function fetchProjectById(projectId: string): Promise<ApiProject> {
  return apiFetch<ApiProject>(`/projects/${encodeURIComponent(projectId)}`, {
    method: "GET",
  });
}

export async function createProjectApi(
  payload: ProjectCreatePayload
): Promise<ApiProject> {
  return apiFetch<ApiProject>("/projects", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateProjectApi(
  projectId: string,
  payload: ProjectUpdatePayload
): Promise<ApiProject> {
  return apiFetch<ApiProject>(`/projects/${encodeURIComponent(projectId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteProjectApi(projectId: string): Promise<void> {
  await apiFetch<void>(`/projects/${encodeURIComponent(projectId)}`, {
    method: "DELETE",
  });
}

export async function attachDocumentToProjectApi(
  projectId: string,
  documentId: string
): Promise<ApiDocument> {
  return apiFetch<ApiDocument>(
    `/projects/${encodeURIComponent(projectId)}/documents/${encodeURIComponent(
      documentId
    )}`,
    { method: "POST" }
  );
}

export async function removeDocumentFromProjectApi(
  projectId: string,
  documentId: string
): Promise<ApiDocument> {
  return apiFetch<ApiDocument>(
    `/projects/${encodeURIComponent(projectId)}/documents/${encodeURIComponent(
      documentId
    )}`,
    { method: "DELETE" }
  );
}
