import type { ApiDocumentProcessingStatus } from "../api/types";
import type { DocumentItem } from "../../types";

export type DocumentLifecycleLabel =
  | "Uploaded"
  | "Queued"
  | "Extracting"
  | "Chunking"
  | "Embedding"
  | "Indexing"
  | "Completed"
  | "Failed"
  | "Requires OCR"
  | "Embedding disabled"
  | "Pending Embedding";

export type DocumentLifecycleTone =
  | "neutral"
  | "info"
  | "success"
  | "warning"
  | "error";

export interface DocumentLifecycleState {
  label: DocumentLifecycleLabel;
  tone: DocumentLifecycleTone;
  isActive: boolean;
  isTerminal: boolean;
  extractionLabel: string;
  embeddingLabel: string;
  canRetryProcessing: boolean;
  canRetryEmbedding: boolean;
  safeErrorMessage: string | null;
}

const EXTRACTABLE_TYPES = new Set(["PDF", "DOCX", "TXT"]);

export function isExtractableType(fileType: string): boolean {
  return EXTRACTABLE_TYPES.has(fileType.trim().toUpperCase());
}

export function getNextPollDelayMs(attemptCount: number): number {
  // Poll every 2.5s initially, backing off to 5s for longer-running jobs
  return attemptCount >= 10 ? 5000 : 2500;
}

const ERROR_CODE_MESSAGES: Record<string, string> = {
  REQUIRES_OCR: "This PDF appears to be image-only and requires OCR to extract text.",
  OCR_REQUIRED: "This PDF appears to be image-only and requires OCR to extract text.",
  EMBEDDING_DISABLED: "Vector embeddings are disabled on the server.",
  EMBEDDING_PROVIDER_NOT_CONFIGURED: "Embedding provider credentials are not configured.",
  VECTOR_STORE_CONNECTION_ERROR: "Qdrant vector store was temporarily unreachable.",
  VECTOR_STORE_COMPATIBILITY_ERROR: "Vector collection dimensions do not match the active model.",
  PROVIDER_RATE_LIMIT: "AI provider rate limit reached. Retry shortly.",
  PROVIDER_TIMEOUT: "AI provider request timed out. Retry shortly.",
  PROVIDER_UNAVAILABLE: "Embedding provider temporarily unavailable.",
  WORKER_LEASE_EXPIRED: "Previous worker lease expired; job was re-queued.",
  MAX_RETRIES_EXCEEDED: "Processing failed after reaching the maximum retry attempts.",
  EMPTY_DOCUMENT: "No extractable text was found in this document.",
  ENCRYPTED_PDF: "Encrypted or password-protected PDFs cannot be extracted.",
  MALFORMED_PDF: "The PDF structure could not be parsed cleanly.",
  MALFORMED_DOCX: "The DOCX archive could not be parsed cleanly.",
  NO_CHUNKS: "Document produced zero text chunks for embedding.",
};

export function sanitizeProcessingError(params: {
  errorCode?: string | null;
  errorMessage?: string | null;
}): string | null {
  const code = params.errorCode?.trim().toUpperCase() || null;
  if (code && ERROR_CODE_MESSAGES[code]) {
    return ERROR_CODE_MESSAGES[code];
  }
  const raw = params.errorMessage?.trim();
  if (!raw) {
    return code ? `Processing error (${code}).` : null;
  }
  // Never expose stack traces, Windows/POSIX paths, or key-like strings
  if (
    /traceback|c:\\|\/app\/|\/home\/|\/users\/|api[_-]?key|bearer\s+[a-z0-9]/i.test(
      raw
    )
  ) {
    return code ? `Processing error (${code}).` : "Document processing failed.";
  }
  return raw.slice(0, 240);
}

function formatRawStatus(value: string): string {
  const norm = value.trim().toLowerCase();
  if (norm === "requires_ocr") return "Requires OCR";
  if (norm === "completed") return "Completed";
  if (norm === "processing") return "Processing";
  if (norm === "queued") return "Queued";
  if (norm === "failed") return "Failed";
  if (norm === "skipped") return "Skipped";
  return "Pending";
}

export function deriveDocumentLifecycleState(params: {
  doc: DocumentItem;
  statusDetail?: ApiDocumentProcessingStatus | null;
  embeddingEnabled: boolean;
}): DocumentLifecycleState {
  const { doc, statusDetail, embeddingEnabled } = params;
  const proc = (statusDetail?.processing_status ?? doc.processingStatus ?? "pending")
    .trim()
    .toLowerCase();
  const emb = (statusDetail?.embedding_status ?? doc.embeddingStatus ?? "pending")
    .trim()
    .toLowerCase();
  const effectiveEmbeddingEnabled =
    statusDetail?.embedding_enabled ?? embeddingEnabled;
  const chunksCount = statusDetail?.chunks_count ?? null;
  const embeddedChunksCount = statusDetail?.embedded_chunks_count ?? null;
  const embErrorCode =
    statusDetail?.embedding_error_code ?? doc.embeddingErrorCode ?? null;
  const latestJob = statusDetail?.latest_job ?? null;
  const latestEmbJob = statusDetail?.latest_embedding_job ?? null;
  const extractable = isExtractableType(doc.type);

  const extractionLabel = formatRawStatus(proc);
  const embeddingLabel =
    proc === "completed" &&
    extractable &&
    !effectiveEmbeddingEnabled &&
    (emb === "pending" || embErrorCode === "EMBEDDING_DISABLED")
      ? "Disabled"
      : formatRawStatus(emb);

  const rawErrorCode =
    proc === "failed" || proc === "requires_ocr"
      ? latestJob?.error_code ?? null
      : emb === "failed"
        ? embErrorCode ?? latestEmbJob?.error_code ?? null
        : embErrorCode === "EMBEDDING_DISABLED"
          ? embErrorCode
          : null;
  const rawErrorMessage =
    proc === "failed" || proc === "requires_ocr"
      ? latestJob?.error_message ?? null
      : emb === "failed"
        ? latestEmbJob?.error_message ?? null
        : null;
  const safeErrorMessage = sanitizeProcessingError({
    errorCode: rawErrorCode,
    errorMessage: rawErrorMessage,
  });

  const canRetryProcessing =
    extractable && (proc === "failed" || proc === "pending");
  const hasChunksForEmbedding = chunksCount === null ? true : chunksCount > 0;
  const canRetryEmbedding =
    extractable &&
    proc === "completed" &&
    effectiveEmbeddingEnabled &&
    hasChunksForEmbedding &&
    (emb === "failed" || emb === "pending");

  if (proc === "requires_ocr") {
    return {
      label: "Requires OCR",
      tone: "warning",
      isActive: false,
      isTerminal: true,
      extractionLabel,
      embeddingLabel,
      canRetryProcessing: false,
      canRetryEmbedding: false,
      safeErrorMessage,
    };
  }

  if (proc === "failed") {
    return {
      label: "Failed",
      tone: "error",
      isActive: false,
      isTerminal: true,
      extractionLabel,
      embeddingLabel,
      canRetryProcessing,
      canRetryEmbedding: false,
      safeErrorMessage,
    };
  }

  if (proc === "queued") {
    return {
      label: "Queued",
      tone: "info",
      isActive: true,
      isTerminal: false,
      extractionLabel,
      embeddingLabel,
      canRetryProcessing: false,
      canRetryEmbedding: false,
      safeErrorMessage,
    };
  }

  if (proc === "processing") {
    const label =
      chunksCount !== null && chunksCount > 0 ? "Chunking" : "Extracting";
    return {
      label,
      tone: "info",
      isActive: true,
      isTerminal: false,
      extractionLabel,
      embeddingLabel,
      canRetryProcessing: false,
      canRetryEmbedding: false,
      safeErrorMessage,
    };
  }

  if (proc === "pending") {
    return {
      label: "Uploaded",
      tone: "neutral",
      isActive: false,
      isTerminal: true,
      extractionLabel,
      embeddingLabel,
      canRetryProcessing,
      canRetryEmbedding: false,
      safeErrorMessage,
    };
  }

  // proc === "completed"
  if (!extractable) {
    return {
      label: "Completed",
      tone: "success",
      isActive: false,
      isTerminal: true,
      extractionLabel,
      embeddingLabel: "Not Applicable",
      canRetryProcessing: false,
      canRetryEmbedding: false,
      safeErrorMessage: null,
    };
  }

  if (emb === "failed") {
    return {
      label: "Failed",
      tone: "error",
      isActive: false,
      isTerminal: true,
      extractionLabel,
      embeddingLabel,
      canRetryProcessing: false,
      canRetryEmbedding,
      safeErrorMessage,
    };
  }

  if (emb === "queued") {
    return {
      label: "Queued",
      tone: "info",
      isActive: true,
      isTerminal: false,
      extractionLabel,
      embeddingLabel,
      canRetryProcessing: false,
      canRetryEmbedding: false,
      safeErrorMessage,
    };
  }

  if (emb === "processing") {
    const label =
      embeddedChunksCount !== null && embeddedChunksCount > 0
        ? "Indexing"
        : "Embedding";
    return {
      label,
      tone: "info",
      isActive: true,
      isTerminal: false,
      extractionLabel,
      embeddingLabel,
      canRetryProcessing: false,
      canRetryEmbedding: false,
      safeErrorMessage,
    };
  }

  if (emb === "completed") {
    return {
      label: "Completed",
      tone: "success",
      isActive: false,
      isTerminal: true,
      extractionLabel,
      embeddingLabel,
      canRetryProcessing: false,
      canRetryEmbedding: false,
      safeErrorMessage: null,
    };
  }

  if (
    !effectiveEmbeddingEnabled ||
    embErrorCode === "EMBEDDING_DISABLED" ||
    (emb === "skipped" && embErrorCode === "EMBEDDING_DISABLED")
  ) {
    return {
      label: "Embedding disabled",
      tone: "warning",
      isActive: false,
      isTerminal: true,
      extractionLabel,
      embeddingLabel: "Disabled",
      canRetryProcessing: false,
      canRetryEmbedding: false,
      safeErrorMessage:
        safeErrorMessage ?? "Vector embeddings are disabled on the server.",
    };
  }

  if (emb === "skipped") {
    return {
      label: "Completed",
      tone: "success",
      isActive: false,
      isTerminal: true,
      extractionLabel,
      embeddingLabel,
      canRetryProcessing: false,
      canRetryEmbedding: false,
      safeErrorMessage,
    };
  }

  // proc === "completed" and emb === "pending" while embeddings are enabled
  return {
    label: "Pending Embedding",
    tone: "warning",
    isActive: false,
    isTerminal: true,
    extractionLabel,
    embeddingLabel,
    canRetryProcessing: false,
    canRetryEmbedding,
    safeErrorMessage,
  };
}
