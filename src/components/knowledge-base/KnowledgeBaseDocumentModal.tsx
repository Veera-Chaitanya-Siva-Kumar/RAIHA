"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  BookOpen,
  ChevronLeft,
  ChevronRight,
  FileText,
  Hash,
  Layers,
  Loader2,
  RefreshCw,
  RotateCw,
} from "lucide-react";
import { DocumentStatusBadge } from "@/components/documents/DocumentStatusBadge";
import { TypeBadge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { FileTypeIcon } from "@/components/ui/FileTypeIcon";
import { Modal } from "@/components/ui/Modal";
import { Skeleton } from "@/components/ui/Skeleton";
import { useApp } from "@/context/AppContext";
import { ApiError } from "@/lib/api/client";
import {
  retryDocumentEmbeddingApi,
  retryDocumentProcessingApi,
} from "@/lib/api/documents";
import {
  fetchDocumentChunksApi,
  fetchKnowledgeBaseDocumentExtraction,
} from "@/lib/api/knowledgeBase";
import type {
  ApiDocumentChunk,
  ApiKnowledgeBaseDocumentExtraction,
} from "@/lib/api/types";
import {
  deriveDocumentLifecycleState,
  isExtractableType,
} from "@/lib/documents/processingStatus";
import type { DocumentFileType } from "@/types";
import { formatFileSize, formatRelativeTime } from "@/utils/format";

export interface KnowledgeBaseDocumentModalProps {
  documentId: string | null;
  initialTab?: "extracted" | "chunks";
  highlightChunkId?: string | null;
  onClose: () => void;
  onActionCompleted?: () => void;
}

const CHUNKS_PAGE_SIZE = 10;

export function KnowledgeBaseDocumentModal({
  documentId,
  initialTab = "extracted",
  highlightChunkId = null,
  onClose,
  onActionCompleted,
}: KnowledgeBaseDocumentModalProps) {
  const { addToast } = useApp();

  const [activeTab, setActiveTab] = useState<"extracted" | "chunks">(initialTab);
  const [extraction, setExtraction] =
    useState<ApiKnowledgeBaseDocumentExtraction | null>(null);
  const [loadingExtraction, setLoadingExtraction] = useState<boolean>(false);
  const [extractionError, setExtractionError] = useState<string | null>(null);

  const [chunks, setChunks] = useState<ApiDocumentChunk[]>([]);
  const [totalChunks, setTotalChunks] = useState<number>(0);
  const [chunksOffset, setChunksOffset] = useState<number>(0);
  const [loadingChunks, setLoadingChunks] = useState<boolean>(false);
  const [chunksError, setChunksError] = useState<string | null>(null);

  const [actionBusy, setActionBusy] = useState<"processing" | "embedding" | null>(
    null
  );
  const [reloadNonce, setReloadNonce] = useState<number>(0);

  useEffect(() => {
    if (!documentId) return;
    const targetId = documentId;
    const controller = new AbortController();

    async function loadExtraction() {
      setLoadingExtraction(true);
      setExtractionError(null);
      try {
        const res = await fetchKnowledgeBaseDocumentExtraction(
          targetId,
          { max_chars: 50000 },
          { signal: controller.signal }
        );
        if (!controller.signal.aborted) {
          setExtraction(res);
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        const msg =
          err instanceof ApiError
            ? err.message
            : "Unable to load extracted document details.";
        setExtractionError(msg);
      } finally {
        if (!controller.signal.aborted) {
          setLoadingExtraction(false);
        }
      }
    }

    void loadExtraction();
    return () => controller.abort();
  }, [documentId, reloadNonce]);

  useEffect(() => {
    if (!documentId || activeTab !== "chunks") return;
    const targetId = documentId;
    const controller = new AbortController();

    async function loadChunks() {
      setLoadingChunks(true);
      setChunksError(null);
      try {
        const res = await fetchDocumentChunksApi(
          targetId,
          { limit: CHUNKS_PAGE_SIZE, offset: chunksOffset },
          { signal: controller.signal }
        );
        if (!controller.signal.aborted) {
          setChunks(res.items);
          setTotalChunks(res.total);
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        const msg =
          err instanceof ApiError
            ? err.message
            : "Unable to load document chunks.";
        setChunksError(msg);
      } finally {
        if (!controller.signal.aborted) {
          setLoadingChunks(false);
        }
      }
    }

    void loadChunks();
    return () => controller.abort();
  }, [documentId, activeTab, chunksOffset, reloadNonce]);

  const handleAction = useCallback(
    async (kind: "processing" | "embedding") => {
      if (!documentId || actionBusy) return;
      setActionBusy(kind);
      try {
        if (kind === "processing") {
          await retryDocumentProcessingApi(documentId);
          addToast({
            title: "Document Re-extraction Queued",
            description:
              "Text extraction, chunking, and embedding generation have been queued.",
            variant: "success",
          });
        } else {
          await retryDocumentEmbeddingApi(documentId);
          addToast({
            title: "Document Re-indexing Queued",
            description:
              "Vector embedding and Qdrant index synchronization have been queued.",
            variant: "success",
          });
        }
        setReloadNonce((n) => n + 1);
        onActionCompleted?.();
      } catch (err) {
        addToast({
          title: kind === "processing" ? "Re-extraction Failed" : "Re-indexing Failed",
          description:
            err instanceof ApiError
              ? err.message
              : "Unable to queue document job.",
          variant: "error",
        });
      } finally {
        setActionBusy(null);
      }
    },
    [documentId, actionBusy, addToast, onActionCompleted]
  );

  if (!documentId) return null;

  const rawUpper = extraction?.file_type?.toUpperCase() || "TXT";
  const normalizedFileType = (
    ["PDF", "DOCX", "CSV", "FIGMA", "TXT", "CODE"].includes(rawUpper)
      ? rawUpper
      : "CODE"
  ) as DocumentFileType;

  const lifecycle = extraction
    ? deriveDocumentLifecycleState({
        doc: {
          id: extraction.document_id,
          name: extraction.original_filename,
          serverFilename: extraction.original_filename,
          type: normalizedFileType,
          mimeType: extraction.mime_type,
          project: "Workspace",
          projectId: extraction.project_id,
          sizeBytes: extraction.file_size,
          sizeLabel: formatFileSize(extraction.file_size),
          uploadedAt: formatRelativeTime(extraction.created_at),
          uploadedTimestamp: new Date(extraction.created_at).getTime(),
          processingStatus: extraction.processing_status,
          embeddingStatus: extraction.embedding_status,
          embeddedModel: extraction.embedded_model,
          embeddedDimensions: extraction.embedded_dimensions,
          embeddedAt: extraction.embedded_at,
          embeddingErrorCode: extraction.embedding_error_code,
        },
        statusDetail: {
          document_id: extraction.document_id,
          processing_status: extraction.processing_status,
          embedding_status: extraction.embedding_status,
          embedding_enabled: extraction.embedding_enabled,
          page_count: extraction.page_count,
          word_count: extraction.word_count,
          char_count: extraction.char_count,
          chunks_count: extraction.chunks_count,
          embedded_chunks_count: extraction.embedded_chunks_count,
          embedded_model: extraction.embedded_model,
          embedded_dimensions: extraction.embedded_dimensions,
          embedded_at: extraction.embedded_at,
          embedding_error_code: extraction.embedding_error_code,
          source_metadata: extraction.source_metadata,
          latest_job: extraction.latest_job,
          latest_embedding_job: extraction.latest_embedding_job,
        },
        embeddingEnabled: extraction.embedding_enabled,
      })
    : null;

  const isExtractable = extraction
    ? isExtractableType(extraction.file_type)
    : false;
  const hasActiveJob = Boolean(lifecycle?.isActive);
  const canReindexEmbedding = Boolean(
    extraction &&
      isExtractable &&
      extraction.processing_status === "completed" &&
      extraction.chunks_count > 0 &&
      extraction.embedding_enabled &&
      !hasActiveJob
  );
  const canReprocess = Boolean(extraction && isExtractable && !hasActiveJob);

  const metaEntries = Object.entries(extraction?.source_metadata ?? {})
    .filter(([, val]) => val !== null && val !== undefined && String(val).length > 0)
    .map(([key, val]) => [
      key,
      typeof val === "object" ? JSON.stringify(val) : String(val),
    ] as const);

  const totalPages = Math.max(1, Math.ceil(totalChunks / CHUNKS_PAGE_SIZE));
  const currentPage = Math.floor(chunksOffset / CHUNKS_PAGE_SIZE) + 1;

  return (
    <Modal
      open={Boolean(documentId)}
      onClose={onClose}
      title={extraction?.original_filename || "Knowledge Record Inspector"}
      subtitle={
        extraction
          ? `${extraction.file_type} · ${formatFileSize(extraction.file_size)} · Uploaded ${formatRelativeTime(
              extraction.created_at
            )}`
          : "Loading document metadata and chunks..."
      }
      maxWidthClass="max-w-4xl"
    >
      <div className="max-h-[78vh] overflow-y-auto pr-1 space-y-4 text-[13px]">
        {loadingExtraction && !extraction ? (
          <div className="space-y-3">
            <Skeleton className="h-24 rounded-xl" />
            <Skeleton className="h-56 rounded-xl" />
          </div>
        ) : extractionError ? (
          <EmptyState
            icon={<AlertCircle className="h-5 w-5" />}
            title="Unable to Load Knowledge Record"
            description={extractionError}
            action={
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setReloadNonce((n) => n + 1)}
              >
                <RefreshCw className="h-3.5 w-3.5" />
                Retry
              </Button>
            }
          />
        ) : extraction ? (
          <>
            {/* Status & Re-indexing Header Card */}
            <div className="cosmic-card rounded-xl border p-3.5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-3 min-w-0">
                  <FileTypeIcon type={normalizedFileType} />
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      {lifecycle && (
                        <DocumentStatusBadge
                          label={lifecycle.label}
                          tone={lifecycle.tone}
                          isActive={lifecycle.isActive}
                        />
                      )}
                      <TypeBadge label={extraction.file_type} />
                      {extraction.embedded_model && (
                        <span className="inline-flex items-center rounded border border-[var(--border-divider)] bg-[var(--bg-surface)] px-2 py-0.5 text-[11px] font-mono text-[var(--text-muted)]">
                          {extraction.embedded_model} (
                          {extraction.embedded_dimensions ?? "—"}d)
                        </span>
                      )}
                    </div>
                    <p className="mt-1 text-[11.5px] text-[var(--text-muted)]">
                      {extraction.embedded_at
                        ? `Last indexed ${formatRelativeTime(extraction.embedded_at)}.`
                        : "Not yet indexed in vector store."}
                    </p>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  {canReindexEmbedding && (
                    <Button
                      variant="primary"
                      size="sm"
                      onClick={() => void handleAction("embedding")}
                      disabled={actionBusy !== null}
                      title="Re-embeds existing chunks and updates Qdrant vectors without re-extracting text"
                    >
                      {actionBusy === "embedding" ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <RotateCw className="h-3.5 w-3.5" />
                      )}
                      Re-index Embeddings
                    </Button>
                  )}

                  {canReprocess && (
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => void handleAction("processing")}
                      disabled={actionBusy !== null}
                      title="Re-runs text extraction, chunking, and embeddings from the stored document"
                    >
                      {actionBusy === "processing" ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <RefreshCw className="h-3.5 w-3.5" />
                      )}
                      Re-extract
                    </Button>
                  )}

                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setReloadNonce((n) => n + 1)}
                    aria-label="Refresh record details"
                  >
                    <RefreshCw
                      className={`h-3.5 w-3.5 ${
                        loadingExtraction || loadingChunks ? "animate-spin" : ""
                      }`}
                    />
                  </Button>
                </div>
              </div>

              {lifecycle?.safeErrorMessage && (
                <div className="flex items-start gap-2 rounded-lg border border-[#EF4444]/35 bg-[#EF4444]/10 p-2.5 text-[12px] text-[var(--text-body)]">
                  <AlertCircle className="h-4 w-4 shrink-0 text-[#EF4444] mt-0.5" />
                  <span>{lifecycle.safeErrorMessage}</span>
                </div>
              )}

              {/* Metrics Grid */}
              <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-2.5 pt-1 text-[12px]">
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-card)] px-2.5 py-2">
                  <div className="text-[10.5px] uppercase tracking-wider text-[var(--text-muted)]">
                    Extraction
                  </div>
                  <div className="mt-0.5 font-medium text-[var(--text-primary)]">
                    {lifecycle?.extractionLabel}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-card)] px-2.5 py-2">
                  <div className="text-[10.5px] uppercase tracking-wider text-[var(--text-muted)]">
                    Embedding
                  </div>
                  <div className="mt-0.5 font-medium text-[var(--text-primary)]">
                    {lifecycle?.embeddingLabel}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-card)] px-2.5 py-2">
                  <div className="text-[10.5px] uppercase tracking-wider text-[var(--text-muted)]">
                    Pages
                  </div>
                  <div className="mt-0.5 font-mono font-medium text-[var(--text-primary)]">
                    {extraction.page_count ?? "—"}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-card)] px-2.5 py-2">
                  <div className="text-[10.5px] uppercase tracking-wider text-[var(--text-muted)]">
                    Words
                  </div>
                  <div className="mt-0.5 font-mono font-medium text-[var(--text-primary)]">
                    {extraction.word_count !== null
                      ? extraction.word_count.toLocaleString()
                      : "—"}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-card)] px-2.5 py-2">
                  <div className="text-[10.5px] uppercase tracking-wider text-[var(--text-muted)]">
                    Chunks
                  </div>
                  <div className="mt-0.5 font-mono font-medium text-[var(--text-primary)]">
                    {extraction.chunks_count}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-card)] px-2.5 py-2">
                  <div className="text-[10.5px] uppercase tracking-wider text-[var(--text-muted)]">
                    Embedded
                  </div>
                  <div className="mt-0.5 font-mono font-medium text-[var(--text-primary)]">
                    {extraction.embedded_chunks_count}/{extraction.chunks_count}
                  </div>
                </div>
              </div>

              {metaEntries.length > 0 && (
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {metaEntries.slice(0, 8).map(([key, val]) => (
                    <span
                      key={key}
                      className="inline-flex items-center rounded border border-[var(--border-divider)] bg-[var(--bg-card)] px-2 py-0.5 text-[11px] text-[var(--text-muted)]"
                    >
                      <span className="font-medium text-[var(--text-body)] mr-1">
                        {key}:
                      </span>
                      <span className="font-mono">{String(val)}</span>
                    </span>
                  ))}
                </div>
              )}
            </div>

            {/* Extracted Text / Chunks Tabs */}
            <div className="flex items-center justify-between gap-2 border-b border-[var(--border-divider)] pb-2.5">
              <div className="flex items-center gap-1.5" role="tablist">
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === "extracted"}
                  onClick={() => setActiveTab("extracted")}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[12px] font-medium transition-all cursor-pointer ${
                    activeTab === "extracted"
                      ? "bg-[var(--bg-surface)] text-[var(--text-strong)] border border-[var(--cosmic-rim-active)] shadow-[var(--cosmic-glow-soft)]"
                      : "text-[var(--text-muted)] hover:text-[var(--text-primary)] border border-transparent"
                  }`}
                >
                  <BookOpen className="h-3.5 w-3.5" />
                  Extracted Content
                </button>

                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === "chunks"}
                  onClick={() => setActiveTab("chunks")}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[12px] font-medium transition-all cursor-pointer ${
                    activeTab === "chunks"
                      ? "bg-[var(--bg-surface)] text-[var(--text-strong)] border border-[var(--cosmic-rim-active)] shadow-[var(--cosmic-glow-soft)]"
                      : "text-[var(--text-muted)] hover:text-[var(--text-primary)] border border-transparent"
                  }`}
                >
                  <Layers className="h-3.5 w-3.5" />
                  Knowledge Chunks ({extraction.chunks_count})
                </button>
              </div>
            </div>

            {activeTab === "extracted" ? (
              extraction.has_extraction && extraction.normalized_text ? (
                <div className="space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11.5px] text-[var(--text-muted)]">
                    <span>
                      Showing {extraction.returned_chars.toLocaleString()} of{" "}
                      {extraction.total_chars.toLocaleString()} normalized characters
                    </span>
                    {extraction.truncated && (
                      <span className="text-[#F59E0B]">
                        Truncated at 50,000 characters for preview safety
                      </span>
                    )}
                  </div>
                  <div className="max-h-96 overflow-y-auto rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-4 text-[12.5px] leading-relaxed text-[var(--text-body)] whitespace-pre-wrap break-words font-mono">
                    {extraction.normalized_text}
                  </div>
                </div>
              ) : (
                <EmptyState
                  icon={<FileText className="h-5 w-5" />}
                  title="Extracted Content Unavailable"
                  description={
                    lifecycle?.isActive
                      ? "Document text extraction is currently running. Content will appear automatically once complete."
                      : isExtractable
                      ? "No normalized text extraction exists yet for this document. Use Re-extract above if eligible."
                      : "This file format does not support text extraction in the Knowledge Base."
                  }
                />
              )
            ) : loadingChunks ? (
              <div className="space-y-2">
                {Array.from({ length: 4 }).map((_, idx) => (
                  <Skeleton key={idx} className="h-24 rounded-xl" />
                ))}
              </div>
            ) : chunksError ? (
              <EmptyState
                icon={<AlertCircle className="h-5 w-5" />}
                title="Failed to Load Chunks"
                description={chunksError}
              />
            ) : chunks.length === 0 ? (
              <EmptyState
                icon={<Layers className="h-5 w-5" />}
                title="No Knowledge Chunks Found"
                description="Chunks are created after normalized text extraction succeeds."
              />
            ) : (
              <div className="space-y-3">
                {chunks.map((chunk) => {
                  const isHighlighted =
                    Boolean(highlightChunkId) && chunk.id === highlightChunkId;
                  return (
                    <div
                      key={chunk.id}
                      className={`cosmic-card rounded-xl border p-3.5 space-y-2 ${
                        isHighlighted
                          ? "border-[var(--cosmic-rim-active)] shadow-[var(--cosmic-glow-soft)]"
                          : "border-[var(--cosmic-rim-border)]"
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--text-muted)]">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="inline-flex items-center gap-1 rounded border border-[var(--border-default)] bg-[var(--bg-card)] px-2 py-0.5 font-mono font-medium text-[var(--text-primary)]">
                            <Hash className="h-3 w-3" />
                            Chunk #{chunk.chunk_index + 1}
                          </span>
                          <span className="inline-flex items-center rounded border border-[var(--border-divider)] bg-[var(--bg-card)] px-2 py-0.5 text-[var(--text-body)]">
                            {chunk.page_numbers.length > 0
                              ? `Page${chunk.page_numbers.length > 1 ? "s" : ""} ${chunk.page_numbers.join(", ")}`
                              : "Full Document"}
                          </span>
                          <span className="font-mono">
                            ~{chunk.token_count_estimate} tokens
                          </span>
                        </div>
                        <span className="font-mono text-[10.5px]">
                          Chars {chunk.start_char}–{chunk.end_char}
                        </span>
                      </div>
                      <p className="text-[12.5px] leading-relaxed text-[var(--text-body)] whitespace-pre-wrap break-words">
                        {chunk.content}
                      </p>
                    </div>
                  );
                })}

                <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-[12px] text-[var(--text-muted)]">
                  <span>
                    Showing {chunksOffset + 1}–
                    {Math.min(chunksOffset + chunks.length, totalChunks)} of{" "}
                    {totalChunks} chunks
                  </span>
                  <div className="flex items-center gap-2">
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() =>
                        setChunksOffset((prev) =>
                          Math.max(0, prev - CHUNKS_PAGE_SIZE)
                        )
                      }
                      disabled={chunksOffset === 0}
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                      Previous
                    </Button>
                    <span className="font-mono text-[11px]">
                      Page {currentPage} / {totalPages}
                    </span>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() =>
                        setChunksOffset((prev) => prev + CHUNKS_PAGE_SIZE)
                      }
                      disabled={chunksOffset + chunks.length >= totalChunks}
                    >
                      Next
                      <ChevronRight className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
              </div>
            )}

            <div className="flex justify-end pt-2 border-t border-[var(--border-divider)]">
              <Button variant="secondary" size="sm" onClick={onClose}>
                Close
              </Button>
            </div>
          </>
        ) : null}
      </div>
    </Modal>
  );
}
