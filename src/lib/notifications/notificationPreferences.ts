import type { ApiUserPreferences } from "@/lib/api/types";

export type NotificationCategory =
  | "general"
  | "document_status"
  | "agent_report_completion";

/**
 * Enforce saved UserPreferences for in-app notification bell & non-error alert toasts.
 */
export function shouldEmitNotification(
  prefs: ApiUserPreferences | null | undefined,
  category: NotificationCategory = "general"
): boolean {
  if (!prefs) return true;
  if (!prefs.in_app_notifications_enabled) {
    return false;
  }
  if (category === "document_status") {
    return Boolean(prefs.document_status_alerts);
  }
  if (category === "agent_report_completion") {
    return Boolean(prefs.agent_completion_alerts);
  }
  return true;
}
