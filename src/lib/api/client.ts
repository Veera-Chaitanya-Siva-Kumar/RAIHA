export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1"
).replace(/\/+$/, "");

export class ApiError extends Error {
  status: number;
  code: string;
  retryAfterSeconds: number | null;
  activeSyncId: string | null;

  constructor(
    message: string,
    status: number,
    code = "API_ERROR",
    extra?: { retryAfterSeconds?: number | null; activeSyncId?: string | null }
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.retryAfterSeconds = extra?.retryAfterSeconds ?? null;
    this.activeSyncId = extra?.activeSyncId ?? null;
  }
}

type TokenProvider = () => string | null;
type RefreshHandler = () => Promise<string | null>;
type UnauthorizedHandler = () => void;

let getAccessToken: TokenProvider = () => null;
let performRefresh: RefreshHandler = async () => null;
let onSessionExpired: UnauthorizedHandler = () => {};
let inflightRefresh: Promise<string | null> | null = null;

export function configureApiAuth(handlers: {
  getAccessToken: TokenProvider;
  refreshAccessToken: RefreshHandler;
  onSessionExpired: UnauthorizedHandler;
}) {
  getAccessToken = handlers.getAccessToken;
  performRefresh = handlers.refreshAccessToken;
  onSessionExpired = handlers.onSessionExpired;
}

/**
 * Single-flight refresh lock prevents concurrent 401 responses from sending
 * duplicate refresh requests and triggering backend refresh token reuse detection.
 */
export async function runSingleFlightRefresh(): Promise<string | null> {
  if (!inflightRefresh) {
    inflightRefresh = performRefresh().finally(() => {
      inflightRefresh = null;
    });
  }
  return inflightRefresh;
}

export async function parseApiErrorMessage(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as {
      detail?: string | Array<{ msg?: string; loc?: Array<string | number> }>;
    };
    if (typeof body.detail === "string" && body.detail.trim()) {
      return body.detail;
    }
    if (Array.isArray(body.detail) && body.detail.length > 0) {
      const first = body.detail[0];
      if (first?.msg) return first.msg;
    }
  } catch {
    // Response body is not JSON
  }

  if (response.status === 401) return "Your session has expired. Please sign in again.";
  if (response.status === 403) return "You do not have permission to perform this action.";
  if (response.status === 404) return "Requested resource was not found.";
  if (response.status === 413) return "File exceeds the maximum allowed upload size.";
  if (response.status === 415) return "Unsupported file MIME type.";
  if (response.status === 422) return "Invalid request parameters provided.";
  if (response.status === 429) return "Rate limit exceeded. Please wait briefly and try again.";
  if (response.status === 502) return "Upstream AI model returned an invalid response.";
  if (response.status === 503) return "AI or vector search service is currently unavailable.";
  if (response.status === 504) return "AI provider timed out while generating the response.";
  if (response.status >= 500) return "Server error encountered. Please try again.";
  return `Request failed with status ${response.status}.`;
}

export interface ApiRequestOptions extends Omit<RequestInit, "headers"> {
  headers?: Record<string, string>;
  requiresAuth?: boolean;
  retryOnUnauthorized?: boolean;
}

export async function apiFetch<T>(
  path: string,
  options: ApiRequestOptions = {}
): Promise<T> {
  const {
    requiresAuth = true,
    retryOnUnauthorized = true,
    headers = {},
    ...init
  } = options;

  const url = path.startsWith("http")
    ? path
    : `${API_BASE_URL}${path.startsWith("/") ? path : `/${path}`}`;

  const requestHeaders: Record<string, string> = { ...headers };
  if (
    init.body &&
    !(init.body instanceof FormData) &&
    !requestHeaders["Content-Type"]
  ) {
    requestHeaders["Content-Type"] = "application/json";
  }

  if (requiresAuth) {
    const token = getAccessToken();
    if (token) {
      requestHeaders["Authorization"] = `Bearer ${token}`;
    }
  }

  let response: Response;
  try {
    response = await fetch(url, {
      ...init,
      headers: requestHeaders,
    });
  } catch {
    throw new ApiError(
      "Unable to reach RAIHA backend service. Check that FastAPI is running.",
      0,
      "NETWORK_ERROR"
    );
  }

  if (response.status === 401 && requiresAuth && retryOnUnauthorized) {
    const refreshedToken = await runSingleFlightRefresh();
    if (refreshedToken) {
      return apiFetch<T>(path, {
        ...options,
        retryOnUnauthorized: false,
        headers: {
          ...headers,
          Authorization: `Bearer ${refreshedToken}`,
        },
      });
    }
    onSessionExpired();
  }

  if (!response.ok) {
    const message = await parseApiErrorMessage(response);
    const errorCode = response.headers.get("X-GitHub-Error-Code") || "API_ERROR";
    const retryRaw = response.headers.get("Retry-After");
    const parsedRetry = retryRaw ? Number.parseInt(retryRaw, 10) : Number.NaN;
    const retryAfterSeconds =
      Number.isFinite(parsedRetry) && parsedRetry > 0 ? parsedRetry : null;
    const activeSyncId = response.headers.get("X-GitHub-Active-Sync-Id") || null;
    throw new ApiError(message, response.status, errorCode, {
      retryAfterSeconds,
      activeSyncId,
    });
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

export async function apiFetchBlob(
  path: string,
  retryOnUnauthorized = true
): Promise<Blob> {
  const url = path.startsWith("http")
    ? path
    : `${API_BASE_URL}${path.startsWith("/") ? path : `/${path}`}`;

  const token = getAccessToken();
  const headers: Record<string, string> = {};
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  let response: Response;
  try {
    response = await fetch(url, { method: "GET", headers });
  } catch {
    throw new ApiError(
      "Unable to reach RAIHA backend service during download.",
      0,
      "NETWORK_ERROR"
    );
  }

  if (response.status === 401 && retryOnUnauthorized) {
    const refreshedToken = await runSingleFlightRefresh();
    if (refreshedToken) {
      return apiFetchBlob(path, false);
    }
    onSessionExpired();
  }

  if (!response.ok) {
    const message = await parseApiErrorMessage(response);
    const errorCode = response.headers.get("X-GitHub-Error-Code") || "API_ERROR";
    const retryRaw = response.headers.get("Retry-After");
    const parsedRetry = retryRaw ? Number.parseInt(retryRaw, 10) : Number.NaN;
    const retryAfterSeconds =
      Number.isFinite(parsedRetry) && parsedRetry > 0 ? parsedRetry : null;
    const activeSyncId = response.headers.get("X-GitHub-Active-Sync-Id") || null;
    throw new ApiError(message, response.status, errorCode, {
      retryAfterSeconds,
      activeSyncId,
    });
  }

  return await response.blob();
}

export async function apiFetchRaw(
  path: string,
  options: ApiRequestOptions = {}
): Promise<Response> {
  const {
    requiresAuth = true,
    retryOnUnauthorized = true,
    headers = {},
    ...init
  } = options;

  const url = path.startsWith("http")
    ? path
    : `${API_BASE_URL}${path.startsWith("/") ? path : `/${path}`}`;

  const requestHeaders: Record<string, string> = { ...headers };
  if (
    init.body &&
    !(init.body instanceof FormData) &&
    !requestHeaders["Content-Type"]
  ) {
    requestHeaders["Content-Type"] = "application/json";
  }

  if (requiresAuth) {
    const token = getAccessToken();
    if (token) {
      requestHeaders["Authorization"] = `Bearer ${token}`;
    }
  }

  let response: Response;
  try {
    response = await fetch(url, {
      ...init,
      headers: requestHeaders,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw new ApiError(
      "Unable to reach RAIHA backend service. Check that FastAPI is running.",
      0,
      "NETWORK_ERROR"
    );
  }

  if (response.status === 401 && requiresAuth && retryOnUnauthorized) {
    const refreshedToken = await runSingleFlightRefresh();
    if (refreshedToken) {
      return apiFetchRaw(path, {
        ...options,
        retryOnUnauthorized: false,
        headers: {
          ...headers,
          Authorization: `Bearer ${refreshedToken}`,
        },
      });
    }
    onSessionExpired();
  }

  if (!response.ok) {
    const message = await parseApiErrorMessage(response);
    throw new ApiError(message, response.status, "API_ERROR");
  }

  return response;
}
