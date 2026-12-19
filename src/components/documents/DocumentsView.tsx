"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useRouter, useSearchParams } from "next/navigation";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock,
  Download,
  Eye,
  FilePlus2,
  FileText,
  MessageSquareText,
  MoreHorizontal,
  RefreshCw,
  RotateCw,
  Search,
  Trash2,
  UploadCloud,
} from "lucide-react";
import { CosmicPageHero } from "@/components/brand/CosmicPageHero";
import { DeleteConfirmModal } from "@/components/documents/DeleteConfirmModal";
import { DocumentPreviewModal } from "@/components/documents/DocumentPreviewModal";
import { DocumentStatusBadge } from "@/components/documents/DocumentStatusBadge";
import { UploadModal } from "@/components/documents/UploadModal";
import { TypeBadge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Dropdown } from "@/components/ui/Dropdown";
import { EmptyState } from "@/components/ui/EmptyState";
import { FileTypeIcon } from "@/components/ui/FileTypeIcon";
import { Skeleton } from "@/components/ui/Skeleton";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
import { ApiError } from "@/lib/api/client";
import { fetchDocumentProcessingStatus } from "@/lib/api/documents";
import type { ApiDocumentProcessingStatus } from "@/lib/api/types";
import { buildDocumentAnalysisPrompt } from "@/lib/chat/ragChatHelpers";
import {
  calculateFloatingMenuPosition,
  type FloatingMenuCoords,
} from "@/lib/documents/menuPosition";
import {
  deriveDocumentLifecycleState,
  getNextPollDelayMs,
} from "@/lib/documents/processingStatus";
import type { DocumentItem } from "@/types";

const PAGE_SIZE = 8;

export function DocumentsView() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { isAuthenticated } = useAuth();
  const {
    documents,
    projects,
    embeddingEnabled,
    isLoadingDocuments,
    documentsError,
    refreshDocuments,
    uploadDocument,
    deleteDocument,
    downloadDocument,
    retryDocumentProcessing,
    retryDocumentEmbedding,
    createConversation,
    addToast,
    notifyEvent,
  } = useApp();

  const qParam = searchParams.get("q") ?? "";
  const projectParam = searchParams.get("project_id") ?? "ALL";

  const [queryState, setQueryState] = useState<{
    base: string;
    value: string;
  } | null>(null);
  const searchQuery =
    queryState && queryState.base === qParam ? queryState.value : qParam;

  const [typeFilter, setTypeFilter] = useState("ALL");
  const [projectState, setProjectState] = useState<{
    base: string;
    value: string;
  } | null>(null);
  const projectFilter =
    projectState && projectState.base === projectParam
      ? projectState.value
      : projectParam;

  const [sortBy, setSortBy] = useState("recent");
  const [currentPage, setCurrentPage] = useState(1);

  const [uploadModalOpen, setUploadModalOpen] = useState(false);
  const [previewDoc, setPreviewDoc] = useState<DocumentItem | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<DocumentItem | null>(null);
  const [openMenuId, setOpenMenuId] = useState<string | null>(null);
  const [menuCoords, setMenuCoords] = useState<FloatingMenuCoords | null>(null);
  const [expandedDocId, setExpandedDocId] = useState<string | null>(null);
  const [statusDetails, setStatusDetails] = useState<
    Record<string, ApiDocumentProcessingStatus>
  >({});
  const [retryingIds, setRetryingIds] = useState<Record<string, boolean>>({});
  const [isPageDragOver, setIsPageDragOver] = useState(false);
  const menuContainerRef = useRef<HTMLDivElement>(null);
  const portalMenuRef = useRef<HTMLDivElement>(null);
  const activeTriggerRef = useRef<HTMLButtonElement | null>(null);
  const pollAttemptRef = useRef<number>(0);

  // Refresh latest document statuses whenever user returns to Documents page
  useEffect(() => {
    if (!isAuthenticated) return;
    void refreshDocuments();
  }, [isAuthenticated, refreshDocuments]);

  const lifecycleByDocId = useMemo(() => {
    const map = new Map<
      string,
      ReturnType<typeof deriveDocumentLifecycleState>
    >();
    for (const doc of documents) {
      map.set(
        doc.id,
        deriveDocumentLifecycleState({
          doc,
          statusDetail: statusDetails[doc.id] ?? null,
          embeddingEnabled,
        })
      );
    }
    return map;
  }, [documents, embeddingEnabled, statusDetails]);

  const activeDocIds = useMemo(
    () =>
      documents
        .filter((doc) => {
          const state = lifecycleByDocId.get(doc.id);
          return state ? !state.isTerminal : false;
        })
        .map((d) => d.id),
    [documents, lifecycleByDocId]
  );
  const activeDocIdsKey = activeDocIds.join(",");

  const fetchSingleStatus = useCallback(
    async (docId: string, signal?: AbortSignal) => {
      try {
        const detail = await fetchDocumentProcessingStatus(docId, signal);
        setStatusDetails((prev) => ({ ...prev, [docId]: detail }));
        return detail;
      } catch {
        return null;
      }
    },
    []
  );

  // Live poll processing status for active (non-terminal) documents with backoff
  useEffect(() => {
    if (!isAuthenticated || !activeDocIdsKey) {
      pollAttemptRef.current = 0;
      return;
    }

    const idsToPoll = activeDocIdsKey.split(",").filter(Boolean);
    if (idsToPoll.length === 0) return;

    let cancelled = false;
    let timerId: ReturnType<typeof setTimeout> | null = null;
    const controller = new AbortController();

    async function runPollTick() {
      const results = await Promise.allSettled(
        idsToPoll.map((id) => fetchDocumentProcessingStatus(id, controller.signal))
      );
      if (cancelled || controller.signal.aborted) return;

      const updated: Record<string, ApiDocumentProcessingStatus> = {};
      let reachedTerminal = false;

      results.forEach((res, idx) => {
        if (res.status === "fulfilled") {
          const detail = res.value;
          const docId = idsToPoll[idx];
          updated[docId] = detail;
          const matchingDoc = documents.find((d) => d.id === docId);
          if (matchingDoc) {
            const nextState = deriveDocumentLifecycleState({
              doc: matchingDoc,
              statusDetail: detail,
              embeddingEnabled,
            });
            if (nextState.isTerminal) {
              reachedTerminal = true;
              const failed =
                detail.processing_status === "failed" ||
                detail.embedding_status === "failed";
              notifyEvent({
                title: failed
                  ? `${matchingDoc.name} processing failed`
                  : `${matchingDoc.name} ready`,
                description: nextState.label,
                category: "document_status",
                variant: failed ? "error" : "success",
              });
            }
          }
        }
      });

      if (Object.keys(updated).length > 0) {
        setStatusDetails((prev) => ({ ...prev, ...updated }));
      }
      if (reachedTerminal) {
        void refreshDocuments();
      }

      pollAttemptRef.current += 1;
      if (!cancelled && !reachedTerminal) {
        timerId = setTimeout(
          () => void runPollTick(),
          getNextPollDelayMs(pollAttemptRef.current)
        );
      }
    }

    timerId = setTimeout(
      () => void runPollTick(),
      getNextPollDelayMs(pollAttemptRef.current)
    );

    return () => {
      cancelled = true;
      controller.abort();
      if (timerId !== null) clearTimeout(timerId);
    };
  }, [
    activeDocIdsKey,
    documents,
    embeddingEnabled,
    isAuthenticated,
    notifyEvent,
    refreshDocuments,
  ]);

  function setSearchQuery(nextValue: string) {
    setQueryState({ base: qParam, value: nextValue });
    setCurrentPage(1);
  }

  function setProjectFilter(nextValue: string) {
    setProjectState({ base: projectParam, value: nextValue });
    setCurrentPage(1);
  }

  const closeRowMenu = useCallback(() => {
    setOpenMenuId(null);
    setMenuCoords(null);
    activeTriggerRef.current = null;
  }, []);

  const measureAndPlaceMenu = useCallback(
    (docId: string, triggerEl: HTMLButtonElement | null) => {
      if (!triggerEl) {
        closeRowMenu();
        return;
      }
      const triggerRect = triggerEl.getBoundingClientRect();
      const measuredRect = portalMenuRef.current?.getBoundingClientRect();
      const menuWidth = measuredRect?.width || 208;
      const menuHeight = measuredRect?.height || 184;

      setMenuCoords(
        calculateFloatingMenuPosition({
          triggerRect,
          menuWidth,
          menuHeight,
          viewportWidth: window.innerWidth,
          viewportHeight: window.innerHeight,
        })
      );
      void docId;
    },
    [closeRowMenu]
  );

  const handleToggleRowMenu = useCallback(
    (docId: string, triggerEl: HTMLButtonElement) => {
      if (openMenuId === docId) {
        closeRowMenu();
        return;
      }
      activeTriggerRef.current = triggerEl;
      setOpenMenuId(docId);
      measureAndPlaceMenu(docId, triggerEl);
    },
    [closeRowMenu, measureAndPlaceMenu, openMenuId]
  );

  useEffect(() => {
    if (!openMenuId) return;

    const rafId = window.requestAnimationFrame(() => {
      measureAndPlaceMenu(openMenuId, activeTriggerRef.current);
    });

    function handleOutside(e: MouseEvent) {
      const target = e.target as Node;
      const inMenu = portalMenuRef.current?.contains(target) ?? false;
      const inTrigger = activeTriggerRef.current?.contains(target) ?? false;
      if (!inMenu && !inTrigger) {
        closeRowMenu();
      }
    }

    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        closeRowMenu();
      }
    }

    function handleViewportChange() {
      measureAndPlaceMenu(openMenuId!, activeTriggerRef.current);
    }

    document.addEventListener("mousedown", handleOutside);
    window.addEventListener("keydown", handleKeyDown);
    window.addEventListener("resize", handleViewportChange);
    window.addEventListener("scroll", handleViewportChange, true);
    return () => {
      window.cancelAnimationFrame(rafId);
      document.removeEventListener("mousedown", handleOutside);
      window.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("resize", handleViewportChange);
      window.removeEventListener("scroll", handleViewportChange, true);
    };
  }, [closeRowMenu, measureAndPlaceMenu, openMenuId]);

  const projectOptions = useMemo(
    () => [
      { label: "All Projects", value: "ALL" },
      { label: "Unassigned", value: "UNASSIGNED" },
      ...projects.map((p) => ({ label: p.name, value: p.id })),
    ],
    [projects]
  );

  const filteredDocuments = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const list = documents.filter((doc) => {
      const matchesSearch =
        !q ||
        doc.name.toLowerCase().includes(q) ||
        doc.project.toLowerCase().includes(q) ||
        doc.type.toLowerCase().includes(q);
      const matchesType = typeFilter === "ALL" || doc.type === typeFilter;
      const matchesProject =
        projectFilter === "ALL"
          ? true
          : projectFilter === "UNASSIGNED"
          ? doc.projectId === null
          : doc.projectId === projectFilter;
      return matchesSearch && matchesType && matchesProject;
    });

    return [...list].sort((a, b) => {
      switch (sortBy) {
        case "name-asc":
          return a.name.localeCompare(b.name);
        case "name-desc":
          return b.name.localeCompare(a.name);
        case "size-desc":
          return b.sizeBytes - a.sizeBytes;
        case "size-asc":
          return a.sizeBytes - b.sizeBytes;
        case "recent":
        default:
          return b.uploadedTimestamp - a.uploadedTimestamp;
      }
    });
  }, [documents, searchQuery, typeFilter, projectFilter, sortBy]);

  const totalPages = Math.max(1, Math.ceil(filteredDocuments.length / PAGE_SIZE));
  const safePage = Math.min(currentPage, totalPages);
  const startIdx = (safePage - 1) * PAGE_SIZE;
  const paginatedDocs = filteredDocuments.slice(startIdx, startIdx + PAGE_SIZE);

  async function handleDownload(doc: DocumentItem) {
    try {
      await downloadDocument(doc);
      addToast({
        title: `Downloaded ${doc.name}`,
        variant: "success",
      });
    } catch (err) {
      addToast({
        title: `Failed to download ${doc.name}`,
        description:
          err instanceof ApiError ? err.message : "Download failed.",
        variant: "error",
      });
    }
  }

  async function handleDeleteConfirm(doc: DocumentItem) {
    try {
      await deleteDocument(doc.id);
      addToast({
        title: `Deleted ${doc.name}`,
        variant: "default",
      });
    } catch (err) {
      addToast({
        title: `Failed to delete ${doc.name}`,
        description:
          err instanceof ApiError ? err.message : "Delete failed.",
        variant: "error",
      });
    }
  }

  function handleToggleDetails(doc: DocumentItem) {
    const nextExpanded = expandedDocId === doc.id ? null : doc.id;
    setExpandedDocId(nextExpanded);
    if (nextExpanded) {
      void fetchSingleStatus(doc.id);
    }
  }

  async function handleRetryProcessing(doc: DocumentItem) {
    if (retryingIds[doc.id]) return;
    setRetryingIds((prev) => ({ ...prev, [doc.id]: true }));
    try {
      await retryDocumentProcessing(doc.id);
      await fetchSingleStatus(doc.id);
      pollAttemptRef.current = 0;
      addToast({
        title: `Re-queued extraction for ${doc.name}`,
        variant: "success",
      });
    } catch (err) {
      addToast({
        title: `Failed to retry extraction for ${doc.name}`,
        description:
          err instanceof ApiError ? err.message : "Retry request failed.",
        variant: "error",
      });
    } finally {
      setRetryingIds((prev) => ({ ...prev, [doc.id]: false }));
    }
  }

  async function handleRetryEmbedding(doc: DocumentItem) {
    if (retryingIds[doc.id]) return;
    setRetryingIds((prev) => ({ ...prev, [doc.id]: true }));
    try {
      await retryDocumentEmbedding(doc.id);
      await fetchSingleStatus(doc.id);
      pollAttemptRef.current = 0;
      addToast({
        title: `Queued embedding for ${doc.name}`,
        variant: "success",
      });
    } catch (err) {
      addToast({
        title: `Failed to retry embedding for ${doc.name}`,
        description:
          err instanceof ApiError ? err.message : "Embedding retry failed.",
        variant: "error",
      });
    } finally {
      setRetryingIds((prev) => ({ ...prev, [doc.id]: false }));
    }
  }

  async function handleDirectDrop(e: React.DragEvent) {
    e.preventDefault();
    setIsPageDragOver(false);
    const files = e.dataTransfer.files;
    if (!files || files.length === 0) return;

    const targetProj =
      projectFilter !== "ALL" && projectFilter !== "UNASSIGNED"
        ? projectFilter
        : null;

    let uploaded = 0;
    try {
      for (const file of Array.from(files)) {
        await uploadDocument({ file, projectId: targetProj });
        uploaded++;
      }
      addToast({
        title:
          uploaded === 1
            ? `Uploaded ${files[0].name}`
            : `Uploaded ${uploaded} documents`,
        variant: "success",
      });
    } catch (err) {
      addToast({
        title: "Drop upload failed",
        description:
          err instanceof ApiError ? err.message : "File validation failed.",
        variant: "error",
      });
    }
  }

  const docMetrics = useMemo(() => {
    let indexed = 0;
    let attention = 0;
    for (const d of documents) {
      const lc = lifecycleByDocId.get(d.id);
      if (!lc) continue;
      if (lc.canRetryProcessing || lc.canRetryEmbedding || lc.tone === "error") {
        attention += 1;
      } else if (lc.tone === "success" && lc.isTerminal) {
        indexed += 1;
      }
    }
    return {
      total: documents.length,
      indexed,
      processing: activeDocIds.length,
      attention,
    };
  }, [documents, lifecycleByDocId, activeDocIds.length]);

  const showingFrom = filteredDocuments.length === 0 ? 0 : startIdx + 1;
  const showingTo = Math.min(
    startIdx + paginatedDocs.length,
    filteredDocuments.length
  );

  return (
    <div
      className="relative space-y-6"
      onDragOver={(e) => {
        e.preventDefault();
        setIsPageDragOver(true);
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node)) {
          setIsPageDragOver(false);
        }
      }}
      onDrop={handleDirectDrop}
    >
      {/* Drag-and-drop overlay */}
      {isPageDragOver && (
        <div className="fixed inset-0 z-40 flex items-center justify-center bg-black/75 p-6 backdrop-blur-xs">
          <div className="cosmic-card flex max-w-md flex-col items-center rounded-2xl border-2 border-dashed border-[var(--cosmic-rim-active)] px-10 py-12 text-center shadow-2xl">
            <UploadCloud className="mb-3 h-10 w-10 text-[var(--text-strong)]" />
            <p className="text-base font-semibold text-[var(--text-strong)]">
              Drop documents to upload
            </p>
            <p className="mt-1 text-xs text-[var(--text-muted)]">
              Files will be validated and saved to PostgreSQL storage.
            </p>
          </div>
        </div>
      )}

      {/* Cosmic Planetary Hero Header */}
      <CosmicPageHero
        title="Documents"
        description="Upload, extract, index, and manage your enterprise workspace documents across projects and AI pipelines."
        artwork="planetary-horizon"
        eyebrow={
          <>
            <span>Ingestion Storage</span>
            <span>•</span>
            <span>PostgreSQL + Vector Pipeline</span>
          </>
        }
        actions={
          <>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => void refreshDocuments()}
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${isLoadingDocuments ? "animate-spin" : ""}`}
              />
              <span>Refresh</span>
            </Button>
            <Button
              variant="primary"
              onClick={() => setUploadModalOpen(true)}
            >
              <FilePlus2 className="h-4 w-4" />
              <span>Upload Document</span>
            </Button>
          </>
        }
      />

      {/* Document Pipeline KPIs */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Card variant="interactive" className="p-4">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
              Total Documents
            </span>
            <FileText className="h-4 w-4 text-[var(--text-muted)]" />
          </div>
          <p className="mt-2 text-2xl font-semibold tabular-nums text-[var(--text-strong)]">
            {docMetrics.total}
          </p>
          <p className="mt-1 text-[11px] text-[var(--text-muted)]">
            Stored in workspace repository
          </p>
        </Card>

        <Card variant="interactive" className="p-4">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
              Indexed &amp; Ready
            </span>
            <CheckCircle2 className="h-4 w-4 text-[#10B981]" />
          </div>
          <p className="mt-2 text-2xl font-semibold tabular-nums text-[var(--text-strong)]">
            {docMetrics.indexed}
          </p>
          <p className="mt-1 text-[11px] text-[var(--text-muted)]">
            Ready for grounded RAG chat
          </p>
        </Card>

        <Card variant="interactive" className="p-4">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
              Processing
            </span>
            <Clock className="h-4 w-4 text-[var(--text-muted)]" />
          </div>
          <p className="mt-2 text-2xl font-semibold tabular-nums text-[var(--text-strong)]">
            {docMetrics.processing}
          </p>
          <p className="mt-1 text-[11px] text-[var(--text-muted)]">
            Active extraction or embedding
          </p>
        </Card>

        <Card variant="interactive" className="p-4">
          <div className="flex items-center justify-between">
            <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
              Attention Needed
            </span>
            <AlertCircle
              className={`h-4 w-4 ${
                docMetrics.attention > 0 ? "text-[#EF4444]" : "text-[var(--text-muted)]"
              }`}
            />
          </div>
          <p
            className={`mt-2 text-2xl font-semibold tabular-nums ${
              docMetrics.attention > 0 ? "text-[#EF4444]" : "text-[var(--text-strong)]"
            }`}
          >
            {docMetrics.attention}
          </p>
          <p className="mt-1 text-[11px] text-[var(--text-muted)]">
            Eligible for extraction or index retry
          </p>
        </Card>
      </div>

      {/* Search & Filters Toolbar */}
      <Card variant="glass" className="p-3">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--text-muted)]" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search documents..."
              className="h-9 w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] pl-10 pr-4 text-[13px] text-[var(--text-primary)] placeholder-[var(--text-muted)] transition-colors focus:border-[var(--cosmic-rim-active)] focus:outline-none"
            />
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
          <Dropdown
            value={typeFilter}
            onChange={(val) => {
              setTypeFilter(val);
              setCurrentPage(1);
            }}
            className="min-w-[132px]"
            options={[
              { label: "All Types", value: "ALL" },
              { label: "PDF", value: "PDF" },
              { label: "DOCX", value: "DOCX" },
              { label: "CSV", value: "CSV" },
              { label: "FIGMA", value: "FIGMA" },
              { label: "TXT", value: "TXT" },
              { label: "CODE", value: "CODE" },
            ]}
          />

          <Dropdown
            value={projectFilter}
            onChange={setProjectFilter}
            className="min-w-[144px]"
            options={projectOptions}
          />

          <Dropdown
            prefixLabel="Sort by:"
            value={sortBy}
            onChange={(val) => {
              setSortBy(val);
              setCurrentPage(1);
            }}
            className="min-w-[168px]"
            options={[
              { label: "Recent", value: "recent" },
              { label: "Name (A–Z)", value: "name-asc" },
              { label: "Name (Z–A)", value: "name-desc" },
              { label: "Size (Largest)", value: "size-desc" },
              { label: "Size (Smallest)", value: "size-asc" },
            ]}
          />
          </div>
        </div>
      </Card>

      {/* Error banner */}
      {documentsError && (
        <div className="flex items-center justify-between gap-3 rounded-xl border border-[#EF4444]/35 bg-[#EF4444]/10 px-4 py-3 text-xs text-[#EF4444]">
          <span className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" />
            {documentsError}
          </span>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => void refreshDocuments()}
          >
            Retry
          </Button>
        </div>
      )}

      {/* Documents Table / Loading / Empty */}
      {isLoadingDocuments && documents.length === 0 ? (
        <Card className="p-5 space-y-3">
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-12 w-full" />
          <Skeleton className="h-12 w-full" />
          <Skeleton className="h-12 w-full" />
        </Card>
      ) : filteredDocuments.length === 0 ? (
        <EmptyState
          title={
            documents.length === 0
              ? "No documents uploaded yet"
              : "No documents match your filters"
          }
          description={
            documents.length === 0
              ? "Upload a PDF, DOCX, CSV, TXT, or source file to store it securely in your workspace."
              : "Try clearing your search query or filters, or upload a new enterprise document."
          }
          action={
            <div className="flex items-center gap-2.5">
              {documents.length > 0 && (
                <Button
                  variant="secondary"
                  onClick={() => {
                    setSearchQuery("");
                    setTypeFilter("ALL");
                    setProjectFilter("ALL");
                  }}
                >
                  Reset Filters
                </Button>
              )}
              <Button
                variant="primary"
                onClick={() => setUploadModalOpen(true)}
              >
                Upload Document
              </Button>
            </div>
          }
        />
      ) : (
        <Card variant="glass" ref={menuContainerRef} className="overflow-hidden">
          <div className="hidden md:block overflow-x-auto">
            <table className="w-full min-w-[760px] border-collapse text-left">
              <thead>
                <tr className="border-b border-[var(--border-divider)] bg-[var(--bg-recessed)]/75 text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                  <th className="py-3.5 pl-5 pr-4">Name</th>
                  <th className="py-3.5 px-4">Type</th>
                  <th className="py-3.5 px-4">Project</th>
                  <th className="py-3.5 px-4">Size</th>
                  <th className="py-3.5 px-4">Status</th>
                  <th className="py-3.5 px-4">Uploaded</th>
                  <th className="py-3.5 pl-4 pr-5 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--border-divider)]/80">
                {paginatedDocs.map((doc) => {
                  const menuOpen = openMenuId === doc.id;
                  const isExpanded = expandedDocId === doc.id;
                  const detail = statusDetails[doc.id] ?? null;
                  const lifecycle =
                    lifecycleByDocId.get(doc.id) ??
                    deriveDocumentLifecycleState({
                      doc,
                      statusDetail: detail,
                      embeddingEnabled,
                    });
                  const isRetrying = Boolean(retryingIds[doc.id]);
                  const activeModel =
                    detail?.embedded_model ?? doc.embeddedModel ?? "—";
                  const activeDimensions =
                    detail?.embedded_dimensions ?? doc.embeddedDimensions;
                  const chunksText = detail
                    ? detail.embedding_status === "processing" &&
                      detail.chunks_count > 0
                      ? `${detail.embedded_chunks_count}/${detail.chunks_count} indexed`
                      : `${detail.chunks_count}`
                    : "—";

                  return (
                    <React.Fragment key={doc.id}>
                      <tr className="group transition-colors hover:bg-[var(--bg-surface)]/60">
                        <td className="py-3.5 pl-5 pr-4">
                          <button
                            type="button"
                            onClick={() => setPreviewDoc(doc)}
                            className="flex items-center gap-3 text-left focus:outline-none cursor-pointer"
                          >
                            <FileTypeIcon type={doc.type} />
                            <span className="text-[13.5px] font-medium text-[var(--text-primary)] group-hover:underline">
                              {doc.name}
                            </span>
                          </button>
                        </td>

                        <td className="py-3.5 px-4">
                          <TypeBadge label={doc.type} />
                        </td>

                        <td className="py-3.5 px-4 text-[13px] text-[var(--text-secondary)]">
                          {doc.project}
                        </td>

                        <td className="py-3.5 px-4 text-[13px] tabular-nums text-[var(--text-secondary)]">
                          {doc.sizeLabel}
                        </td>

                        <td className="py-3.5 px-4">
                          <button
                            type="button"
                            onClick={() => handleToggleDetails(doc)}
                            title="View processing details"
                            aria-expanded={isExpanded}
                            className="inline-flex items-center gap-1.5 rounded-full focus:outline-none cursor-pointer"
                          >
                            <DocumentStatusBadge
                              label={lifecycle.label}
                              tone={lifecycle.tone}
                              isActive={lifecycle.isActive}
                            />
                            <ChevronDown
                              className={`h-3.5 w-3.5 text-[var(--text-muted)] transition-transform ${
                                isExpanded ? "rotate-180" : ""
                              }`}
                            />
                          </button>
                        </td>

                        <td className="py-3.5 px-4 text-[13px] text-[var(--text-body)]">
                          {doc.uploadedAt}
                        </td>

                        <td className="relative py-3.5 pl-4 pr-5 text-right">
                          <div className="inline-flex items-center justify-end gap-2">
                            <button
                              type="button"
                              onClick={() => void handleDownload(doc)}
                              aria-label={`Download ${doc.name}`}
                              title="Download"
                              className="rounded-lg p-1.5 text-[var(--text-body)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-strong)] cursor-pointer"
                            >
                              <Download className="h-4 w-4" />
                            </button>

                            <button
                              type="button"
                              aria-haspopup="menu"
                              aria-expanded={menuOpen}
                              onClick={(e) =>
                                handleToggleRowMenu(doc.id, e.currentTarget)
                              }
                              aria-label={`More actions for ${doc.name}`}
                              className="rounded-lg p-1.5 text-[var(--text-body)] transition-colors hover:bg-[var(--bg-hover)] hover:text-[var(--text-strong)] cursor-pointer"
                            >
                              <MoreHorizontal className="h-4 w-4" />
                            </button>
                          </div>
                        </td>
                      </tr>

                      {isExpanded && (
                        <tr className="bg-[var(--bg-recessed)]">
                          <td colSpan={7} className="px-5 py-3.5">
                            <div className="flex flex-col gap-3 rounded-xl border border-[var(--border-divider)] bg-[var(--bg-card)] p-3.5 sm:flex-row sm:items-center sm:justify-between">
                              <div className="grid flex-1 grid-cols-2 gap-3 text-xs sm:grid-cols-5">
                                <div>
                                  <p className="text-[10.5px] text-[var(--text-muted)]">
                                    Extraction Status
                                  </p>
                                  <p className="mt-0.5 font-medium text-[var(--text-primary)]">
                                    {lifecycle.extractionLabel}
                                  </p>
                                </div>
                                <div>
                                  <p className="text-[10.5px] text-[var(--text-muted)]">
                                    Chunk Count
                                  </p>
                                  <p className="mt-0.5 font-medium tabular-nums text-[var(--text-primary)]">
                                    {chunksText}
                                  </p>
                                </div>
                                <div>
                                  <p className="text-[10.5px] text-[var(--text-muted)]">
                                    Embedding Status
                                  </p>
                                  <p className="mt-0.5 font-medium text-[var(--text-primary)]">
                                    {lifecycle.embeddingLabel}
                                  </p>
                                </div>
                                <div>
                                  <p className="text-[10.5px] text-[var(--text-muted)]">
                                    Embedding Model
                                  </p>
                                  <p className="mt-0.5 truncate font-mono text-[11px] text-[var(--text-secondary)]">
                                    {activeModel}
                                  </p>
                                </div>
                                <div>
                                  <p className="text-[10.5px] text-[var(--text-muted)]">
                                    Dimensions
                                  </p>
                                  <p className="mt-0.5 font-medium tabular-nums text-[var(--text-primary)]">
                                    {activeDimensions ? `${activeDimensions}d` : "—"}
                                  </p>
                                </div>
                              </div>

                              {(lifecycle.canRetryProcessing ||
                                lifecycle.canRetryEmbedding) && (
                                <div className="flex shrink-0 items-center gap-2">
                                  {lifecycle.canRetryProcessing && (
                                    <Button
                                      size="sm"
                                      variant="secondary"
                                      disabled={isRetrying}
                                      onClick={() => void handleRetryProcessing(doc)}
                                    >
                                      <RotateCw
                                        className={`h-3.5 w-3.5 ${
                                          isRetrying ? "animate-spin" : ""
                                        }`}
                                      />
                                      <span>
                                        {isRetrying ? "Queueing..." : "Retry Extraction"}
                                      </span>
                                    </Button>
                                  )}
                                  {lifecycle.canRetryEmbedding && (
                                    <Button
                                      size="sm"
                                      variant="secondary"
                                      disabled={isRetrying}
                                      onClick={() => void handleRetryEmbedding(doc)}
                                    >
                                      <RotateCw
                                        className={`h-3.5 w-3.5 ${
                                          isRetrying ? "animate-spin" : ""
                                        }`}
                                      />
                                      <span>
                                        {isRetrying ? "Queueing..." : "Retry Embedding"}
                                      </span>
                                    </Button>
                                  )}
                                </div>
                              )}
                            </div>

                            {lifecycle.safeErrorMessage && (
                              <div className="mt-2 flex items-center gap-2 rounded-lg border border-[#F59E0B]/30 bg-[var(--bg-surface)] px-3 py-2 text-[11.5px] text-[var(--text-secondary)]">
                                <AlertCircle className="h-3.5 w-3.5 shrink-0 text-[#F59E0B]" />
                                <span>{lifecycle.safeErrorMessage}</span>
                              </div>
                            )}
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Mobile Responsive Document Cards */}
          <div className="divide-y divide-[var(--border-divider)] md:hidden">
            {paginatedDocs.map((doc) => {
              const menuOpen = openMenuId === doc.id;
              const detail = statusDetails[doc.id] ?? null;
              const lifecycle =
                lifecycleByDocId.get(doc.id) ??
                deriveDocumentLifecycleState({
                  doc,
                  statusDetail: detail,
                  embeddingEnabled,
                });
              const isExpanded = expandedDocId === doc.id;
              const isRetrying = Boolean(retryingIds[doc.id]);

              return (
                <div key={doc.id} className="p-4 space-y-2.5">
                  <div className="flex items-start justify-between gap-2">
                    <button
                      type="button"
                      onClick={() => setPreviewDoc(doc)}
                      className="flex items-center gap-2.5 min-w-0 text-left cursor-pointer"
                    >
                      <FileTypeIcon type={doc.type} />
                      <div className="min-w-0">
                        <p className="truncate text-[13.5px] font-medium text-[var(--text-strong)]">
                          {doc.name}
                        </p>
                        <p className="text-[11px] text-[var(--text-muted)]">
                          {doc.project} · {doc.sizeLabel} · {doc.uploadedAt}
                        </p>
                      </div>
                    </button>
                    <div className="flex items-center gap-1 shrink-0">
                      <button
                        type="button"
                        onClick={() => void handleDownload(doc)}
                        aria-label={`Download ${doc.name}`}
                        className="rounded-lg p-1.5 text-[var(--text-body)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-strong)] cursor-pointer"
                      >
                        <Download className="h-4 w-4" />
                      </button>
                      <button
                        type="button"
                        aria-haspopup="menu"
                        aria-expanded={menuOpen}
                        onClick={(e) =>
                          handleToggleRowMenu(doc.id, e.currentTarget)
                        }
                        aria-label={`More actions for ${doc.name}`}
                        className="rounded-lg p-1.5 text-[var(--text-body)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-strong)] cursor-pointer"
                      >
                        <MoreHorizontal className="h-4 w-4" />
                      </button>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <TypeBadge label={doc.type} />
                      <button
                        type="button"
                        onClick={() => handleToggleDetails(doc)}
                        className="inline-flex items-center gap-1 cursor-pointer"
                      >
                        <DocumentStatusBadge
                          label={lifecycle.label}
                          tone={lifecycle.tone}
                          isActive={lifecycle.isActive}
                        />
                        <ChevronDown
                          className={`h-3.5 w-3.5 text-[var(--text-muted)] transition-transform ${
                            isExpanded ? "rotate-180" : ""
                          }`}
                        />
                      </button>
                    </div>
                    {(lifecycle.canRetryProcessing || lifecycle.canRetryEmbedding) && (
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={isRetrying}
                        onClick={() =>
                          void (lifecycle.canRetryProcessing
                            ? handleRetryProcessing(doc)
                            : handleRetryEmbedding(doc))
                        }
                      >
                        <RotateCw className={`h-3 w-3 ${isRetrying ? "animate-spin" : ""}`} />
                        <span>Retry</span>
                      </Button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>

          {/* Table Pagination Footer */}
          <div className="flex flex-col gap-3 border-t border-[var(--border-divider)] px-5 py-3.5 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-[12.5px] text-[var(--text-body)]">
              Showing {showingFrom} to {showingTo} of {filteredDocuments.length}{" "}
              documents
            </p>

            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={safePage <= 1}
                onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                aria-label="Previous page"
                className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] text-[var(--text-body)] transition-colors hover:border-[var(--border-hover)] hover:text-[var(--text-primary)] disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
              >
                <ChevronLeft className="h-4 w-4" />
              </button>

              {Array.from({ length: totalPages }, (_, idx) => idx + 1).map(
                (pageNum) => {
                  const active = pageNum === safePage;
                  return (
                    <button
                      key={pageNum}
                      type="button"
                      onClick={() => setCurrentPage(pageNum)}
                      className={`flex h-8 w-8 items-center justify-center rounded-lg text-xs font-semibold transition-colors cursor-pointer ${
                        active
                          ? "bg-[var(--btn-primary-bg)] text-[var(--btn-primary-text)]"
                          : "border border-[var(--border-default)] bg-[var(--bg-surface)] text-[var(--text-body)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      {pageNum}
                    </button>
                  );
                }
              )}

              <button
                type="button"
                disabled={safePage >= totalPages}
                onClick={() => setCurrentPage((p) => Math.min(totalPages, p + 1))}
                aria-label="Next page"
                className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] text-[var(--text-body)] transition-colors hover:border-[var(--border-hover)] hover:text-[var(--text-primary)] disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
              >
                <ChevronRight className="h-4 w-4" />
              </button>
            </div>
          </div>
        </Card>
      )}

      <p className="text-[11.5px] text-[var(--text-muted)]">
        Tip: Drag and drop any file anywhere on this page or click{" "}
        <button
          type="button"
          onClick={() => setUploadModalOpen(true)}
          className="text-[var(--text-secondary)] underline underline-offset-2 hover:text-[var(--text-strong)] cursor-pointer"
        >
          Upload Document
        </button>{" "}
        to upload directly to FastAPI &amp; PostgreSQL.
      </p>

      {openMenuId &&
        typeof document !== "undefined" &&
        (() => {
          const menuDoc = paginatedDocs.find((d) => d.id === openMenuId);
          if (!menuDoc) return null;
          const menuDetail = statusDetails[menuDoc.id] ?? null;
          const menuLifecycle =
            lifecycleByDocId.get(menuDoc.id) ??
            deriveDocumentLifecycleState({
              doc: menuDoc,
              statusDetail: menuDetail,
              embeddingEnabled,
            });
          const isMenuRetrying = Boolean(retryingIds[menuDoc.id]);

          return createPortal(
            <div
              ref={portalMenuRef}
              role="menu"
              aria-label={`Actions for ${menuDoc.name}`}
              data-placement={menuCoords?.placement ?? "bottom"}
              style={{
                position: "fixed",
                top: menuCoords?.top ?? -9999,
                left: menuCoords?.left ?? -9999,
                maxHeight: menuCoords?.maxHeight,
                visibility: menuCoords ? "visible" : "hidden",
              }}
              className="z-50 w-52 overflow-y-auto rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-card)]/95 p-1 text-left shadow-2xl backdrop-blur-xl"
            >
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpenMenuId(null);
                  setPreviewDoc(menuDoc);
                }}
                className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface)] cursor-pointer"
              >
                <Eye className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                <span>Preview & Details</span>
              </button>
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpenMenuId(null);
                  createConversation(buildDocumentAnalysisPrompt(menuDoc.name), {
                    documentId: menuDoc.id,
                    projectId: null,
                  });
                  router.push("/ai-chat");
                }}
                className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface)] cursor-pointer"
              >
                <MessageSquareText className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                <span>Ask RAIHA</span>
              </button>
              {menuLifecycle.canRetryProcessing && (
                <button
                  type="button"
                  role="menuitem"
                  disabled={isMenuRetrying}
                  onClick={() => {
                    setOpenMenuId(null);
                    void handleRetryProcessing(menuDoc);
                  }}
                  className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface)] disabled:opacity-50 cursor-pointer"
                >
                  <RotateCw className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                  <span>Retry Extraction</span>
                </button>
              )}
              {menuLifecycle.canRetryEmbedding && (
                <button
                  type="button"
                  role="menuitem"
                  disabled={isMenuRetrying}
                  onClick={() => {
                    setOpenMenuId(null);
                    void handleRetryEmbedding(menuDoc);
                  }}
                  className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface)] disabled:opacity-50 cursor-pointer"
                >
                  <RotateCw className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                  <span>Retry Embedding</span>
                </button>
              )}
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpenMenuId(null);
                  void handleDownload(menuDoc);
                }}
                className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs text-[var(--text-secondary)] hover:bg-[var(--bg-surface)] cursor-pointer"
              >
                <Download className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                <span>Download</span>
              </button>
              <div className="my-1 border-t border-[var(--border-divider)]" />
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpenMenuId(null);
                  setDeleteTarget(menuDoc);
                }}
                className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs text-[#EF4444] hover:bg-[#EF4444]/10 cursor-pointer"
              >
                <Trash2 className="h-3.5 w-3.5" />
                <span>Delete</span>
              </button>
            </div>,
            document.body
          );
        })()}

      <UploadModal
        open={uploadModalOpen}
        onClose={() => setUploadModalOpen(false)}
        defaultProjectId={
          projectFilter !== "ALL" && projectFilter !== "UNASSIGNED"
            ? projectFilter
            : null
        }
      />

      <DocumentPreviewModal
        document={previewDoc}
        onClose={() => setPreviewDoc(null)}
        onDownload={(doc) => void handleDownload(doc)}
        onRequestDelete={(doc) => setDeleteTarget(doc)}
      />

      <DeleteConfirmModal
        document={deleteTarget}
        onClose={() => setDeleteTarget(null)}
        onConfirm={handleDeleteConfirm}
      />
    </div>
  );
}
