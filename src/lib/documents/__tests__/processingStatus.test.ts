import assert from "node:assert/strict";
import test from "node:test";
import type { ApiDocumentProcessingStatus } from "../../api/types";
import type { DocumentItem } from "../../../types";
import {
  deriveDocumentLifecycleState,
  getNextPollDelayMs,
  sanitizeProcessingError,
} from "../processingStatus";

function makeDoc(overrides: Partial<DocumentItem> = {}): DocumentItem {
  return {
    id: "doc-1",
    name: "spec.pdf",
    serverFilename: "abc.pdf",
    type: "PDF",
    mimeType: "application/pdf",
    project: "Core",
    projectId: "proj-1",
    sizeBytes: 1024,
    sizeLabel: "1 KB",
    uploadedAt: "Just now",
    uploadedTimestamp: 1,
    processingStatus: "pending",
    embeddingStatus: "pending",
    embeddedModel: null,
    embeddedDimensions: null,
    embeddedAt: null,
    embeddingErrorCode: null,
    ...overrides,
  };
}

function makeStatus(
  overrides: Partial<ApiDocumentProcessingStatus> = {}
): ApiDocumentProcessingStatus {
  return {
    document_id: "doc-1",
    processing_status: "completed",
    embedding_status: "completed",
    embedding_enabled: true,
    page_count: 2,
    word_count: 100,
    char_count: 500,
    chunks_count: 4,
    embedded_chunks_count: 4,
    embedded_model: "gemini-embedding-001",
    embedded_dimensions: 1536,
    embedded_at: "2026-12-11T00:00:00Z",
    embedding_error_code: null,
    source_metadata: {},
    latest_job: null,
    latest_embedding_job: null,
    ...overrides,
  };
}

test("deriveDocumentLifecycleState maps all lifecycle stages accurately", () => {
  assert.equal(
    deriveDocumentLifecycleState({
      doc: makeDoc({ processingStatus: "pending" }),
      embeddingEnabled: true,
    }).label,
    "Uploaded"
  );

  assert.equal(
    deriveDocumentLifecycleState({
      doc: makeDoc({ processingStatus: "queued" }),
      embeddingEnabled: true,
    }).label,
    "Queued"
  );

  assert.equal(
    deriveDocumentLifecycleState({
      doc: makeDoc({ processingStatus: "processing" }),
      statusDetail: makeStatus({
        processing_status: "processing",
        embedding_status: "pending",
        chunks_count: 0,
      }),
      embeddingEnabled: true,
    }).label,
    "Extracting"
  );

  assert.equal(
    deriveDocumentLifecycleState({
      doc: makeDoc({ processingStatus: "processing" }),
      statusDetail: makeStatus({
        processing_status: "processing",
        embedding_status: "pending",
        chunks_count: 3,
      }),
      embeddingEnabled: true,
    }).label,
    "Chunking"
  );

  assert.equal(
    deriveDocumentLifecycleState({
      doc: makeDoc({ processingStatus: "completed", embeddingStatus: "processing" }),
      statusDetail: makeStatus({
        processing_status: "completed",
        embedding_status: "processing",
        chunks_count: 4,
        embedded_chunks_count: 0,
      }),
      embeddingEnabled: true,
    }).label,
    "Embedding"
  );

  assert.equal(
    deriveDocumentLifecycleState({
      doc: makeDoc({ processingStatus: "completed", embeddingStatus: "processing" }),
      statusDetail: makeStatus({
        processing_status: "completed",
        embedding_status: "processing",
        chunks_count: 4,
        embedded_chunks_count: 2,
      }),
      embeddingEnabled: true,
    }).label,
    "Indexing"
  );

  const completed = deriveDocumentLifecycleState({
    doc: makeDoc({ processingStatus: "completed", embeddingStatus: "completed" }),
    statusDetail: makeStatus(),
    embeddingEnabled: true,
  });
  assert.equal(completed.label, "Completed");
  assert.equal(completed.isTerminal, true);
  assert.equal(completed.canRetryEmbedding, false);

  const embDisabled = deriveDocumentLifecycleState({
    doc: makeDoc({ processingStatus: "completed", embeddingStatus: "pending" }),
    statusDetail: makeStatus({
      processing_status: "completed",
      embedding_status: "pending",
      embedding_enabled: false,
      embedded_chunks_count: 0,
    }),
    embeddingEnabled: false,
  });
  assert.equal(embDisabled.label, "Embedding disabled");
  assert.equal(embDisabled.isTerminal, true);
  assert.equal(embDisabled.canRetryEmbedding, false);

  const ocr = deriveDocumentLifecycleState({
    doc: makeDoc({ processingStatus: "requires_ocr" }),
    statusDetail: makeStatus({
      processing_status: "requires_ocr",
      embedding_status: "pending",
      chunks_count: 0,
    }),
    embeddingEnabled: true,
  });
  assert.equal(ocr.label, "Requires OCR");
  assert.equal(ocr.isTerminal, true);

  const embFailed = deriveDocumentLifecycleState({
    doc: makeDoc({ processingStatus: "completed", embeddingStatus: "failed" }),
    statusDetail: makeStatus({
      processing_status: "completed",
      embedding_status: "failed",
      embedding_error_code: "VECTOR_STORE_CONNECTION_ERROR",
    }),
    embeddingEnabled: true,
  });
  assert.equal(embFailed.label, "Failed");
  assert.equal(embFailed.isTerminal, true);
  assert.equal(embFailed.canRetryEmbedding, true);
  assert.equal(embFailed.canRetryProcessing, false);
  assert.match(embFailed.safeErrorMessage ?? "", /Qdrant/i);

  const procFailed = deriveDocumentLifecycleState({
    doc: makeDoc({ processingStatus: "failed" }),
    statusDetail: makeStatus({
      processing_status: "failed",
      embedding_status: "pending",
      chunks_count: 0,
    }),
    embeddingEnabled: true,
  });
  assert.equal(procFailed.label, "Failed");
  assert.equal(procFailed.canRetryProcessing, true);
});

test("sanitizeProcessingError redacts paths, stack traces, and secrets", () => {
  const sanitized = sanitizeProcessingError({
    errorCode: "UNEXPECTED_ERROR",
    errorMessage: "Traceback (most recent call last): C:\\secret\\path api_key=1234",
  });
  assert.equal(sanitized, "Processing error (UNEXPECTED_ERROR).");
});

test("getNextPollDelayMs starts at 2.5s and backs off to 5s", () => {
  assert.equal(getNextPollDelayMs(0), 2500);
  assert.equal(getNextPollDelayMs(9), 2500);
  assert.equal(getNextPollDelayMs(10), 5000);
});
