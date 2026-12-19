import type { ApiChatMessage, ApiVerifiedCitation } from "@/lib/api/types";
import type { ChatCitation, ChatGroundingInfo, ChatMessage } from "@/types";

export const DEFAULT_CHAT_TIMEZONE = "Asia/Kolkata";

export const CHAT_TIMEZONE_OPTIONS = [
  "Asia/Kolkata",
  "UTC",
  "America/New_York",
  "America/Los_Angeles",
  "Europe/London",
  "Europe/Berlin",
  "Asia/Tokyo",
];

export function isSafeHttpUrl(url: string | null | undefined): boolean {
  if (!url || typeof url !== "string") return false;
  try {
    const parsed = new URL(url.trim());
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}

export function formatToolDisplayName(toolName: string): string {
  switch (toolName) {
    case "current_datetime":
      return "Date & Time";
    case "web_search":
      return "Web Search";
    case "document_rag":
      return "Document RAG";
    case "semantic_search":
      return "Semantic Search";
    case "project_context":
      return "Project Context";
    default:
      return toolName.replace(/_/g, " ");
  }
}

export function formatChatTimestamp(iso: string | null | undefined): string {
  if (!iso) return "Just now";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "Recently";
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffMin = Math.floor(diffMs / 60000);
  if (diffMin < 1) return "Just now";
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHrs = Math.floor(diffMin / 60);
  if (diffHrs < 24) return `${diffHrs}h ago`;
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function mapApiCitations(citations: ApiVerifiedCitation[] | undefined): ChatCitation[] {
  if (!Array.isArray(citations)) return [];
  return citations.map((c) => ({
    citationId: c.citation_id,
    documentId: c.document_id,
    documentName: c.document_name,
    fileType: c.file_type,
    projectId: c.project_id,
    chunkId: c.chunk_id,
    chunkIndex: c.chunk_index,
    pageNumbers: Array.isArray(c.page_numbers) ? c.page_numbers : [],
    startChar: c.start_char,
    endChar: c.end_char,
    similarityScore: c.similarity_score,
    rerankScore: c.rerank_score ?? null,
    finalRank: c.final_rank ?? null,
  }));
}

export function mapApiChatMessageToChatMessage(
  msg: ApiChatMessage,
  retryQuestion?: string
): ChatMessage {
  let grounding: ChatGroundingInfo | undefined;
  if (msg.used_rag && msg.grounding_status) {
    const normalizedStatus =
      msg.grounding_status === "grounded" ||
      msg.grounding_status === "partially_grounded" ||
      msg.grounding_status === "insufficient_evidence"
        ? msg.grounding_status
        : "partially_grounded";
    grounding = {
      groundingStatus: normalizedStatus,
      insufficientEvidence: normalizedStatus === "insufficient_evidence",
      validationStatus: "valid",
      hasIssues: normalizedStatus !== "grounded",
      warnings: [],
      rejectedCitationIds: [],
      unsupportedClaimsCount: 0,
      totalClaimsCount: 0,
      provider: msg.provider,
      model: msg.model,
    };
  }

  return {
    id: msg.id,
    role: msg.role,
    content: msg.content,
    timestamp: new Date(msg.created_at).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
    }),
    citations: mapApiCitations(msg.citations),
    webSources: Array.isArray(msg.web_sources) ? msg.web_sources : [],
    toolsUsed: Array.isArray(msg.tools_used) ? msg.tools_used : [],
    toolTrace: Array.isArray(msg.tool_trace) ? msg.tool_trace : [],
    grounding,
    provider: msg.provider,
    model: msg.model,
    latencyMs: msg.latency_ms,
    totalTokens: msg.token_usage?.total_tokens ?? null,
    isStreaming: msg.status === "streaming",
    error:
      msg.status === "failed" && msg.error_message
        ? {
            message: msg.error_message,
            retryQuestion: retryQuestion ?? "",
          }
        : undefined,
  };
}
