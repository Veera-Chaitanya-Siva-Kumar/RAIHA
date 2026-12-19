import { apiFetch } from "@/lib/api/client";
import type {
  ApiPasswordChangePayload,
  ApiProfileUpdatePayload,
  ApiSettingsWorkspace,
  ApiUser,
  ApiUserPreferences,
  ApiUserPreferencesUpdatePayload,
} from "@/lib/api/types";

export async function fetchSettingsWorkspace(): Promise<ApiSettingsWorkspace> {
  return apiFetch<ApiSettingsWorkspace>("/settings", { method: "GET" });
}

export async function updateProfileApi(
  payload: ApiProfileUpdatePayload
): Promise<ApiUser> {
  return apiFetch<ApiUser>("/settings/profile", {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function updatePreferencesApi(
  payload: ApiUserPreferencesUpdatePayload
): Promise<ApiUserPreferences> {
  return apiFetch<ApiUserPreferences>("/settings/preferences", {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function changePasswordApi(
  payload: ApiPasswordChangePayload
): Promise<{ message: string }> {
  return apiFetch<{ message: string }>("/settings/security/password", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
