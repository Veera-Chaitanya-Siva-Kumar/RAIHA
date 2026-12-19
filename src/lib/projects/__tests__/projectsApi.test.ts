import test from "node:test";
import assert from "node:assert/strict";

import { API_BASE_URL, configureApiAuth } from "@/lib/api/client";
import {
  attachDocumentToProjectApi,
  fetchProjects,
  removeDocumentFromProjectApi,
} from "@/lib/api/projects";

test("Projects API helpers build search/sort/association routes without duplicate /api/v1", async () => {
  const originalFetch = globalThis.fetch;
  const captured: Array<{ url: string; method?: string }> = [];

  configureApiAuth({
    getAccessToken: () => "test-proj-token",
    refreshAccessToken: async () => null,
    onSessionExpired: () => {},
  });

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url =
      typeof input === "string"
        ? input
        : input instanceof URL
        ? input.toString()
        : input.url;
    captured.push({ url, method: init?.method });
    return new Response(JSON.stringify({ items: [], total: 0, id: "doc-1" }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;

  try {
    await fetchProjects({
      search: "Aurora",
      sort_by: "updated_at",
      sort_order: "desc",
      limit: 50,
      offset: 0,
    });
    await attachDocumentToProjectApi("proj-1", "doc-9");
    await removeDocumentFromProjectApi("proj-1", "doc-9");

    assert.equal(captured.length, 3);
    for (const req of captured) {
      assert.ok(req.url.startsWith(API_BASE_URL));
      assert.ok(!req.url.includes("/api/v1/api/v1"));
    }

    const listUrl = new URL(captured[0].url);
    assert.equal(listUrl.pathname, "/api/v1/projects");
    assert.equal(listUrl.searchParams.get("search"), "Aurora");
    assert.equal(listUrl.searchParams.get("sort_by"), "updated_at");
    assert.equal(listUrl.searchParams.get("sort_order"), "desc");

    assert.equal(new URL(captured[1].url).pathname, "/api/v1/projects/proj-1/documents/doc-9");
    assert.equal(captured[1].method, "POST");

    assert.equal(new URL(captured[2].url).pathname, "/api/v1/projects/proj-1/documents/doc-9");
    assert.equal(captured[2].method, "DELETE");
  } finally {
    globalThis.fetch = originalFetch;
  }
});
