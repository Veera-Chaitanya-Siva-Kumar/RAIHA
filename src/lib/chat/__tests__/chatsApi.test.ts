import assert from "node:assert/strict";
import test from "node:test";
import { configureApiAuth } from "../../api/client";
import {
  buildChatsQueryString,
  consumeChatSseStream,
  createChatConversationApi,
  deleteChatConversationApi,
  fetchChatConversationDetail,
  fetchChatConversations,
  sendChatMessageApi,
  streamChatMessageApi,
  updateChatConversationApi,
} from "../../api/chats";

test("buildChatsQueryString formats scope, project_id, search, limit and offset", () => {
  assert.equal(buildChatsQueryString(), "");
  assert.equal(
    buildChatsQueryString({
      scope: "project",
      project_id: "proj-1",
      search: "  architecture  ",
      limit: 25,
      offset: 10,
    }),
    "?scope=project&project_id=proj-1&search=architecture&limit=25&offset=10"
  );
  assert.equal(
    buildChatsQueryString({ scope: "general", search: "   " }),
    "?scope=general"
  );
});

test("chats API client functions invoke expected REST endpoints and payloads", async () => {
  const originalFetch = globalThis.fetch;
  const recorded: Array<{ url: string; method: string; body?: string }> = [];

  configureApiAuth({
    getAccessToken: () => "test-token",
    refreshAccessToken: async () => "test-token",
    onSessionExpired: () => {},
  });

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input.toString();
    recorded.push({
      url,
      method: init?.method ?? "GET",
      body: typeof init?.body === "string" ? init.body : undefined,
    });
    if ((init?.method ?? "GET") === "DELETE") {
      return new Response(null, { status: 204 });
    }
    return new Response(JSON.stringify({ ok: true }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;

  try {
    await createChatConversationApi({
      scope: "project",
      project_id: "proj-9",
      title: "Architecture Audit",
      timezone: "Asia/Kolkata",
    });
    await fetchChatConversations({ scope: "general", search: "budget" });
    await fetchChatConversationDetail("conv-1", 100);
    await updateChatConversationApi("conv-1", { title: "Updated Title" });
    await sendChatMessageApi("conv-1", {
      content: "Summarize quarterly risks",
      provider: "gemini",
      model: "gemini-3.8-flash",
      use_external_web_search: false,
    });
    await deleteChatConversationApi("conv-1");

    assert.equal(recorded.length, 6);
    assert.ok(recorded[0].url.endsWith("/chats"));
    assert.equal(recorded[0].method, "POST");
    assert.equal(JSON.parse(recorded[0].body ?? "{}").scope, "project");

    assert.ok(recorded[1].url.endsWith("/chats?scope=general&search=budget"));
    assert.equal(recorded[1].method, "GET");

    assert.ok(recorded[2].url.endsWith("/chats/conv-1?limit=100"));
    assert.equal(recorded[2].method, "GET");

    assert.ok(recorded[3].url.endsWith("/chats/conv-1"));
    assert.equal(recorded[3].method, "PATCH");
    assert.equal(JSON.parse(recorded[3].body ?? "{}").title, "Updated Title");

    assert.ok(recorded[4].url.endsWith("/chats/conv-1/messages"));
    assert.equal(recorded[4].method, "POST");
    assert.equal(JSON.parse(recorded[4].body ?? "{}").use_external_web_search, false);

    assert.ok(recorded[5].url.endsWith("/chats/conv-1"));
    assert.equal(recorded[5].method, "DELETE");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("consumeChatSseStream and streamChatMessageApi parse CRLF/LF SSE frames across chunks", async () => {
  const events: string[] = [];
  const deltas: string[] = [];
  let completedTitle = "";
  let capturedError = "";

  const encoder = new TextEncoder();
  const chunks = [
    'event: conversation_start\r\ndata: {"conversation_id":"conv-1","scope":"general","user_message":{"id":"u1","role":"user","content":"hi"}}\r\n\r\n',
    'event: tool_start\ndata: {"tool":"web_search","status":"running","detail":"Searching..."}\n\nevent: tool_result\n',
    'data: {"tool":"web_search","status":"completed","detail":"2 results"}\n\n',
    'event: content_delta\ndata: {"delta":"Hello "}\n\nevent: content_delta\ndata: {"delta":"world"}\n\n',
    'event: message_complete\ndata: {"conversation":{"id":"conv-1","title":"Greeting"},"user_message":{"id":"u1"},"assistant_message":{"id":"a1","content":"Hello world"}}\n\n',
  ];

  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const c of chunks) {
        controller.enqueue(encoder.encode(c));
      }
      controller.close();
    },
  });

  await consumeChatSseStream(stream, {
    onStart: (data) => events.push(`start:${data.conversation_id}`),
    onToolStart: (trace) => events.push(`tool_start:${trace.tool}`),
    onToolResult: (trace) => events.push(`tool_result:${trace.tool}`),
    onDelta: (delta) => deltas.push(delta),
    onComplete: (turn) => {
      events.push("complete");
      completedTitle = turn.conversation.title;
    },
    onErrorEvent: (err) => {
      capturedError = err.error_message ?? "";
    },
  });

  assert.deepEqual(events, [
    "start:conv-1",
    "tool_start:web_search",
    "tool_result:web_search",
    "complete",
  ]);
  assert.equal(deltas.join(""), "Hello world");
  assert.equal(completedTitle, "Greeting");
  assert.equal(capturedError, "");

  // Also test streamChatMessageApi error event propagation
  const originalFetch = globalThis.fetch;
  configureApiAuth({
    getAccessToken: () => "test-token",
    refreshAccessToken: async () => "test-token",
    onSessionExpired: () => {},
  });
  globalThis.fetch = (async () =>
    new Response(
      'event: error\ndata: {"error_code":"PROVIDER_UNAVAILABLE","error_message":"Configured provider offline"}\n\n',
      { status: 200, headers: { "Content-Type": "text/event-stream" } }
    )) as typeof fetch;

  try {
    let errCode = "";
    await streamChatMessageApi(
      "conv-1",
      { content: "Test" },
      {
        onErrorEvent: (data) => {
          errCode = data.error_code ?? "";
          capturedError = data.error_message ?? "";
        },
      }
    );
    assert.equal(errCode, "PROVIDER_UNAVAILABLE");
    assert.equal(capturedError, "Configured provider offline");
  } finally {
    globalThis.fetch = originalFetch;
  }
});
