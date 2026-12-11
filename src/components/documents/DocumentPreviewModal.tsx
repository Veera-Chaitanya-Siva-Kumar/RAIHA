"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  AlertCircle,
  Download,
  MessageSquareText,
  RotateCw,
  Trash2,
} from "lucide-react";
import { DocumentStatusBadge } from "@/components/documents/DocumentStatusBadge";
import { TypeBadge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { FileTypeIcon } from "@/components/ui/FileTypeIcon";
import { Modal } from "@/components/ui/Modal";
import { Skeleton } from "@/components/ui/Skeleton";
import { useApp } from "@/context/AppContext";
import { ApiError } from "@/lib/api/client";
import { buildDocumentAnalysisPrompt } from "@/lib/chat/ragChatHelpers";
import {
  downloadDocumentBlob,
  fetchDocumentById,
  fetchDocumentProcessingStatus,
} from "@/lib/api/documents";
import type { ApiDocumentProcessingStatus } from "@/lib/api/types";
import { deriveDocumentLifecycleState } from "@/lib/documents/processingStatus";
import type { DocumentItem } from "@/types";

interface DocumentPreviewModalProps {
  document: DocumentItem | null;
  onClose: () => void;
  onDownload: (doc: DocumentItem) => void;
  onRequestDelete: (doc: DocumentItem) => void;
}

function isTextPreviewable(doc: DocumentItem): boolean {
  return (
    doc.mimeType.startsWith("text/") ||
    doc.mimeType === "application/json" ||
    doc.mimeType === "application/javascript" ||
    doc.mimeType === "application/typescript" ||
    /\.(txt|md|csv|json|py|ts|tsx|js)$/i.test(doc.name)
  );
}

export function DocumentPreviewModal({
  document,
  onClose,
  onDownload,
  onRequestDelete,
}: DocumentPreviewModalProps) {
  const router = useRouter();
  const {
    embeddingEnabled,
    createConversation,
    retryDocumentProcessing,
    retryDocumentEmbedding,
    addToast,
  } = useApp();

  const [previewState, setPreviewState] = useState<{
    docId: string;
    snippet: string | null;
    statusDetail: ApiDocumentProcessingStatus | null;
  } | null>(null);
  const [retrying, setRetrying] = useState(false);

  useEffect(() => {
    if (!document) return;
    const targetDoc = document;
    let cancelled = false;
    const controller = new AbortController();

    async function loadPreview() {
      let statusDetail: ApiDocumentProcessingStatus | null = null;
      let snippet: string | null = null;
      try {
        const [, procStatus] = await Promise.all([
          fetchDocumentById(targetDoc.id),
          fetchDocumentProcessingStatus(targetDoc.id, controller.signal),
        ]);
        statusDetail = procStatus;
        if (isTextPreviewable(targetDoc)) {
          const blob = await downloadDocumentBlob(targetDoc.id);
          snippet = (await blob.text()).slice(0, 6000);
        }
      } catch {
        snippet = null;
      }
      if (!cancelled) {
        setPreviewState({ docId: targetDoc.id, snippet, statusDetail });
      }
    }

    void loadPreview();

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [document]);

  if (!document) return null;

  const isLoaded = previewState?.docId === document.id;
  const loading = !isLoaded;
  const textSnippet = isLoaded ? previewState.snippet : null;
  const statusDetail = isLoaded ? previewState.statusDetail : null;
  const lifecycle = deriveDocumentLifecycleState({
    doc: document,
    statusDetail,
    embeddingEnabled,
  });

  async function handleRetry(kind: "processing" | "embedding") {
    if (!document || retrying) return;
    setRetrying(true);
    try {
      if (kind === "processing") {
        await retryDocumentProcessing(document.id);
      } else {
        await retryDocumentEmbedding(document.id);
      }
      const refreshed = await fetchDocumentProcessingStatus(document.id);
      setPreviewState((prev) =>
        prev && prev.docId === document.id
          ? { ...prev, statusDetail: refreshed }
          : prev
      );
      addToast({
        title:
          kind === "processing"
            ? `Re-queued extraction for ${document.name}`
            : `Queued embedding for ${document.name}`,
        variant: "success",
      });
    } catch (err) {
      addToast({
        title: "Retry failed",
        description:
          err instanceof ApiError ? err.message : "Could not queue retry job.",
        variant: "error",
      });
    } finally {
      setRetrying(false);
    }
  }

  function handleAskRaiha() {
    if (!document) return;
    createConversation(buildDocumentAnalysisPrompt(document.name), {
      documentId: document.id,
      projectId: null,
    });
    onClose();
    router.push("/ai-chat");
  }

  return (
    <Modal
      open={Boolean(document)}
      onClose={onClose}
      title={document.name}
      subtitle={`Project: ${document.project} • Uploaded ${document.uploadedAt}`}
      maxWidthClass="max-w-2xl"
    >
      <div className="space-y-4">
        <div className="grid grid-cols-2 gap-3 rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3.5 sm:grid-cols-4">
          <div className="flex items-center gap-2.5">
            <FileTypeIcon type={document.type} />
            <div>
              <p className="text-[10.5px] text-[var(--text-muted)]">Format</p>
              <div className="mt-0.5">
                <TypeBadge label={document.type} />
              </div>
            </div>
          </div>

          <div>
            <p className="text-[10.5px] text-[var(--text-muted)]">Size</p>
            <p className="mt-1 text-xs font-medium text-[var(--text-primary)]">
              {document.sizeLabel}
            </p>
          </div>

          <div>
            <p className="text-[10.5px] text-[var(--text-muted)]">Project</p>
            <p className="mt-1 text-xs font-medium text-[var(--text-primary)]">
              {document.project}
            </p>
          </div>

          <div>
            <p className="text-[10.5px] text-[var(--text-muted)]">Status</p>
            <div className="mt-1">
              <DocumentStatusBadge
                label={lifecycle.label}
                tone={lifecycle.tone}
                isActive={lifecycle.isActive}
              />
            </div>
          </div>
        </div>

        <div className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3.5 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs font-semibold text-[var(--text-secondary)]">
              Processing &amp; Vector Index
            </p>
            {(lifecycle.canRetryProcessing || lifecycle.canRetryEmbedding) && (
              <div className="flex items-center gap-2">
                {lifecycle.canRetryProcessing && (
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={retrying}
                    onClick={() => void handleRetry("processing")}
                  >
                    <RotateCw
                      className={`h-3 w-3 ${retrying ? "animate-spin" : ""}`}
                    />
                    <span>{retrying ? "Queueing..." : "Retry Extraction"}</span>
                  </Button>
                )}
                {lifecycle.canRetryEmbedding && (
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={retrying}
                    onClick={() => void handleRetry("embedding")}
                  >
                    <RotateCw
                      className={`h-3 w-3 ${retrying ? "animate-spin" : ""}`}
                    />
                    <span>{retrying ? "Queueing..." : "Retry Embedding"}</span>
                  </Button>
                )}
              </div>
            )}
          </div>

          <div className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-5">
            <div>
              <p className="text-[10.5px] text-[var(--text-muted)]">Extraction</p>
              <p className="mt-0.5 font-medium text-[var(--text-primary)]">
                {lifecycle.extractionLabel}
              </p>
            </div>
            <div>
              <p className="text-[10.5px] text-[var(--text-muted)]">Chunks</p>
              <p className="mt-0.5 font-medium tabular-nums text-[var(--text-primary)]">
                {statusDetail ? statusDetail.chunks_count : "—"}
              </p>
            </div>
            <div>
              <p className="text-[10.5px] text-[var(--text-muted)]">Embedding</p>
              <p className="mt-0.5 font-medium text-[var(--text-primary)]">
                {lifecycle.embeddingLabel}
              </p>
            </div>
            <div>
              <p className="text-[10.5px] text-[var(--text-muted)]">Model</p>
              <p className="mt-0.5 truncate font-mono text-[11px] text-[var(--text-secondary)]">
                {statusDetail?.embedded_model ?? document.embeddedModel ?? "—"}
              </p>
            </div>
            <div>
              <p className="text-[10.5px] text-[var(--text-muted)]">Dimensions</p>
              <p className="mt-0.5 font-medium tabular-nums text-[var(--text-primary)]">
                {statusDetail?.embedded_dimensions ?? document.embeddedDimensions
                  ? `${statusDetail?.embedded_dimensions ?? document.embeddedDimensions}d`
                  : "—"}
              </p>
            </div>
          </div>

          {lifecycle.safeErrorMessage && (
            <div className="flex items-center gap-2 rounded-lg border border-[#F59E0B]/30 bg-[var(--bg-surface)] px-3 py-2 text-[11.5px] text-[var(--text-secondary)]">
              <AlertCircle className="h-3.5 w-3.5 shrink-0 text-[#F59E0B]" />
              <span>{lifecycle.safeErrorMessage}</span>
            </div>
          )}
        </div>

        <div className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] px-3.5 py-2.5 text-xs text-[var(--text-muted)]">
          <span className="text-[var(--text-secondary)] font-medium">MIME:</span>{" "}
          {document.mimeType} •{" "}
          <span className="text-[var(--text-secondary)] font-medium">Stored Key:</span>{" "}
          <span className="font-mono">{document.serverFilename}</span>
        </div>

        <div>
          <p className="mb-1.5 text-xs font-semibold text-[var(--text-secondary)]">
            Document Preview
          </p>
          {loading ? (
            <Skeleton className="h-36 w-full" />
          ) : textSnippet !== null ? (
            <pre className="max-h-56 overflow-y-auto whitespace-pre-wrap rounded-xl border border-[var(--border-divider)] bg-[var(--bg-code)] p-4 font-mono text-xs leading-relaxed text-[var(--text-secondary)]">
              {textSnippet || "(Empty text document)"}
            </pre>
          ) : (
            <div className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-code)] p-4 text-xs leading-relaxed text-[var(--text-muted)]">
              Binary {document.type} file stored securely on the backend (
              <span className="text-[var(--text-secondary)] font-medium">{lifecycle.label}</span>
              {statusDetail && statusDetail.chunks_count > 0
                ? `, ${statusDetail.chunks_count} extracted chunks`
                : ""}
              ). Use{" "}
              <span className="text-[var(--text-primary)] font-medium">Download</span> to
              retrieve the original file.
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
          <Button
            variant="danger"
            size="sm"
            onClick={() => {
              onClose();
              onRequestDelete(document);
            }}
          >
            <Trash2 className="h-3.5 w-3.5" />
            <span>Delete</span>
          </Button>

          <div className="flex flex-wrap items-center gap-2.5">
            <Button
              variant="secondary"
              size="sm"
              onClick={() => onDownload(document)}
            >
              <Download className="h-3.5 w-3.5" />
              <span>Download</span>
            </Button>
            <Button variant="primary" size="sm" onClick={handleAskRaiha}>
              <MessageSquareText className="h-3.5 w-3.5" />
              <span>Ask RAIHA</span>
            </Button>
          </div>
        </div>
      </div>
    </Modal>
  );
}
