import { ApiError, apiFetch, parseApiErrorMessage } from "@/lib/api/client";
import type {
  ApiAuthSession,
  ApiUser,
  LoginPayload,
  RegisterPayload,
} from "@/lib/api/types";

const BFF_HEADERS = {
  "Content-Type": "application/json",
  "X-Requested-With": "XMLHttpRequest",
};

export async function registerAccount(payload: RegisterPayload): Promise<ApiUser> {
  return apiFetch<ApiUser>("/auth/register", {
    method: "POST",
    requiresAuth: false,
    retryOnUnauthorized: false,
    body: JSON.stringify(payload),
  });
}

export async function loginWithCookieSession(
  payload: LoginPayload
): Promise<ApiAuthSession> {
  let response: Response;
  try {
    response = await fetch("/api/auth/login", {
      method: "POST",
      headers: BFF_HEADERS,
      credentials: "same-origin",
      body: JSON.stringify(payload),
    });
  } catch {
    throw new ApiError(
      "Unable to reach authentication service.",
      0,
      "NETWORK_ERROR"
    );
  }

  if (!response.ok) {
    throw new ApiError(await parseApiErrorMessage(response), response.status);
  }

  return (await response.json()) as ApiAuthSession;
}

export async function refreshCookieSession(): Promise<ApiAuthSession | null> {
  let response: Response;
  try {
    response = await fetch("/api/auth/refresh", {
      method: "POST",
      headers: BFF_HEADERS,
      credentials: "same-origin",
    });
  } catch {
    throw new ApiError(
      "Unable to reach authentication service.",
      0,
      "NETWORK_ERROR"
    );
  }

  if (response.status === 401) {
    return null;
  }

  if (!response.ok) {
    throw new ApiError(await parseApiErrorMessage(response), response.status);
  }

  const data = (await response.json()) as
    | (ApiAuthSession & { authenticated?: boolean })
    | { authenticated: false };

  if ("authenticated" in data && data.authenticated === false) {
    return null;
  }
  if (!("access_token" in data) || !data.access_token) {
    return null;
  }

  return data;
}

export async function logoutCookieSession(accessToken: string | null): Promise<void> {
  const headers: Record<string, string> = { ...BFF_HEADERS };
  if (accessToken) {
    headers["Authorization"] = `Bearer ${accessToken}`;
  }

  await fetch("/api/auth/logout", {
    method: "POST",
    headers,
    credentials: "same-origin",
  }).catch(() => undefined);
}

export async function fetchCurrentUser(): Promise<ApiUser> {
  return apiFetch<ApiUser>("/auth/me", { method: "GET" });
}
