import {
  API_BASE_URL,
  ApiError,
  apiFetch,
  apiFetchBlob,
  runSingleFlightRefresh,
} from "@/lib/api/client";
import type {
  ApiDocument,
  ApiDocumentList,
  ApiDocumentProcessingStatus,
  ApiProcessingJob,
  DocumentListParams,
} from "@/lib/api/types";

export async function fetchDocuments(
  params: DocumentListParams = {}
): Promise<ApiDocumentList> {
  const query = new URLSearchParams();
  if (params.project_id) query.set("project_id", params.project_id);
  if (params.file_type) query.set("file_type", params.file_type);
  if (params.search) query.set("search", params.search);
  if (typeof params.limit === "number") query.set("limit", String(params.limit));
  if (typeof params.offset === "number") query.set("offset", String(params.offset));

  const qs = query.toString();
  return apiFetch<ApiDocumentList>(`/documents${qs ? `?${qs}` : ""}`, {
    method: "GET",
  });
}

export async function fetchDocumentById(documentId: string): Promise<ApiDocument> {
  return apiFetch<ApiDocument>(`/documents/${documentId}`, { method: "GET" });
}

export async function downloadDocumentBlob(documentId: string): Promise<Blob> {
  return apiFetchBlob(`/documents/${documentId}/download`);
}

export async function deleteDocumentApi(documentId: string): Promise<void> {
  await apiFetch<void>(`/documents/${documentId}`, { method: "DELETE" });
}

export async function fetchDocumentProcessingStatus(
  documentId: string,
  signal?: AbortSignal
): Promise<ApiDocumentProcessingStatus> {
  return apiFetch<ApiDocumentProcessingStatus>(
    `/documents/${documentId}/processing-status`,
    {
      method: "GET",
      signal,
    }
  );
}

export async function retryDocumentProcessingApi(
  documentId: string
): Promise<ApiProcessingJob> {
  return apiFetch<ApiProcessingJob>(`/documents/${documentId}/retry-processing`, {
    method: "POST",
  });
}

export async function retryDocumentEmbeddingApi(
  documentId: string
): Promise<ApiProcessingJob> {
  return apiFetch<ApiProcessingJob>(`/documents/${documentId}/retry-embedding`, {
    method: "POST",
  });
}

export async function uploadDocumentApi(params: {
  file: File;
  projectId?: string | null;
  accessToken: string | null;
  onProgress?: (percent: number) => void;
  retryOnUnauthorized?: boolean;
}): Promise<ApiDocument> {
  const {
    file,
    projectId,
    accessToken,
    onProgress,
    retryOnUnauthorized = true,
  } = params;

  const formData = new FormData();
  formData.append("file", file);
  if (projectId) {
    formData.append("project_id", projectId);
  }

  const sendWithXhr = (token: string | null) =>
    new Promise<{ status: number; text: string }>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", `${API_BASE_URL}/documents/upload`, true);
      if (token) {
        xhr.setRequestHeader("Authorization", `Bearer ${token}`);
      }

      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable && onProgress) {
          onProgress(Math.round((event.loaded / event.total) * 100));
        }
      };

      xhr.onload = () => resolve({ status: xhr.status, text: xhr.responseText });
      xhr.onerror = () =>
        reject(
          new ApiError(
            "Network error while uploading document. Check backend connectivity.",
            0,
            "NETWORK_ERROR"
          )
        );
      xhr.send(formData);
    });

  let result = await sendWithXhr(accessToken);

  if (result.status === 401 && retryOnUnauthorized) {
    const freshToken = await runSingleFlightRefresh();
    if (freshToken) {
      result = await sendWithXhr(freshToken);
    }
  }

  if (result.status < 200 || result.status >= 300) {
    let message = `Upload failed with status ${result.status}.`;
    try {
      const parsed = JSON.parse(result.text) as { detail?: string };
      if (typeof parsed.detail === "string" && parsed.detail.trim()) {
        message = parsed.detail;
      }
    } catch {
      // Ignore parse failure
    }
    throw new ApiError(message, result.status);
  }

  return JSON.parse(result.text) as ApiDocument;
}
