import { apiFetch } from "@/lib/api/client";
import type {
  ApiDocumentChunkList,
  ApiKnowledgeBaseDocumentExtraction,
  ApiKnowledgeBaseJobList,
  ApiKnowledgeBaseOverview,
  ApiSemanticSearchRequest,
  ApiSemanticSearchResponse,
} from "@/lib/api/types";

export interface KnowledgeBaseRequestOptions {
  signal?: AbortSignal;
}

export interface FetchKnowledgeBaseJobsParams {
  status?: string | null;
  job_type?: string | null;
  search?: string | null;
  limit?: number;
  offset?: number;
}

export async function fetchKnowledgeBaseOverview(
  options?: KnowledgeBaseRequestOptions
): Promise<ApiKnowledgeBaseOverview> {
  return apiFetch<ApiKnowledgeBaseOverview>("/knowledge-base/overview", {
    method: "GET",
    signal: options?.signal,
  });
}

export async function fetchKnowledgeBaseDocumentExtraction(
  documentId: string,
  params?: { max_chars?: number },
  options?: KnowledgeBaseRequestOptions
): Promise<ApiKnowledgeBaseDocumentExtraction> {
  const qs = new URLSearchParams();
  if (typeof params?.max_chars === "number") {
    qs.set("max_chars", String(params.max_chars));
  }
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ApiKnowledgeBaseDocumentExtraction>(
    `/knowledge-base/documents/${encodeURIComponent(documentId)}/extraction${suffix}`,
    {
      method: "GET",
      signal: options?.signal,
    }
  );
}

export async function fetchDocumentChunksApi(
  documentId: string,
  params?: { limit?: number; offset?: number },
  options?: KnowledgeBaseRequestOptions
): Promise<ApiDocumentChunkList> {
  const qs = new URLSearchParams();
  if (typeof params?.limit === "number") qs.set("limit", String(params.limit));
  if (typeof params?.offset === "number") qs.set("offset", String(params.offset));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ApiDocumentChunkList>(
    `/documents/${encodeURIComponent(documentId)}/chunks${suffix}`,
    {
      method: "GET",
      signal: options?.signal,
    }
  );
}

export async function fetchKnowledgeBaseJobs(
  params?: FetchKnowledgeBaseJobsParams,
  options?: KnowledgeBaseRequestOptions
): Promise<ApiKnowledgeBaseJobList> {
  const qs = new URLSearchParams();
  if (params?.status) qs.set("status", params.status);
  if (params?.job_type) qs.set("job_type", params.job_type);
  if (params?.search && params.search.trim()) qs.set("search", params.search.trim());
  if (typeof params?.limit === "number") qs.set("limit", String(params.limit));
  if (typeof params?.offset === "number") qs.set("offset", String(params.offset));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ApiKnowledgeBaseJobList>(`/knowledge-base/jobs${suffix}`, {
    method: "GET",
    signal: options?.signal,
  });
}

export async function semanticSearchKnowledgeBase(
  payload: ApiSemanticSearchRequest,
  options?: KnowledgeBaseRequestOptions
): Promise<ApiSemanticSearchResponse> {
  return apiFetch<ApiSemanticSearchResponse>("/search/semantic", {
    method: "POST",
    body: JSON.stringify(payload),
    signal: options?.signal,
  });
}
