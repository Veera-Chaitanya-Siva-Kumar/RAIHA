import { apiFetch, apiFetchBlob } from "@/lib/api/client";
import type {
  ApiReport,
  ApiReportGeneratePayload,
  ApiReportList,
  ApiReportsDashboard,
  ApiReportUpdatePayload,
} from "@/lib/api/types";

export async function fetchReportsDashboard(): Promise<ApiReportsDashboard> {
  return apiFetch<ApiReportsDashboard>("/reports/dashboard", { method: "GET" });
}

export interface ListReportsParams {
  search?: string;
  category?: string;
  status?: string;
  project_id?: string;
  sort_order?: "asc" | "desc";
  limit?: number;
  offset?: number;
}

export async function fetchReports(
  params: ListReportsParams = {}
): Promise<ApiReportList> {
  const qs = new URLSearchParams();
  if (params.search && params.search.trim()) qs.set("search", params.search.trim());
  if (params.category) qs.set("category", params.category);
  if (params.status) qs.set("status", params.status);
  if (params.project_id) qs.set("project_id", params.project_id);
  if (params.sort_order) qs.set("sort_order", params.sort_order);
  if (typeof params.limit === "number") qs.set("limit", String(params.limit));
  if (typeof params.offset === "number") qs.set("offset", String(params.offset));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ApiReportList>(`/reports${suffix}`, { method: "GET" });
}

export async function generateReportApi(
  payload: ApiReportGeneratePayload,
  signal?: AbortSignal
): Promise<ApiReport> {
  return apiFetch<ApiReport>("/reports/generate", {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
}

export async function fetchReportById(reportId: string): Promise<ApiReport> {
  return apiFetch<ApiReport>(`/reports/${encodeURIComponent(reportId)}`, {
    method: "GET",
  });
}

export async function updateReportApi(
  reportId: string,
  payload: ApiReportUpdatePayload
): Promise<ApiReport> {
  return apiFetch<ApiReport>(`/reports/${encodeURIComponent(reportId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteReportApi(reportId: string): Promise<void> {
  await apiFetch<void>(`/reports/${encodeURIComponent(reportId)}`, {
    method: "DELETE",
  });
}

export function buildSafeReportFilename(
  title: string,
  extension: "pdf" | "docx"
): string {
  const cleaned = title
    .trim()
    .replace(/[^A-Za-z0-9._\- ]+/g, "-")
    .replace(/[\s\-]+/g, "-")
    .replace(/^[-.]+|[-.]+$/g, "");
  const stem = (cleaned || "raiha-report").slice(0, 76).replace(/[-.]+$/, "");
  return `${stem || "raiha-report"}.${extension}`;
}

export async function exportReportBlob(
  reportId: string,
  format: "pdf" | "docx"
): Promise<Blob> {
  return apiFetchBlob(
    `/reports/${encodeURIComponent(reportId)}/export/${format}`
  );
}
