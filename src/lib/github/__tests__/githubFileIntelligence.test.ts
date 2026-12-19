import test from "node:test";
import assert from "node:assert/strict";

import { API_BASE_URL, ApiError, configureApiAuth } from "@/lib/api/client";
import {
  cancelGitHubRepositorySync,
  fetchGitHubDependencies,
  fetchGitHubDependencySummary,
  fetchGitHubRepositoryFileContent,
  fetchGitHubRepositoryFileDetail,
  fetchGitHubRepositoryFiles,
  fetchGitHubRepositoryTree,
  fetchGitHubVulnerabilities,
  fetchGitHubVulnerabilitySummary,
  getGitHubRepositorySyncStatus,
  triggerGitHubDependencyAnalysis,
  triggerGitHubRepositorySync,
  triggerGitHubVulnerabilityScan,
} from "@/lib/api/github";
import {
  formatGitHubSyncPhaseLabel,
  formatGitHubSyncStatusDisplay,
  formatVulnerabilityScanStatusDisplay,
  getBreadcrumbSegments,
  getClassificationRoleTags,
  getFileBaseName,
  isGitHubRepoSyncActive,
  isLikelyContentReadableFile,
  isSafeHttpsUrl,
  parseGitHubFileApiError,
  parseGitHubSecurityApiError,
} from "@/lib/github/githubHelpers";

test("Stage 2D-3 API helpers construct clean URLs without duplicate /api/v1 and pass query params and signal", async () => {
  const originalFetch = globalThis.fetch;
  const captured: Array<{ url: string; method?: string; signal?: AbortSignal | null }> = [];

  configureApiAuth({
    getAccessToken: () => "test-access-token",
    refreshAccessToken: async () => null,
    onSessionExpired: () => {},
  });

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    captured.push({ url, method: init?.method, signal: init?.signal ?? null });
    return new Response(
      JSON.stringify({
        repository_id: "repo-1",
        has_source_snapshot: true,
        sync_id: "sync-1",
        commit_sha: "abc1234",
        branch: "main",
        sync_scope: "full_pipeline",
        classification_run_id: "run-1",
        classifier_version: "stage2c-v1",
        total: 0,
        limit: 25,
        offset: 0,
        items: [],
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  }) as typeof fetch;

  const controller = new AbortController();

  try {
    await fetchGitHubRepositoryFiles(
      "repo-1",
      {
        sync_id: "sync-1",
        dir_path: "src/components",
        search: "helper",
        language: "TypeScript",
        category: "source",
        is_generated: false,
        is_test: true,
        sort_by: "size_bytes",
        sort_order: "desc",
        limit: 25,
        offset: 50,
      },
      { signal: controller.signal }
    );

    await fetchGitHubRepositoryTree(
      "repo-1",
      { sync_id: "sync-1", dir_path: "src" },
      { signal: controller.signal }
    );

    await fetchGitHubRepositoryFileDetail(
      "repo-1",
      "file-9",
      { sync_id: "sync-1" },
      { signal: controller.signal }
    );

    await fetchGitHubRepositoryFileContent(
      "repo-1",
      "file-9",
      { sync_id: "sync-1", max_bytes: 131072 },
      { signal: controller.signal }
    );

    assert.equal(captured.length, 4);
    for (const req of captured) {
      assert.equal(req.method, "GET");
      assert.equal(req.signal, controller.signal);
      assert.ok(req.url.startsWith(API_BASE_URL));
      assert.ok(!req.url.includes("/api/v1/api/v1"), `Duplicate /api/v1 detected in ${req.url}`);
    }

    const filesUrl = new URL(captured[0].url);
    assert.equal(filesUrl.pathname, "/api/v1/github/repositories/repo-1/files");
    assert.equal(filesUrl.searchParams.get("sync_id"), "sync-1");
    assert.equal(filesUrl.searchParams.get("dir_path"), "src/components");
    assert.equal(filesUrl.searchParams.get("search"), "helper");
    assert.equal(filesUrl.searchParams.get("language"), "TypeScript");
    assert.equal(filesUrl.searchParams.get("category"), "source");
    assert.equal(filesUrl.searchParams.get("is_generated"), "false");
    assert.equal(filesUrl.searchParams.get("is_test"), "true");
    assert.equal(filesUrl.searchParams.get("sort_by"), "size_bytes");
    assert.equal(filesUrl.searchParams.get("sort_order"), "desc");
    assert.equal(filesUrl.searchParams.get("limit"), "25");
    assert.equal(filesUrl.searchParams.get("offset"), "50");

    const treeUrl = new URL(captured[1].url);
    assert.equal(treeUrl.pathname, "/api/v1/github/repositories/repo-1/tree");
    assert.equal(treeUrl.searchParams.get("sync_id"), "sync-1");
    assert.equal(treeUrl.searchParams.get("dir_path"), "src");

    const detailUrl = new URL(captured[2].url);
    assert.equal(detailUrl.pathname, "/api/v1/github/repositories/repo-1/files/file-9");
    assert.equal(detailUrl.searchParams.get("sync_id"), "sync-1");

    const contentUrl = new URL(captured[3].url);
    assert.equal(contentUrl.pathname, "/api/v1/github/repositories/repo-1/files/file-9/content");
    assert.equal(contentUrl.searchParams.get("sync_id"), "sync-1");
    assert.equal(contentUrl.searchParams.get("max_bytes"), "131072");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("apiFetch extracts Stage 2D GitHub error headers into ApiError and retries once after 401 refresh", async () => {
  const originalFetch = globalThis.fetch;
  let accessToken = "expired-token";
  let refreshCount = 0;

  configureApiAuth({
    getAccessToken: () => accessToken,
    refreshAccessToken: async () => {
      refreshCount += 1;
      accessToken = "fresh-token";
      return "fresh-token";
    },
    onSessionExpired: () => {},
  });

  // Case 1: 429 rate-limit headers
  globalThis.fetch = (async () =>
    new Response(JSON.stringify({ detail: "Too many file content reads." }), {
      status: 429,
      headers: {
        "Content-Type": "application/json",
        "Retry-After": "12",
        "X-GitHub-Error-Code": "GITHUB_CONTENT_RATE_LIMITED",
      },
    })) as typeof fetch;

  try {
    await assert.rejects(
      () => fetchGitHubRepositoryFileContent("repo-1", "file-1"),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.status, 429);
        assert.equal(err.code, "GITHUB_CONTENT_RATE_LIMITED");
        assert.equal(err.retryAfterSeconds, 12);
        return true;
      }
    );

    // Case 2: 409 GITHUB_SNAPSHOT_CHANGED with active sync header
    globalThis.fetch = (async () =>
      new Response(JSON.stringify({ detail: "Snapshot changed active_sync_id=11111111-1111-1111-1111-111111111111" }), {
        status: 409,
        headers: {
          "Content-Type": "application/json",
          "X-GitHub-Error-Code": "GITHUB_SNAPSHOT_CHANGED",
          "X-GitHub-Active-Sync-Id": "11111111-1111-1111-1111-111111111111",
        },
      })) as typeof fetch;

    await assert.rejects(
      () => fetchGitHubRepositoryFiles("repo-1", { sync_id: "00000000-0000-0000-0000-000000000000" }),
      (err: unknown) => {
        assert.ok(err instanceof ApiError);
        assert.equal(err.status, 409);
        assert.equal(err.code, "GITHUB_SNAPSHOT_CHANGED");
        assert.equal(err.activeSyncId, "11111111-1111-1111-1111-111111111111");
        return true;
      }
    );

    // Case 3: 401 refresh and retry
    let attempts = 0;
    globalThis.fetch = (async (_input: RequestInfo | URL, init?: RequestInit) => {
      attempts += 1;
      const authHeader = new Headers(init?.headers).get("Authorization");
      if (attempts === 1) {
        assert.equal(authHeader, "Bearer expired-token");
        return new Response(JSON.stringify({ detail: "Unauthorized" }), { status: 401 });
      }
      assert.equal(authHeader, "Bearer fresh-token");
      return new Response(
        JSON.stringify({
          repository_id: "repo-1",
          has_source_snapshot: false,
          sync_id: null,
          commit_sha: null,
          branch: null,
          sync_scope: null,
          classification_run_id: null,
          classifier_version: null,
          total: 0,
          limit: 25,
          offset: 0,
          items: [],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      );
    }) as typeof fetch;

    const refreshedRes = await fetchGitHubRepositoryFiles("repo-1");
    assert.equal(refreshCount, 1);
    assert.equal(attempts, 2);
    assert.equal(refreshedRes.has_source_snapshot, false);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("parseGitHubFileApiError maps all Stage 2D error variants accurately", () => {
  const snapshotChanged = parseGitHubFileApiError(
    new ApiError("stale", 409, "GITHUB_SNAPSHOT_CHANGED", {
      activeSyncId: "22222222-2222-2222-2222-222222222222",
    })
  );
  assert.equal(snapshotChanged.kind, "snapshot_changed");
  assert.equal(snapshotChanged.activeSyncId, "22222222-2222-2222-2222-222222222222");

  const rateLimited = parseGitHubFileApiError(
    new ApiError("slow down", 429, "RATE_LIMITED", { retryAfterSeconds: 1 })
  );
  assert.equal(rateLimited.kind, "rate_limited");
  assert.equal(rateLimited.retryAfterSeconds, 1);
  assert.match(rateLimited.message, /1 second\./);

  const unsupportedEncoding = parseGitHubFileApiError(
    new ApiError("latin1", 415, "GITHUB_UNSUPPORTED_ENCODING")
  );
  assert.equal(unsupportedEncoding.kind, "unsupported_encoding");

  const invalidPath = parseGitHubFileApiError(
    new ApiError("bad dir", 422, "GITHUB_INVALID_PATH")
  );
  assert.equal(invalidPath.kind, "invalid_path");

  const fileUnavailable = parseGitHubFileApiError(
    new ApiError("binary", 422, "GITHUB_FILE_CONTENT_UNAVAILABLE")
  );
  assert.equal(fileUnavailable.kind, "file_unavailable");

  const contentUnavailable = parseGitHubFileApiError(
    new ApiError("missing blob", 409, "GITHUB_CONTENT_UNAVAILABLE")
  );
  assert.equal(contentUnavailable.kind, "content_unavailable");

  const notFound = parseGitHubFileApiError(new ApiError("missing", 404, "NOT_FOUND"));
  assert.equal(notFound.kind, "not_found");

  const network = parseGitHubFileApiError(new ApiError("offline", 0, "NETWORK_ERROR"));
  assert.equal(network.kind, "network");

  const generic = parseGitHubFileApiError(new Error("boom"));
  assert.equal(generic.kind, "server");
});

test("GitHub path, readability, and classification tag helpers behave deterministically", () => {
  assert.deepEqual(getBreadcrumbSegments(""), []);
  assert.deepEqual(getBreadcrumbSegments("src/lib/github"), [
    { label: "src", path: "src" },
    { label: "lib", path: "src/lib" },
    { label: "github", path: "src/lib/github" },
  ]);

  assert.equal(getFileBaseName("README.md"), "README.md");
  assert.equal(getFileBaseName("src/components/App.tsx"), "App.tsx");

  assert.equal(
    isLikelyContentReadableFile({
      retrieval_status: "retrieved",
      redaction_status: "clean",
      is_binary: false,
      is_symlink: false,
      is_submodule: false,
    }),
    true
  );
  assert.equal(
    isLikelyContentReadableFile({
      retrieval_status: "retrieved",
      redaction_status: "redacted",
      is_binary: false,
      is_symlink: false,
      is_submodule: false,
    }),
    true
  );
  assert.equal(
    isLikelyContentReadableFile({
      retrieval_status: "skipped",
      redaction_status: "clean",
      is_binary: false,
      is_symlink: false,
      is_submodule: false,
    }),
    false
  );
  assert.equal(
    isLikelyContentReadableFile({
      retrieval_status: "retrieved",
      redaction_status: "clean",
      is_binary: true,
      is_symlink: false,
      is_submodule: false,
    }),
    false
  );

  assert.deepEqual(getClassificationRoleTags(null), []);
  assert.deepEqual(
    getClassificationRoleTags({
      classification_status: "classified",
      language: "TypeScript",
      category: "test",
      is_test: true,
      is_config: true,
      is_infrastructure: false,
      is_documentation: false,
      is_build: false,
      is_manifest: false,
      is_generated: true,
      detection_method: "extension",
      confidence: "high",
    }),
    ["Test", "Config", "Generated"]
  );
});

test("GitHub sync trigger, status, and cancel API helpers hit exact backend paths", async () => {
  const originalFetch = globalThis.fetch;
  const captured: Array<{ url: string; method?: string; body?: string | null }> = [];

  configureApiAuth({
    getAccessToken: () => "test-token",
    refreshAccessToken: async () => null,
    onSessionExpired: () => {},
  });

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    captured.push({
      url,
      method: init?.method,
      body: typeof init?.body === "string" ? init.body : null,
    });
    return new Response(
      JSON.stringify({
        id: "job-1",
        repository_id: "repo-1",
        job_scope: "full_pipeline",
        sync_mode: "auto",
        status: "queued",
        cancel_requested: false,
        attempt_count: 0,
        max_attempts: 3,
        progress_phase: "queued",
        progress_total: 0,
        progress_completed: 0,
        error_code: null,
        error_message: null,
        created_at: "2026-12-11T00:00:00Z",
        started_at: null,
        completed_at: null,
      }),
      { status: 202, headers: { "Content-Type": "application/json" } }
    );
  }) as typeof fetch;

  try {
    await triggerGitHubRepositorySync("repo-1");
    await getGitHubRepositorySyncStatus("repo-1");
    await cancelGitHubRepositorySync("repo-1");

    assert.equal(captured.length, 3);
    assert.equal(new URL(captured[0].url).pathname, "/api/v1/github/repositories/repo-1/sync");
    assert.equal(captured[0].method, "POST");
    assert.deepEqual(JSON.parse(captured[0].body || "{}"), {
      mode: "auto",
      scope: "full_pipeline",
    });

    assert.equal(new URL(captured[1].url).pathname, "/api/v1/github/repositories/repo-1/sync-status");
    assert.equal(captured[1].method, "GET");

    assert.equal(new URL(captured[2].url).pathname, "/api/v1/github/repositories/repo-1/sync/cancel");
    assert.equal(captured[2].method, "POST");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("GitHub sync status and progress helpers format active, retrying, failed, and indexed states accurately", () => {
  assert.equal(formatGitHubSyncPhaseLabel("classifying_files"), "Finalizing");
  assert.equal(formatGitHubSyncPhaseLabel("discovering"), "Discovering");
  assert.equal(formatGitHubSyncPhaseLabel("retrieving"), "Retrieving");
  assert.equal(formatGitHubSyncPhaseLabel("scanning_and_redacting"), "Scanning and redacting");
  assert.equal(formatGitHubSyncPhaseLabel("verifying"), "Verifying");
  assert.equal(formatGitHubSyncPhaseLabel("finalizing"), "Finalizing");
  assert.equal(formatGitHubSyncPhaseLabel("retrying"), "Retrying");

  const notSynced = formatGitHubSyncStatusDisplay({
    is_accessible: true,
    sync_status: "not_synced",
    intelligence_level: "none",
    last_sync_error_code: null,
  });
  assert.equal(notSynced.label, "Not Synced");
  assert.equal(notSynced.isActive, false);
  assert.equal(notSynced.canSync, true);
  assert.equal(notSynced.isRetry, false);

  const activeDetail = {
    repository_id: "repo-1",
    active_sync_id: null,
    sync_status: "synchronizing",
    intelligence_level: "none",
    is_accessible: true,
    last_synced_at: null,
    last_synced_commit_sha: null,
    last_synced_tree_sha: null,
    last_sync_error_code: null,
    sync_summary: {
      files_discovered: 20,
      files_retrieved: 7,
      files_clean: 5,
      files_redacted: 1,
      binary_assets_processed: 1,
      files_remaining: 13,
    },
    active_job: {
      id: "job-1",
      repository_id: "repo-1",
      job_scope: "full_pipeline",
      sync_mode: "auto",
      status: "processing",
      cancel_requested: false,
      attempt_count: 1,
      max_attempts: 3,
      progress_phase: "retrieving_sources",
      progress_total: 20,
      progress_completed: 7,
      error_code: null,
      error_message: null,
      created_at: "2026-12-11T00:00:00Z",
      started_at: "2026-12-11T00:00:01Z",
      completed_at: null,
    },
    latest_job: null,
  };
  assert.equal(isGitHubRepoSyncActive({ sync_status: "not_synced" }, activeDetail), true);
  const syncing = formatGitHubSyncStatusDisplay(
    { is_accessible: true, sync_status: "synchronizing", intelligence_level: "none", last_sync_error_code: null },
    activeDetail
  );
  assert.equal(syncing.label, "Syncing");
  assert.equal(syncing.isActive, true);
  assert.equal(syncing.canSync, false);
  assert.equal(syncing.progressText, "Retrieving (7/20)");
  assert.equal(
    syncing.summaryText,
    "7/20 retrieved · 5 clean · 1 redacted · 1 binary · 13 remaining"
  );

  const retrying = formatGitHubSyncStatusDisplay(
    { is_accessible: true, sync_status: "retrying", intelligence_level: "none", last_sync_error_code: "GITHUB_RATE_LIMITED" },
    {
      ...activeDetail,
      sync_status: "retrying",
      sync_summary: {
        files_discovered: 20,
        files_retrieved: 7,
        files_retrying: 2,
        files_remaining: 13,
      },
      active_job: {
        ...activeDetail.active_job,
        status: "queued",
        attempt_count: 2,
        progress_phase: "retrying",
        error_code: "GITHUB_RATE_LIMITED",
        error_message: "Temporary upstream limit hit; retrying automatically.",
      },
    }
  );
  assert.equal(isGitHubRepoSyncActive({ sync_status: "retrying" }), true);
  assert.equal(retrying.label, "Retrying");
  assert.equal(retrying.tone, "warning");
  assert.equal(retrying.isActive, true);
  assert.equal(retrying.summaryText, "7/20 retrieved · 2 retrying · 13 remaining");

  const failed = formatGitHubSyncStatusDisplay(
    { is_accessible: true, sync_status: "failed", intelligence_level: "none", last_sync_error_code: "GITHUB_RATE_LIMITED" },
    {
      ...activeDetail,
      sync_status: "failed",
      active_job: null,
      latest_job: {
        ...activeDetail.active_job,
        status: "failed",
        progress_phase: "retrieving_sources",
        error_code: "GITHUB_RATE_LIMITED",
        error_message: "GitHub API rate limit reached.",
      },
    }
  );
  assert.equal(failed.label, "Sync Failed");
  assert.equal(failed.isRetry, true);
  assert.equal(failed.canSync, true);
  assert.equal(failed.errorText, "GitHub API rate limit reached.");

  const legacyPartialRejected = formatGitHubSyncStatusDisplay(
    { is_accessible: true, sync_status: "partially_completed", intelligence_level: "classified", last_sync_error_code: null },
    {
      ...activeDetail,
      active_sync_id: "sync-partial",
      sync_status: "partially_completed",
      intelligence_level: "classified",
      sync_summary: { files_discovered: 20, files_retrieved: 18, files_quarantined: 2 },
      active_job: null,
      latest_job: {
        ...activeDetail.active_job,
        status: "completed",
        progress_phase: "completed",
      },
    }
  );
  assert.equal(legacyPartialRejected.label, "Sync Failed");
  assert.equal(legacyPartialRejected.tone, "error");
  assert.equal(legacyPartialRejected.isRetry, true);

  const indexed = formatGitHubSyncStatusDisplay(
    { is_accessible: true, sync_status: "sources_retrieved", intelligence_level: "classified", last_sync_error_code: null },
    {
      ...activeDetail,
      active_sync_id: "sync-1",
      sync_status: "sources_retrieved",
      intelligence_level: "classified",
      sync_summary: {
        files_discovered: 40,
        files_retrieved: 35,
        files_clean: 30,
        files_redacted: 2,
        binary_assets_processed: 3,
        files_skipped: 5,
      },
      active_job: null,
      latest_job: { ...activeDetail.active_job, status: "completed", progress_phase: "completed" },
    }
  );
  assert.equal(indexed.label, "Indexed");
  assert.equal(indexed.tone, "success");
  assert.equal(
    indexed.summaryText,
    "35/40 retrieved · 30 clean · 2 redacted · 3 binary · 5 policy skipped"
  );
});

test("Stage 3C and 3D dependency and vulnerability API helpers build exact routes and query parameters", async () => {
  const originalFetch = globalThis.fetch;
  const captured: Array<{ url: string; method?: string; body?: string | null; signal?: AbortSignal | null }> = [];

  configureApiAuth({
    getAccessToken: () => "test-token",
    refreshAccessToken: async () => null,
    onSessionExpired: () => {},
  });

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    captured.push({
      url,
      method: init?.method,
      body: typeof init?.body === "string" ? init.body : null,
      signal: init?.signal ?? null,
    });
    return new Response(JSON.stringify({ ok: true, items: [], total: 0 }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;

  const controller = new AbortController();

  try {
    await triggerGitHubDependencyAnalysis("repo-1", { force: true });
    await fetchGitHubDependencySummary("repo-1", { sync_id: "sync-1" }, { signal: controller.signal });
    await fetchGitHubDependencies(
      "repo-1",
      {
        sync_id: "sync-1",
        ecosystem: "npm",
        depth: "direct",
        search: "next",
        sort_by: "package_name",
        sort_order: "asc",
        limit: 25,
        offset: 0,
      },
      { signal: controller.signal }
    );
    await triggerGitHubVulnerabilityScan("repo-1", { force: true, force_refresh: true });
    await fetchGitHubVulnerabilitySummary("repo-1", { sync_id: "sync-1" }, { signal: controller.signal });
    await fetchGitHubVulnerabilities(
      "repo-1",
      {
        sync_id: "sync-1",
        severity: "CRITICAL",
        ecosystem: "npm",
        package: "next",
        vuln_id: "CVE-2025",
        sort_by: "severity",
        sort_order: "desc",
        limit: 25,
        offset: 25,
      },
      { signal: controller.signal }
    );

    assert.equal(captured.length, 6);
    assert.equal(new URL(captured[0].url).pathname, "/api/v1/github/repositories/repo-1/dependencies/analyze");
    assert.equal(captured[0].method, "POST");
    assert.deepEqual(JSON.parse(captured[0].body || "{}"), { force: true });

    const depSummaryUrl = new URL(captured[1].url);
    assert.equal(depSummaryUrl.pathname, "/api/v1/github/repositories/repo-1/dependencies/summary");
    assert.equal(depSummaryUrl.searchParams.get("sync_id"), "sync-1");
    assert.equal(captured[1].signal, controller.signal);

    const depsUrl = new URL(captured[2].url);
    assert.equal(depsUrl.pathname, "/api/v1/github/repositories/repo-1/dependencies");
    assert.equal(depsUrl.searchParams.get("ecosystem"), "npm");
    assert.equal(depsUrl.searchParams.get("depth"), "direct");
    assert.equal(depsUrl.searchParams.get("search"), "next");
    assert.equal(depsUrl.searchParams.get("sort_by"), "package_name");

    assert.equal(new URL(captured[3].url).pathname, "/api/v1/github/repositories/repo-1/vulnerabilities/scan");
    assert.equal(captured[3].method, "POST");
    assert.deepEqual(JSON.parse(captured[3].body || "{}"), { force: true, force_refresh: true });

    const vulnSummaryUrl = new URL(captured[4].url);
    assert.equal(vulnSummaryUrl.pathname, "/api/v1/github/repositories/repo-1/vulnerabilities/summary");
    assert.equal(vulnSummaryUrl.searchParams.get("sync_id"), "sync-1");

    const vulnsUrl = new URL(captured[5].url);
    assert.equal(vulnsUrl.pathname, "/api/v1/github/repositories/repo-1/vulnerabilities");
    assert.equal(vulnsUrl.searchParams.get("severity"), "CRITICAL");
    assert.equal(vulnsUrl.searchParams.get("ecosystem"), "npm");
    assert.equal(vulnsUrl.searchParams.get("package"), "next");
    assert.equal(vulnsUrl.searchParams.get("vuln_id"), "CVE-2025");
    assert.equal(vulnsUrl.searchParams.get("sort_by"), "severity");
    assert.equal(vulnsUrl.searchParams.get("sort_order"), "desc");
    assert.equal(vulnsUrl.searchParams.get("offset"), "25");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Stage 3E HTTPS reference validation, error parsing, and scan status formatting handle all states", () => {
  assert.equal(isSafeHttpsUrl("https://osv.dev/vulnerability/GHSA-1234"), true);
  assert.equal(isSafeHttpsUrl("https://nvd.nist.gov/vuln/detail/CVE-2024-0001"), true);
  assert.equal(isSafeHttpsUrl("http://insecure.example.com/advisory"), false);
  assert.equal(isSafeHttpsUrl("javascript:alert(1)"), false);
  assert.equal(isSafeHttpsUrl("data:text/html,<script>alert(1)</script>"), false);
  assert.equal(isSafeHttpsUrl("https://user:pass@example.com"), false);
  assert.equal(isSafeHttpsUrl(""), false);
  assert.equal(isSafeHttpsUrl(null), false);

  assert.equal(
    parseGitHubSecurityApiError(new ApiError("missing deps", 409, "GITHUB_VULN_REQUIRES_DEPENDENCIES")).kind,
    "requires_dependencies"
  );
  assert.equal(
    parseGitHubSecurityApiError(new ApiError("already scanned", 409, "GITHUB_VULN_ALREADY_SCANNED")).kind,
    "already_scanned"
  );
  assert.equal(
    parseGitHubSecurityApiError(new ApiError("missing src", 409, "GITHUB_DEPENDENCY_REQUIRES_SOURCES")).kind,
    "requires_sources"
  );
  assert.equal(
    parseGitHubSecurityApiError(
      new ApiError("stale", 409, "GITHUB_SNAPSHOT_CHANGED", { activeSyncId: "sync-99" })
    ).activeSyncId,
    "sync-99"
  );

  const baseSummary = {
    repository_id: "repo-1",
    has_source_snapshot: true,
    has_dependency_run: true,
    scanned: false,
    sync_id: "sync-1",
    dependency_run_id: "dep-1",
    commit_sha: "abc1234",
    scan_id: null,
    scan_status: "not_scanned",
    scanner_version: "osv-v1",
    scan_started_at: null,
    scan_completed_at: null,
    latest_scan: null,
    total_dependencies_count: 100,
    eligible_exact_dependencies_count: 90,
    unique_package_versions_count: 85,
    scanned_package_versions_count: 85,
    skipped_dependencies_count: 10,
    cache_hits_count: 0,
    osv_queries_executed_count: 0,
    skip_reason_counts: { unresolved_version: 10 },
    total_findings_count: 0,
    severity_counts: { critical: 0, high: 0, medium: 0, low: 0, unknown: 0 },
    warnings: [],
  };

  const notScanned = formatVulnerabilityScanStatusDisplay(baseSummary, null, false);
  assert.equal(notScanned.label, "Not Scanned");
  assert.equal(notScanned.tone, "neutral");
  assert.equal(notScanned.canScan, true);

  const clean = formatVulnerabilityScanStatusDisplay(
    { ...baseSummary, scanned: true, scan_id: "scan-1", scan_status: "completed" },
    null,
    false
  );
  assert.equal(clean.label, "Clean");
  assert.equal(clean.tone, "success");

  const withFindings = formatVulnerabilityScanStatusDisplay(
    { ...baseSummary, scanned: true, scan_id: "scan-1", scan_status: "completed", total_findings_count: 4 },
    null,
    false
  );
  assert.equal(withFindings.label, "4 Findings");
  assert.equal(withFindings.tone, "warning");

  const warnings = formatVulnerabilityScanStatusDisplay(
    {
      ...baseSummary,
      scanned: true,
      scan_id: "scan-1",
      scan_status: "completed_with_warnings",
      warnings: ["Partial OSV batch failure"],
    },
    null,
    false
  );
  assert.equal(warnings.label, "Completed with Warnings");
  assert.equal(warnings.isRetry, true);

  const activeVulnJob = formatVulnerabilityScanStatusDisplay(
    baseSummary,
    {
      id: "job-v1",
      repository_id: "repo-1",
      job_scope: "vulnerability_scan",
      sync_mode: "auto",
      status: "processing",
      cancel_requested: false,
      attempt_count: 1,
      max_attempts: 3,
      progress_phase: "querying_osv",
      progress_total: 20,
      progress_completed: 10,
      error_code: null,
      error_message: null,
      created_at: "2026-12-12T00:00:00Z",
      started_at: "2026-12-12T00:00:01Z",
      completed_at: null,
    },
    false
  );
  assert.equal(activeVulnJob.isActive, true);
  assert.equal(activeVulnJob.progressText, "Querying OSV advisories (10/20)");
});
