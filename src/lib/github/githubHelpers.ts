import type { ApiGitHubRepository } from "@/lib/api/types";

export interface GitHubCallbackBannerResult {
  status: "connected" | "error" | null;
  reason: string | null;
  message: string | null;
}

const CALLBACK_REASON_MESSAGES: Record<string, string> = {
  access_denied: "GitHub authorization was cancelled before granting access.",
  invalid_or_expired_state:
    "The GitHub authorization session expired or was already used. Please try connecting again.",
  invalid_state:
    "Invalid GitHub authorization state. Please initiate the connection again from RAIHA.",
  missing_state: "Missing authorization state parameter from GitHub callback.",
  missing_code: "GitHub did not return an authorization code.",
  github_oauth_exchange_failed:
    "GitHub rejected or failed the authorization code exchange. Please try again.",
};

export function parseGitHubOAuthCallbackParams(params: {
  get(name: string): string | null;
}): GitHubCallbackBannerResult {
  const rawStatus = params.get("github_status");
  if (rawStatus === "connected") {
    return {
      status: "connected",
      reason: null,
      message: "GitHub account connected with read-only App permissions.",
    };
  }
  if (rawStatus === "error") {
    const rawReason = (params.get("reason") || "oauth_failed").trim().toLowerCase();
    const message =
      CALLBACK_REASON_MESSAGES[rawReason] ||
      "Unable to complete GitHub authorization. Please try connecting again.";
    return {
      status: "error",
      reason: rawReason,
      message,
    };
  }
  return { status: null, reason: null, message: null };
}

export function formatGitHubPermissions(
  permissions: Record<string, unknown> | null | undefined
): string[] {
  if (!permissions) return [];
  const labels: string[] = [];
  if (permissions.metadata) {
    labels.push(`Metadata: ${formatAccessLevel(permissions.metadata)}`);
  }
  if (permissions.contents) {
    labels.push(`Contents: ${formatAccessLevel(permissions.contents)}`);
  }
  for (const [key, val] of Object.entries(permissions)) {
    if (key === "metadata" || key === "contents" || key === "installation_count") {
      continue;
    }
    if (typeof val === "string" && val.trim()) {
      const title = key.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
      labels.push(`${title}: ${formatAccessLevel(val)}`);
    }
  }
  return labels;
}

function formatAccessLevel(level: unknown): string {
  const s = String(level || "").toLowerCase();
  if (s === "read") return "Read-only";
  if (s === "write") return "Read & Write";
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : "Configured";
}

export function filterRegisteredRepositories(
  repositories: ApiGitHubRepository[],
  searchQuery: string,
  visibilityFilter: "all" | "private" | "public"
): ApiGitHubRepository[] {
  const needle = searchQuery.trim().toLowerCase();
  return repositories.filter((repo) => {
    if (visibilityFilter === "private" && !repo.is_private) return false;
    if (visibilityFilter === "public" && repo.is_private) return false;
    if (!needle) return true;
    return (
      repo.full_name.toLowerCase().includes(needle) ||
      (repo.description || "").toLowerCase().includes(needle) ||
      (repo.primary_language || "").toLowerCase().includes(needle)
    );
  });
}

export function isSafeGitHubHtmlUrl(url: string | null | undefined): boolean {
  if (!url) return false;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" && parsed.hostname === "github.com";
  } catch {
    return false;
  }
}
