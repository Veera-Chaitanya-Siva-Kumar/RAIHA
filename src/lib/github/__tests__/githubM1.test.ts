import assert from "node:assert/strict";
import test from "node:test";
import { API_BASE_URL, ApiError, configureApiAuth } from "@/lib/api/client";
import {
  disconnectGitHub,
  fetchGitHubConnection,
  fetchRegisteredGitHubRepositories,
  fetchRemoteGitHubRepositories,
  removeRegisteredGitHubRepository,
  selectGitHubRepository,
  startGitHubOAuth,
} from "@/lib/api/github";
import type { ApiGitHubRepository } from "@/lib/api/types";
import {
  filterRegisteredRepositories,
  formatGitHubPermissions,
  isSafeGitHubHtmlUrl,
  parseGitHubOAuthCallbackParams,
} from "@/lib/github/githubHelpers";

test("parseGitHubOAuthCallbackParams parses connected, error reasons, and absent status", () => {
  const connected = parseGitHubOAuthCallbackParams(
    new URLSearchParams("github_status=connected")
  );
  assert.equal(connected.status, "connected");
  assert.ok(connected.message?.includes("read-only"));

  const denied = parseGitHubOAuthCallbackParams(
    new URLSearchParams("github_status=error&reason=access_denied")
  );
  assert.equal(denied.status, "error");
  assert.equal(denied.reason, "access_denied");
  assert.ok(denied.message?.includes("cancelled"));

  const expired = parseGitHubOAuthCallbackParams(
    new URLSearchParams("github_status=error&reason=invalid_or_expired_state")
  );
  assert.equal(expired.status, "error");
  assert.ok(expired.message?.includes("expired"));

  const none = parseGitHubOAuthCallbackParams(new URLSearchParams(""));
  assert.equal(none.status, null);
});

test("formatGitHubPermissions renders least-privilege labels without exposing raw secrets", () => {
  const labels = formatGitHubPermissions({
    metadata: "read",
    contents: "read",
    installation_count: 1,
  });
  assert.deepEqual(labels, ["Metadata: Read-only", "Contents: Read-only"]);
  assert.deepEqual(formatGitHubPermissions(undefined), []);
});

test("filterRegisteredRepositories and isSafeGitHubHtmlUrl enforce filters and safe URLs", () => {
  const repos: ApiGitHubRepository[] = [
    {
      id: "1",
      github_repo_id: 101,
      full_name: "acme/raiha-core",
      owner_login: "acme",
      name: "raiha-core",
      description: "Core enterprise AI system",
      html_url: "https://github.com/acme/raiha-core",
      default_branch: "main",
      is_private: true,
      primary_language: "Python",
      visibility: "private",
      is_accessible: true,
      created_at: "2026-12-11T00:00:00Z",
      updated_at: "2026-12-11T00:00:00Z",
    },
    {
      id: "2",
      github_repo_id: 102,
      full_name: "acme/raiha-docs",
      owner_login: "acme",
      name: "raiha-docs",
      description: "Public documentation site",
      html_url: "https://github.com/acme/raiha-docs",
      default_branch: "main",
      is_private: false,
      primary_language: "TypeScript",
      visibility: "public",
      is_accessible: true,
      created_at: "2026-12-11T00:00:00Z",
      updated_at: "2026-12-11T00:00:00Z",
    },
  ];

  assert.equal(filterRegisteredRepositories(repos, "", "all").length, 2);
  assert.equal(filterRegisteredRepositories(repos, "", "private").length, 1);
  assert.equal(filterRegisteredRepositories(repos, "typescript", "all").length, 1);
  assert.equal(filterRegisteredRepositories(repos, "nonexistent", "all").length, 0);

  assert.equal(isSafeGitHubHtmlUrl("https://github.com/acme/raiha-core"), true);
  assert.equal(isSafeGitHubHtmlUrl("javascript:alert(1)"), false);
  assert.equal(isSafeGitHubHtmlUrl("https://evil.example.com/acme/repo"), false);
});

test("GitHub API client calls endpoints, handles 401 token refresh, duplicates, and disconnect", async () => {
  const originalFetch = globalThis.fetch;
  let currentToken: string | null = "initial-jwt";
  const calls: Array<{ url: string; method: string; auth: string | null }> = [];

  configureApiAuth({
    getAccessToken: () => currentToken,
    refreshAccessToken: async () => {
      currentToken = "refreshed-jwt";
      return "refreshed-jwt";
    },
    onSessionExpired: () => {
      currentToken = null;
    },
  });

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method || "GET").toUpperCase();
    const headers = new Headers(init?.headers);
    const auth = headers.get("Authorization");
    calls.push({ url, method, auth });

    // Assert exact URL formation with zero duplicate /api/v1 prefix
    assert.equal(
      url.includes("/api/v1/api/v1/"),
      false,
      `Duplicate /api/v1 prefix detected in URL: ${url}`
    );

    // Simulate single expired JWT triggering seamless single-flight refresh on /connection
    if (url === `${API_BASE_URL}/github/connection` && method === "GET") {
      if (auth === "Bearer initial-jwt") {
        return new Response(JSON.stringify({ detail: "Expired" }), { status: 401 });
      }
      return new Response(
        JSON.stringify({
          connected: true,
          github_username: "octo-dev",
          github_user_id: 99,
          avatar_url: null,
          auth_provider: "github_app",
          installation_id: 123,
          permissions: { metadata: "read", contents: "read" },
          connected_at: "2026-12-11T00:00:00Z",
          token_expires_at: "2026-12-11T08:00:00Z",
          reconnect_required: false,
          app_install_url: null,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }

    if (url === `${API_BASE_URL}/github/oauth/start` && method === "POST") {
      return new Response(
        JSON.stringify({
          authorize_url: "https://github.com/login/oauth/authorize?state=xyz",
          expires_at: "2026-12-11T00:10:00Z",
          auth_provider: "github_app",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }

    if (url.startsWith(`${API_BASE_URL}/github/remote-repositories`) && method === "GET") {
      return new Response(
        JSON.stringify({
          items: [
            {
              github_repo_id: 101,
              full_name: "acme/raiha-core",
              owner_login: "acme",
              name: "raiha-core",
              description: "Core AI",
              html_url: "https://github.com/acme/raiha-core",
              default_branch: "main",
              is_private: true,
              primary_language: "Python",
              visibility: "private",
              already_imported: false,
            },
          ],
          page: 1,
          per_page: 10,
          total: 1,
          has_next: false,
          installation_count: 1,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }

    if (url === `${API_BASE_URL}/github/repositories` && method === "POST") {
      const body = JSON.parse(String(init?.body || "{}")) as { full_name?: string };
      if (body.full_name === "acme/duplicate") {
        return new Response(
          JSON.stringify({ detail: "This GitHub repository is already registered." }),
          { status: 409, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response(
        JSON.stringify({
          id: "repo-uuid-1",
          github_repo_id: 101,
          full_name: body.full_name,
          owner_login: "acme",
          name: "raiha-core",
          description: "Core AI",
          html_url: "https://github.com/acme/raiha-core",
          default_branch: "main",
          is_private: true,
          primary_language: "Python",
          visibility: "private",
          is_accessible: true,
          created_at: "2026-12-11T00:00:00Z",
          updated_at: "2026-12-11T00:00:00Z",
        }),
        { status: 201, headers: { "Content-Type": "application/json" } }
      );
    }

    if (url === `${API_BASE_URL}/github/repositories` && method === "GET") {
      return new Response(JSON.stringify({ items: [], total: 0 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }

    if (url === `${API_BASE_URL}/github/repositories/repo-uuid-1` && method === "DELETE") {
      return new Response(null, { status: 204 });
    }

    if (url === `${API_BASE_URL}/github/connection` && method === "DELETE") {
      return new Response(null, { status: 204 });
    }

    return new Response("Not Found", { status: 404 });
  }) as typeof fetch;

  try {
    const conn = await fetchGitHubConnection();
    assert.equal(conn.connected, true);
    assert.equal(conn.github_username, "octo-dev");
    assert.equal(calls.length, 2);
    assert.equal(calls[1].auth, "Bearer refreshed-jwt");

    const oauth = await startGitHubOAuth();
    assert.ok(oauth.authorize_url.includes("github.com/login/oauth/authorize"));

    const remote = await fetchRemoteGitHubRepositories({ page: 1, per_page: 10, search: "raiha" });
    assert.equal(remote.total, 1);
    assert.ok(calls.at(-1)?.url.includes("search=raiha"));

    const created = await selectGitHubRepository("acme/raiha-core");
    assert.equal(created.id, "repo-uuid-1");

    await assert.rejects(
      () => selectGitHubRepository("acme/duplicate"),
      (err: unknown) => err instanceof ApiError && err.status === 409
    );

    const listed = await fetchRegisteredGitHubRepositories();
    assert.equal(listed.total, 0);

    await removeRegisteredGitHubRepository("repo-uuid-1");
    await disconnectGitHub();

    assert.deepEqual(
      calls.map((c) => `${c.method} ${c.url}`),
      [
        `GET ${API_BASE_URL}/github/connection`,
        `GET ${API_BASE_URL}/github/connection`,
        `POST ${API_BASE_URL}/github/oauth/start`,
        `GET ${API_BASE_URL}/github/remote-repositories?page=1&per_page=10&search=raiha`,
        `POST ${API_BASE_URL}/github/repositories`,
        `POST ${API_BASE_URL}/github/repositories`,
        `GET ${API_BASE_URL}/github/repositories`,
        `DELETE ${API_BASE_URL}/github/repositories/repo-uuid-1`,
        `DELETE ${API_BASE_URL}/github/connection`,
      ]
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});
