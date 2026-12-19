import { apiFetch, apiFetchRaw } from "@/lib/api/client";
import type {
  ApiAgent,
  ApiAgentConversation,
  ApiAgentConversationCreatePayload,
  ApiAgentConversationDetail,
  ApiAgentConversationList,
  ApiAgentConversationMessagePayload,
  ApiAgentConversationTurnResponse,
  ApiAgentCreatePayload,
  ApiAgentExecutePayload,
  ApiAgentExecution,
  ApiAgentExecutionList,
  ApiAgentExecutionToolTrace,
  ApiAgentList,
  ApiAgentMessage,
  ApiAgentsDashboard,
  ApiAgentTemplateList,
  ApiAgentUpdatePayload,
  ApiAiModelList,
  ApiAiProviderList,
} from "@/lib/api/types";

export async function fetchAiProviders(): Promise<ApiAiProviderList> {
  return apiFetch<ApiAiProviderList>("/ai/providers", { method: "GET" });
}

export async function fetchAiModels(provider?: string): Promise<ApiAiModelList> {
  const suffix = provider ? `?provider=${encodeURIComponent(provider)}` : "";
  return apiFetch<ApiAiModelList>(`/ai/models${suffix}`, { method: "GET" });
}

export async function fetchAgentTemplates(): Promise<ApiAgentTemplateList> {
  return apiFetch<ApiAgentTemplateList>("/agents/templates", { method: "GET" });
}

export async function fetchAgentsDashboard(): Promise<ApiAgentsDashboard> {
  return apiFetch<ApiAgentsDashboard>("/agents/dashboard", { method: "GET" });
}

export interface ListAgentsParams {
  search?: string;
  agent_type?: string;
  is_enabled?: boolean;
  project_id?: string;
  limit?: number;
  offset?: number;
}

export async function fetchAgents(params: ListAgentsParams = {}): Promise<ApiAgentList> {
  const qs = new URLSearchParams();
  if (params.search && params.search.trim()) qs.set("search", params.search.trim());
  if (params.agent_type) qs.set("agent_type", params.agent_type);
  if (typeof params.is_enabled === "boolean") {
    qs.set("is_enabled", String(params.is_enabled));
  }
  if (params.project_id) qs.set("project_id", params.project_id);
  if (typeof params.limit === "number") qs.set("limit", String(params.limit));
  if (typeof params.offset === "number") qs.set("offset", String(params.offset));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ApiAgentList>(`/agents${suffix}`, { method: "GET" });
}

export async function createAgentApi(
  payload: ApiAgentCreatePayload
): Promise<ApiAgent> {
  return apiFetch<ApiAgent>("/agents", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function updateAgentApi(
  agentId: string,
  payload: ApiAgentUpdatePayload
): Promise<ApiAgent> {
  return apiFetch<ApiAgent>(`/agents/${encodeURIComponent(agentId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function deleteAgentApi(agentId: string): Promise<void> {
  await apiFetch<void>(`/agents/${encodeURIComponent(agentId)}`, {
    method: "DELETE",
  });
}

export async function executeAgentApi(
  agentId: string,
  payload: ApiAgentExecutePayload,
  signal?: AbortSignal
): Promise<ApiAgentExecution> {
  return apiFetch<ApiAgentExecution>(
    `/agents/${encodeURIComponent(agentId)}/execute`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    }
  );
}

export interface ListExecutionsParams {
  agent_id?: string;
  status?: string;
  limit?: number;
  offset?: number;
}

export async function fetchAgentExecutions(
  params: ListExecutionsParams = {}
): Promise<ApiAgentExecutionList> {
  const qs = new URLSearchParams();
  if (params.agent_id) qs.set("agent_id", params.agent_id);
  if (params.status) qs.set("status", params.status);
  if (typeof params.limit === "number") qs.set("limit", String(params.limit));
  if (typeof params.offset === "number") qs.set("offset", String(params.offset));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ApiAgentExecutionList>(`/agents/executions${suffix}`, {
    method: "GET",
  });
}

export async function fetchAgentExecutionById(
  executionId: string
): Promise<ApiAgentExecution> {
  return apiFetch<ApiAgentExecution>(
    `/agents/executions/${encodeURIComponent(executionId)}`,
    { method: "GET" }
  );
}

export async function cancelAgentExecutionApi(
  executionId: string
): Promise<ApiAgentExecution> {
  return apiFetch<ApiAgentExecution>(
    `/agents/executions/${encodeURIComponent(executionId)}/cancel`,
    { method: "POST" }
  );
}

export async function createAgentConversationApi(
  agentId: string,
  payload: ApiAgentConversationCreatePayload = {}
): Promise<ApiAgentConversation> {
  return apiFetch<ApiAgentConversation>(
    `/agents/${encodeURIComponent(agentId)}/conversations`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function fetchAgentConversations(
  agentId: string,
  params: { limit?: number; offset?: number } = {}
): Promise<ApiAgentConversationList> {
  const qs = new URLSearchParams();
  if (typeof params.limit === "number") qs.set("limit", String(params.limit));
  if (typeof params.offset === "number") qs.set("offset", String(params.offset));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ApiAgentConversationList>(
    `/agents/${encodeURIComponent(agentId)}/conversations${suffix}`,
    { method: "GET" }
  );
}

export async function fetchAgentConversationDetail(
  agentId: string,
  conversationId: string,
  limit = 200
): Promise<ApiAgentConversationDetail> {
  return apiFetch<ApiAgentConversationDetail>(
    `/agents/${encodeURIComponent(agentId)}/conversations/${encodeURIComponent(conversationId)}?limit=${limit}`,
    { method: "GET" }
  );
}

export async function deleteAgentConversationApi(
  agentId: string,
  conversationId: string
): Promise<void> {
  await apiFetch<void>(
    `/agents/${encodeURIComponent(agentId)}/conversations/${encodeURIComponent(conversationId)}`,
    { method: "DELETE" }
  );
}

export async function sendAgentConversationMessageApi(
  agentId: string,
  conversationId: string,
  payload: ApiAgentConversationMessagePayload,
  signal?: AbortSignal
): Promise<ApiAgentConversationTurnResponse> {
  return apiFetch<ApiAgentConversationTurnResponse>(
    `/agents/${encodeURIComponent(agentId)}/conversations/${encodeURIComponent(conversationId)}/messages`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    }
  );
}

export interface AgentConversationStreamHandlers {
  onStart?: (data: {
    conversation_id: string;
    execution_id: string;
    user_message: ApiAgentMessage;
  }) => void;
  onToolStart?: (trace: ApiAgentExecutionToolTrace) => void;
  onToolResult?: (trace: ApiAgentExecutionToolTrace) => void;
  onDelta?: (delta: string) => void;
  onComplete?: (turn: ApiAgentConversationTurnResponse) => void;
  onErrorEvent?: (data: {
    error_code?: string;
    error_message?: string;
    turn?: ApiAgentConversationTurnResponse;
  }) => void;
}

export async function streamAgentConversationMessageApi(
  agentId: string,
  conversationId: string,
  payload: ApiAgentConversationMessagePayload,
  handlers: AgentConversationStreamHandlers,
  signal?: AbortSignal
): Promise<void> {
  const response = await apiFetchRaw(
    `/agents/${encodeURIComponent(agentId)}/conversations/${encodeURIComponent(conversationId)}/messages/stream`,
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

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  const dispatchFrame = (rawFrame: string) => {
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
    const rawData = dataLines.join("\n");
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(rawData) as Record<string, unknown>;
    } catch {
      return;
    }

    if (eventName === "conversation_start") {
      handlers.onStart?.(
        parsed as {
          conversation_id: string;
          execution_id: string;
          user_message: ApiAgentMessage;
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
      handlers.onComplete?.(parsed as unknown as ApiAgentConversationTurnResponse);
    } else if (eventName === "error") {
      handlers.onErrorEvent?.(
        parsed as {
          error_code?: string;
          error_message?: string;
          turn?: ApiAgentConversationTurnResponse;
        }
      );
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (value) {
      buffer += decoder.decode(value, { stream: true });
      let idx = buffer.indexOf("\n\n");
      while (idx !== -1) {
        const frame = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        if (frame.trim()) dispatchFrame(frame);
        idx = buffer.indexOf("\n\n");
      }
    }
    if (done) break;
  }
  if (buffer.trim()) {
    dispatchFrame(buffer);
  }
}
