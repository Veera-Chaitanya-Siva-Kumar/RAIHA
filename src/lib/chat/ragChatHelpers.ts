import { ApiError } from "../api/client";
import type {
  RagAnswerRequestPayload,
  RagAnswerResponse,
} from "../api/types";
import type {
  ChatAttachment,
  ChatCitation,
  ChatConversationScope,
  ChatMessage,
} from "../../types";

export function sanitizeDocumentFilenameForPrompt(filename: string): string {
  const cleaned = filename
    .replace(/[\u0000-\u001F\u007F]+/g, " ")
    .replace(/[<>`"]/g, "'")
    .replace(/\s+/g, " ")
    .trim();
  if (!cleaned) return "selected document";
  return cleaned.slice(0, 180);
}

export function buildDocumentAnalysisPrompt(filename: string): string {
  const safeName = sanitizeDocumentFilenameForPrompt(filename);
  return (
    `Analyze the document "${safeName}". Summarize its main content, explain its key ` +
    "concepts, and identify its important findings. Cite the relevant document sections."
  );
}

export function resolveRagFilterScope(
  attachments: ChatAttachment[],
  conversationScope?: ChatConversationScope
): { documentId: string | null; projectId: string | null } {
  const workspaceAttachments = attachments.filter((att) => Boolean(att.id));
  if (workspaceAttachments.length === 1) {
    return {
      documentId: workspaceAttachments[0].id ?? null,
      projectId: null,
    };
  }
  if (workspaceAttachments.length > 1) {
    const distinctProjects = new Set(
      workspaceAttachments
        .map((att) => att.projectId)
        .filter((pid): pid is string => Boolean(pid))
    );
    if (distinctProjects.size === 1) {
      return {
        documentId: null,
        projectId: Array.from(distinctProjects)[0],
      };
    }
    return { documentId: null, projectId: null };
  }

  return {
    documentId: conversationScope?.documentId ?? null,
    projectId: conversationScope?.projectId ?? null,
  };
}

export function buildRagAnswerPayload(params: {
  question: string;
  documentId?: string | null;
  projectId?: string | null;
}): RagAnswerRequestPayload {
  const payload: RagAnswerRequestPayload = {
    question: params.question.trim(),
  };
  if (params.documentId) {
    payload.document_id = params.documentId;
  }
  if (params.projectId) {
    payload.project_id = params.projectId;
  }
  return payload;
}

export function mapRagResponseToAssistantMessage(
  response: RagAnswerResponse,
  messageId = `msg-a-${Date.now()}`
): ChatMessage {
  const verifiedSet = new Set(response.validation?.verified_citation_ids ?? []);
  const verifiedCitations: ChatCitation[] = (response.verified_citations ?? [])
    .filter((cit) =>
      verifiedSet.size > 0 ? verifiedSet.has(cit.citation_id) : true
    )
    .map((cit) => ({
      citationId: cit.citation_id,
      documentId: cit.document_id,
      documentName: cit.document_name,
      fileType: cit.file_type,
      projectId: cit.project_id ?? null,
      chunkId: cit.chunk_id,
      chunkIndex: cit.chunk_index,
      pageNumbers: Array.isArray(cit.page_numbers) ? cit.page_numbers : [],
      startChar: cit.start_char,
      endChar: cit.end_char,
      similarityScore: cit.similarity_score,
      rerankScore: cit.rerank_score ?? null,
      finalRank: cit.final_rank ?? null,
    }));

  return {
    id: messageId,
    role: "assistant",
    content: response.answer,
    timestamp: "Just now",
    feedback: null,
    citations: verifiedCitations,
    grounding: {
      groundingStatus: response.grounding_status,
      insufficientEvidence: response.insufficient_evidence,
      validationStatus: response.validation.status,
      hasIssues: response.validation.has_issues,
      warnings: response.validation.warnings ?? [],
      rejectedCitationIds: response.validation.rejected_citation_ids ?? [],
      unsupportedClaimsCount: response.validation.unsupported_claims_count ?? 0,
      totalClaimsCount: response.validation.total_claims_count ?? 0,
      provider: response.generation?.provider ?? null,
      model: response.generation?.model ?? null,
    },
  };
}

export function formatRagErrorMessage(err: unknown): {
  message: string;
  status?: number;
} {
  if (err instanceof ApiError) {
    switch (err.status) {
      case 0:
        return {
          status: 0,
          message: "Unable to reach RAIHA backend service. Check your connection and retry.",
        };
      case 400:
      case 422:
        return {
          status: err.status,
          message: err.message || "Invalid search or question parameters.",
        };
      case 401:
        return {
          status: 401,
          message: "Your session has expired. Please sign in again.",
        };
      case 403:
        return {
          status: 403,
          message: "You do not have permission to query the selected document or project.",
        };
      case 404:
        return {
          status: 404,
          message: "Selected document or project could not be found.",
        };
      case 429:
        return {
          status: 429,
          message: err.message || "Rate limit exceeded. Please wait briefly and try again.",
        };
      case 502:
        return {
          status: 502,
          message: "The AI model returned an invalid grounded response. Please retry.",
        };
      case 503:
        return {
          status: 503,
          message:
            err.message ||
            "Grounded RAG service is currently unavailable or embeddings are disabled.",
        };
      case 504:
        return {
          status: 504,
          message: "The AI provider timed out while answering. Please retry.",
        };
      default:
        return {
          status: err.status,
          message: "Unable to generate a grounded response right now. Please try again.",
        };
    }
  }

  return {
    message: "An unexpected error occurred while requesting a grounded answer.",
  };
}
