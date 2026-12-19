import test from "node:test";
import assert from "node:assert/strict";

import { API_BASE_URL, configureApiAuth } from "@/lib/api/client";
import {
  buildSafeReportFilename,
  deleteReportApi,
  exportReportBlob,
  fetchReports,
  fetchReportsDashboard,
  generateReportApi,
  updateReportApi,
} from "@/lib/api/reports";

test("Reports API helpers build clean routes and sanitize export filenames", async () => {
  assert.equal(
    buildSafeReportFilename("../../Q4 Audit: <Brief>?/Report", "pdf"),
    "Q4-Audit-Brief-Report.pdf"
  );
  assert.equal(buildSafeReportFilename("   ", "docx"), "raiha-report.docx");

  const originalFetch = globalThis.fetch;
  const captured: Array<{ url: string; method?: string; body?: string }> = [];

  configureApiAuth({
    getAccessToken: () => "test-report-token",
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
      body: typeof init?.body === "string" ? init.body : undefined,
    });
    if (url.includes("/export/")) {
      return new Response(new Uint8Array([0x25, 0x50, 0x44, 0x46]), {
        status: 200,
        headers: { "Content-Type": "application/pdf" },
      });
    }
    return new Response(JSON.stringify({ items: [], total: 0, id: "rep-1" }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;

  try {
    await fetchReportsDashboard();
    await fetchReports({
      search: "Security",
      category: "document_summary",
      status: "completed",
      sort_order: "asc",
    });
    await generateReportApi({
      title: "Security Audit",
      category: "technical_report",
      document_ids: ["doc-1", "doc-2"],
    });
    await updateReportApi("rep-1", { title: "Security Audit v2" });
    await exportReportBlob("rep-1", "pdf");
    await exportReportBlob("rep-1", "docx");
    await deleteReportApi("rep-1");

    assert.equal(captured.length, 7);
    for (const req of captured) {
      assert.ok(req.url.startsWith(API_BASE_URL));
      assert.ok(!req.url.includes("/api/v1/api/v1"));
    }

    const listUrl = new URL(captured[1].url);
    assert.equal(listUrl.pathname, "/api/v1/reports");
    assert.equal(listUrl.searchParams.get("search"), "Security");
    assert.equal(listUrl.searchParams.get("category"), "document_summary");
    assert.equal(listUrl.searchParams.get("sort_order"), "asc");

    assert.equal(captured[2].method, "POST");
    const generateBody = JSON.parse(captured[2].body ?? "{}") as {
      document_ids?: string[];
    };
    assert.deepEqual(generateBody.document_ids, ["doc-1", "doc-2"]);
    assert.equal(captured[3].method, "PATCH");
    assert.equal(new URL(captured[4].url).pathname, "/api/v1/reports/rep-1/export/pdf");
    assert.equal(new URL(captured[5].url).pathname, "/api/v1/reports/rep-1/export/docx");
    assert.equal(captured[6].method, "DELETE");
  } finally {
    globalThis.fetch = originalFetch;
  }
});
