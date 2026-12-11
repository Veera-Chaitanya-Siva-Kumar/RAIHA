import { apiFetch } from "@/lib/api/client";
import type {
  ApiProject,
  ApiProjectList,
  ProjectCreatePayload,
  ProjectUpdatePayload,
} from "@/lib/api/types";

export async function fetchProjects(
  limit = 100,
  offset = 0
): Promise<ApiProjectList> {
  return apiFetch<ApiProjectList>(`/projects?limit=${limit}&offset=${offset}`, {
    method: "GET",
  });
}

export async function fetchProjectById(projectId: string): Promise<ApiProject> {
  return apiFetch<ApiProject>(`/projects/${projectId}`, { method: "GET" });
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
  return apiFetch<ApiProject>(`/projects/${projectId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteProjectApi(projectId: string): Promise<void> {
  await apiFetch<void>(`/projects/${projectId}`, { method: "DELETE" });
}
