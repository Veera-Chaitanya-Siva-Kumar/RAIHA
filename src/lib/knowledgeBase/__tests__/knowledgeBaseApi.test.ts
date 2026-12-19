import test from "node:test";
import assert from "node:assert/strict";

import { API_BASE_URL, configureApiAuth } from "@/lib/api/client";
import {
  fetchDocumentChunksApi,
  fetchKnowledgeBaseDocumentExtraction,
  fetchKnowledgeBaseJobs,
  fetchKnowledgeBaseOverview,
  semanticSearchKnowledgeBase,
} from "@/lib/api/knowledgeBase";

test("Knowledge Base API helpers construct exact endpoints, query params, bodies, and AbortSignals", async () => {
  const originalFetch = globalThis.fetch;
  const captured: Array<{
    url: string;
    method?: string;
    body?: string | null;
    signal?: AbortSignal | null;
  }> = [];

  configureApiAuth({
    getAccessToken: () => "test-kb-token",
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
    captured.push({
      url,
      method: init?.method,
      body: typeof init?.body === "string" ? init.body : null,
      signal: init?.signal ?? null,
    });
    return new Response(JSON.stringify({ ok: true, items: [], results: [], total: 0 }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;

  const controller = new AbortController();

  try {
    await fetchKnowledgeBaseOverview({ signal: controller.signal });
    await fetchKnowledgeBaseDocumentExtraction(
      "doc-42",
      { max_chars: 25000 },
      { signal: controller.signal }
    );
    await fetchDocumentChunksApi(
      "doc-42",
      { limit: 10, offset: 20 },
      { signal: controller.signal }
    );
    await fetchKnowledgeBaseJobs(
      { status: "failed", job_type: "extraction", search: "spec", limit: 10, offset: 0 },
      { signal: controller.signal }
    );
    await semanticSearchKnowledgeBase(
      { query: "vector database health", limit: 5, document_id: "doc-42" },
      { signal: controller.signal }
    );

    assert.equal(captured.length, 5);
    for (const req of captured) {
      assert.equal(req.signal, controller.signal);
      assert.ok(req.url.startsWith(API_BASE_URL));
      assert.ok(!req.url.includes("/api/v1/api/v1"));
    }

    assert.equal(new URL(captured[0].url).pathname, "/api/v1/knowledge-base/overview");
    assert.equal(captured[0].method, "GET");

    const extUrl = new URL(captured[1].url);
    assert.equal(extUrl.pathname, "/api/v1/knowledge-base/documents/doc-42/extraction");
    assert.equal(extUrl.searchParams.get("max_chars"), "25000");

    const chunksUrl = new URL(captured[2].url);
    assert.equal(chunksUrl.pathname, "/api/v1/documents/doc-42/chunks");
    assert.equal(chunksUrl.searchParams.get("limit"), "10");
    assert.equal(chunksUrl.searchParams.get("offset"), "20");

    const jobsUrl = new URL(captured[3].url);
    assert.equal(jobsUrl.pathname, "/api/v1/knowledge-base/jobs");
    assert.equal(jobsUrl.searchParams.get("status"), "failed");
    assert.equal(jobsUrl.searchParams.get("job_type"), "extraction");
    assert.equal(jobsUrl.searchParams.get("search"), "spec");

    assert.equal(new URL(captured[4].url).pathname, "/api/v1/search/semantic");
    assert.equal(captured[4].method, "POST");
    assert.deepEqual(JSON.parse(captured[4].body || "{}"), {
      query: "vector database health",
      limit: 5,
      document_id: "doc-42",
    });
  } finally {
    globalThis.fetch = originalFetch;
  }
});
