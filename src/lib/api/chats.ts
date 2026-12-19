import { apiFetch, apiFetchRaw } from "./client";
import type {
  ApiAgentExecutionToolTrace,
  ApiChatConversation,
  ApiChatConversationCreatePayload,
  ApiChatConversationDetail,
  ApiChatConversationList,
  ApiChatConversationUpdatePayload,
  ApiChatMessage,
  ApiChatMessageSendPayload,
  ApiChatTurnResponse,
  ChatScope,
} from "./types";

export interface FetchChatsParams {
  scope?: ChatScope;
  project_id?: string | null;
  search?: string;
  limit?: number;
  offset?: number;
}

export function buildChatsQueryString(params: FetchChatsParams = {}): string {
  const sp = new URLSearchParams();
  if (params.scope) sp.set("scope", params.scope);
  if (params.project_id) sp.set("project_id", params.project_id);
  if (params.search && params.search.trim()) sp.set("search", params.search.trim());
  if (typeof params.limit === "number") sp.set("limit", String(params.limit));
  if (typeof params.offset === "number") sp.set("offset", String(params.offset));
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

export async function createChatConversationApi(
  payload: ApiChatConversationCreatePayload
): Promise<ApiChatConversation> {
  return apiFetch<ApiChatConversation>("/chats", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchChatConversations(
  params: FetchChatsParams = {}
): Promise<ApiChatConversationList> {
  return apiFetch<ApiChatConversationList>(`/chats${buildChatsQueryString(params)}`);
}

export async function fetchChatConversationDetail(
  conversationId: string,
  limit = 200
): Promise<ApiChatConversationDetail> {
  return apiFetch<ApiChatConversationDetail>(
    `/chats/${encodeURIComponent(conversationId)}?limit=${encodeURIComponent(String(limit))}`
  );
}

export async function updateChatConversationApi(
  conversationId: string,
  payload: ApiChatConversationUpdatePayload
): Promise<ApiChatConversation> {
  return apiFetch<ApiChatConversation>(`/chats/${encodeURIComponent(conversationId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteChatConversationApi(conversationId: string): Promise<void> {
  await apiFetch<void>(`/chats/${encodeURIComponent(conversationId)}`, {
    method: "DELETE",
  });
}

export async function sendChatMessageApi(
  conversationId: string,
  payload: ApiChatMessageSendPayload,
  signal?: AbortSignal
): Promise<ApiChatTurnResponse> {
  return apiFetch<ApiChatTurnResponse>(
    `/chats/${encodeURIComponent(conversationId)}/messages`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    }
  );
}

export interface ChatStreamHandlers {
  onStart?: (data: {
    conversation_id: string;
    scope?: string;
    user_message: ApiChatMessage;
  }) => void;
  onToolStart?: (trace: ApiAgentExecutionToolTrace) => void;
  onToolResult?: (trace: ApiAgentExecutionToolTrace) => void;
  onDelta?: (delta: string) => void;
  onComplete?: (turn: ApiChatTurnResponse) => void;
  onErrorEvent?: (data: {
    error_code?: string;
    error_message?: string;
    turn?: ApiChatTurnResponse;
  }) => void;
}

export function dispatchChatSseFrame(rawFrame: string, handlers: ChatStreamHandlers): void {
  const lines = rawFrame.split(/\r?\n/);
  let eventName = "message";
  const dataLines: string[] = [];
  for (const line of lines) {
    if (line.startsWith("event:")) {
      eventName = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).trim());
    }
  }
  if (dataLines.length === 0) return;

  let parsed: Record<string, unknown>;
  try {
    parsed = JSON.parse(dataLines.join("\n")) as Record<string, unknown>;
  } catch {
    return;
  }

  if (eventName === "conversation_start") {
    handlers.onStart?.(
      parsed as {
        conversation_id: string;
        scope?: string;
        user_message: ApiChatMessage;
      }
    );
  } else if (eventName === "tool_start") {
    handlers.onToolStart?.(parsed as unknown as ApiAgentExecutionToolTrace);
  } else if (eventName === "tool_result") {
    handlers.onToolResult?.(parsed as unknown as ApiAgentExecutionToolTrace);
  } else if (eventName === "content_delta") {
    if (typeof parsed.delta === "string") {
      handlers.onDelta?.(parsed.delta);
    }
  } else if (eventName === "message_complete") {
    handlers.onComplete?.(parsed as unknown as ApiChatTurnResponse);
  } else if (eventName === "error") {
    handlers.onErrorEvent?.(
      parsed as {
        error_code?: string;
        error_message?: string;
        turn?: ApiChatTurnResponse;
      }
    );
  }
}

export async function consumeChatSseStream(
  body: ReadableStream<Uint8Array>,
  handlers: ChatStreamHandlers
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (value) {
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
      let idx = buffer.indexOf("\n\n");
      while (idx !== -1) {
        const frame = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        if (frame.trim()) {
          dispatchChatSseFrame(frame, handlers);
        }
        idx = buffer.indexOf("\n\n");
      }
    }
    if (done) break;
  }

  if (buffer.trim()) {
    dispatchChatSseFrame(buffer, handlers);
  }
}

export async function streamChatMessageApi(
  conversationId: string,
  payload: ApiChatMessageSendPayload,
  handlers: ChatStreamHandlers,
  signal?: AbortSignal
): Promise<void> {
  const response = await apiFetchRaw(
    `/chats/${encodeURIComponent(conversationId)}/messages/stream`,
    {
      method: "POST",
      headers: {
        Accept: "text/event-stream",
      },
      body: JSON.stringify(payload),
      signal,
    }
  );

  if (!response.body) {
    throw new Error("Streaming response body is unavailable.");
  }

  await consumeChatSseStream(response.body, handlers);
}
