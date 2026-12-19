import test from "node:test";
import assert from "node:assert/strict";

import { API_BASE_URL, configureApiAuth } from "@/lib/api/client";
import {
  cancelAgentExecutionApi,
  createAgentApi,
  createAgentConversationApi,
  deleteAgentConversationApi,
  executeAgentApi,
  fetchAgentConversationDetail,
  fetchAgentConversations,
  fetchAgentExecutions,
  fetchAgents,
  fetchAgentsDashboard,
  fetchAgentTemplates,
  fetchAiModels,
  fetchAiProviders,
  sendAgentConversationMessageApi,
  streamAgentConversationMessageApi,
  updateAgentApi,
} from "@/lib/api/agents";

test("Agents API helpers construct clean endpoints without duplicate /api/v1", async () => {
  const originalFetch = globalThis.fetch;
  const captured: Array<{ url: string; method?: string }> = [];

  configureApiAuth({
    getAccessToken: () => "test-agent-token",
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
    return new Response(JSON.stringify({ items: [], total: 0, id: "agent-1" }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;

  try {
    await fetchAiProviders();
    await fetchAiModels("gemini");
    await fetchAgentTemplates();
    await fetchAgentsDashboard();
    await fetchAgents({ search: "Researcher", agent_type: "researcher", is_enabled: true });
    await createAgentApi({
      name: "Doc Researcher",
      agent_type: "researcher",
      system_prompt: "Cite documents.",
      enabled_tools: ["document_rag"],
    });
    await updateAgentApi("agent-1", { is_enabled: false });
    await executeAgentApi("agent-1", { task_input: "Summarize spec" });
    await fetchAgentExecutions({ agent_id: "agent-1", status: "completed" });
    await cancelAgentExecutionApi("exec-1");

    assert.equal(captured.length, 10);
    for (const req of captured) {
      assert.ok(req.url.startsWith(API_BASE_URL));
      assert.ok(!req.url.includes("/api/v1/api/v1"));
    }

    assert.equal(new URL(captured[1].url).searchParams.get("provider"), "gemini");
    assert.equal(new URL(captured[4].url).pathname, "/api/v1/agents");
    assert.equal(new URL(captured[4].url).searchParams.get("is_enabled"), "true");
    assert.equal(captured[5].method, "POST");
    assert.equal(captured[6].method, "PATCH");
    assert.equal(new URL(captured[7].url).pathname, "/api/v1/agents/agent-1/execute");
    assert.equal(new URL(captured[8].url).searchParams.get("status"), "completed");
    assert.equal(
      new URL(captured[9].url).pathname,
      "/api/v1/agents/executions/exec-1/cancel"
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Agent conversation API helpers and SSE parser handle multi-turn routes cleanly", async () => {
  const originalFetch = globalThis.fetch;
  const captured: Array<{ url: string; method?: string }> = [];

  configureApiAuth({
    getAccessToken: () => "test-agent-token",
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

    if (url.endsWith("/messages/stream")) {
      const ssePayload =
        'event: conversation_start\ndata: {"conversation_id":"conv-1","execution_id":"exec-1","user_message":{"id":"u1"}}\n\n' +
        'event: tool_start\ndata: {"tool":"current_datetime","status":"running","detail":"Running current_datetime..."}\n\n' +
        'event: tool_result\ndata: {"tool":"current_datetime","status":"completed","detail":"2026-12-12 19:45:00"}\n\n' +
        'event: content_delta\ndata: {"delta":"Hello "}\n\n' +
        'event: content_delta\ndata: {"delta":"world"}\n\n' +
        'event: message_complete\ndata: {"conversation":{"id":"conv-1","title":"Time check"},"user_message":{"id":"u1"},"assistant_message":{"id":"a1","content":"Hello world"},"execution":{"id":"exec-1"}}\n\n';
      return new Response(ssePayload, {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      });
    }

    return new Response(
      JSON.stringify({ id: "conv-1", items: [], total: 0, messages: [], total_messages: 0 }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  }) as typeof fetch;

  try {
    await createAgentConversationApi("agent-1", { timezone: "Asia/Kolkata" });
    await fetchAgentConversations("agent-1");
    await fetchAgentConversationDetail("agent-1", "conv-1");
    await sendAgentConversationMessageApi("agent-1", "conv-1", {
      content: "What is Python?",
    });

    const events: string[] = [];
    let streamedText = "";
    let completedId = "";
    await streamAgentConversationMessageApi(
      "agent-1",
      "conv-1",
      { content: "What time is it?" },
      {
        onStart: () => events.push("start"),
        onToolStart: (t) => events.push(`tool_start:${t.tool}`),
        onToolResult: (t) => events.push(`tool_result:${t.tool}`),
        onDelta: (d) => {
          streamedText += d;
        },
        onComplete: (turn) => {
          completedId = turn.assistant_message.id;
          events.push("complete");
        },
      }
    );
    await deleteAgentConversationApi("agent-1", "conv-1");

    assert.equal(captured.length, 6);
    for (const req of captured) {
      assert.ok(req.url.startsWith(API_BASE_URL));
      assert.ok(!req.url.includes("/api/v1/api/v1"));
    }
    assert.deepEqual(events, [
      "start",
      "tool_start:current_datetime",
      "tool_result:current_datetime",
      "complete",
    ]);
    assert.equal(streamedText, "Hello world");
    assert.equal(completedId, "a1");
  } finally {
    globalThis.fetch = originalFetch;
  }
});
