"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import {
  AlertCircle,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Download,
  Eye,
  FilePlus2,
  MessageSquareText,
  MoreHorizontal,
  RotateCw,
  Search,
  Trash2,
  UploadCloud,
} from "lucide-react";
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
  const [expandedDocId, setExpandedDocId] = useState<string | null>(null);
  const [statusDetails, setStatusDetails] = useState<
    Record<string, ApiDocumentProcessingStatus>
  >({});
  const [retryingIds, setRetryingIds] = useState<Record<string, boolean>>({});
  const [isPageDragOver, setIsPageDragOver] = useState(false);
  const menuContainerRef = useRef<HTMLDivElement>(null);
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

  useEffect(() => {
    function handleOutside(e: MouseEvent) {
      if (
        menuContainerRef.current &&
        !menuContainerRef.current.contains(e.target as Node)
      ) {
        setOpenMenuId(null);
      }
    }
    document.addEventListener("mousedown", handleOutside);
    return () => document.removeEventListener("mousedown", handleOutside);
  }, []);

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

  const showingFrom = filteredDocuments.length === 0 ? 0 : startIdx + 1;
  const showingTo = Math.min(
    startIdx + paginatedDocs.length,
    filteredDocuments.length
  );

  return (
    <div
      className="relative space-y-5"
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
          <div className="flex max-w-md flex-col items-center rounded-2xl border-2 border-dashed border-[#FFFFFF] bg-[#101316] px-10 py-12 text-center shadow-2xl">
            <UploadCloud className="mb-3 h-10 w-10 text-[#FFFFFF]" />
            <p className="text-base font-semibold text-[#F5F5F5]">
              Drop documents to upload
            </p>
            <p className="mt-1 text-xs text-[#858D96]">
              Files will be validated and saved to PostgreSQL storage.
            </p>
          </div>
        </div>
      )}

      {/* Page Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-[24px] sm:text-[26px] font-semibold tracking-tight text-[#F5F5F5]">
            Documents
          </h1>
          <p className="mt-0.5 text-[13.5px] text-[#858D96]">
            Upload, manage and interact with your enterprise knowledge.
          </p>
        </div>

        <Button
          variant="primary"
          onClick={() => setUploadModalOpen(true)}
          className="w-fit"
        >
          <FilePlus2 className="h-4 w-4" />
          <span>Upload Document</span>
        </Button>
      </div>

      {/* Search & Filters Toolbar */}
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[#858D96]" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search documents..."
            className="h-10 w-full rounded-[10px] border border-[#252A30] bg-[#101316] pl-10 pr-4 text-[13px] text-[#F5F5F5] placeholder-[#858D96] transition-colors focus:border-[#D8DDE2] focus:outline-none"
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
        <Card ref={menuContainerRef} className="overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[760px] border-collapse text-left">
              <thead>
                <tr className="border-b border-[#1D2227] text-[12px] font-medium text-[#858D96]">
                  <th className="py-3.5 pl-5 pr-4">Name</th>
                  <th className="py-3.5 px-4">Type</th>
                  <th className="py-3.5 px-4">Project</th>
                  <th className="py-3.5 px-4">Size</th>
                  <th className="py-3.5 px-4">Status</th>
                  <th className="py-3.5 px-4">Uploaded</th>
                  <th className="py-3.5 pl-4 pr-5 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1D2227]/80">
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
                      <tr className="group transition-colors hover:bg-[#15191D]/60">
                        <td className="py-3.5 pl-5 pr-4">
                          <button
                            type="button"
                            onClick={() => setPreviewDoc(doc)}
                            className="flex items-center gap-3 text-left focus:outline-none cursor-pointer"
                          >
                            <FileTypeIcon type={doc.type} />
                            <span className="text-[13.5px] font-medium text-[#F5F5F5] group-hover:underline">
                              {doc.name}
                            </span>
                          </button>
                        </td>

                        <td className="py-3.5 px-4">
                          <TypeBadge label={doc.type} />
                        </td>

                        <td className="py-3.5 px-4 text-[13px] text-[#D8DDE2]">
                          {doc.project}
                        </td>

                        <td className="py-3.5 px-4 text-[13px] tabular-nums text-[#D8DDE2]">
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
                              className={`h-3.5 w-3.5 text-[#858D96] transition-transform ${
                                isExpanded ? "rotate-180" : ""
                              }`}
                            />
                          </button>
                        </td>

                        <td className="py-3.5 px-4 text-[13px] text-[#B7BDC4]">
                          {doc.uploadedAt}
                        </td>

                        <td className="relative py-3.5 pl-4 pr-5 text-right">
                          <div className="inline-flex items-center justify-end gap-2">
                            <button
                              type="button"
                              onClick={() => void handleDownload(doc)}
                              aria-label={`Download ${doc.name}`}
                              title="Download"
                              className="rounded-lg p-1.5 text-[#B7BDC4] transition-colors hover:bg-[#1D2227] hover:text-[#FFFFFF] cursor-pointer"
                            >
                              <Download className="h-4 w-4" />
                            </button>

                            <button
                              type="button"
                              onClick={() =>
                                setOpenMenuId((prev) =>
                                  prev === doc.id ? null : doc.id
                                )
                              }
                              aria-label={`More actions for ${doc.name}`}
                              className="rounded-lg p-1.5 text-[#B7BDC4] transition-colors hover:bg-[#1D2227] hover:text-[#FFFFFF] cursor-pointer"
                            >
                              <MoreHorizontal className="h-4 w-4" />
                            </button>
                          </div>

                          {menuOpen && (
                            <div className="absolute right-5 top-12 z-30 w-52 rounded-xl border border-[#252A30] bg-[#101316] p-1 text-left shadow-2xl">
                              <button
                                type="button"
                                onClick={() => {
                                  setOpenMenuId(null);
                                  setPreviewDoc(doc);
                                }}
                                className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs text-[#D8DDE2] hover:bg-[#15191D] cursor-pointer"
                              >
                                <Eye className="h-3.5 w-3.5 text-[#858D96]" />
                                <span>Preview & Details</span>
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  setOpenMenuId(null);
                                  createConversation(
                                    `Analyze ${doc.name} and summarize its architecture and requirements.`,
                                    { documentId: doc.id, projectId: doc.projectId }
                                  );
                                  router.push("/ai-chat");
                                }}
                                className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs text-[#D8DDE2] hover:bg-[#15191D] cursor-pointer"
                              >
                                <MessageSquareText className="h-3.5 w-3.5 text-[#858D96]" />
                                <span>Ask RAIHA</span>
                              </button>
                              {lifecycle.canRetryProcessing && (
                                <button
                                  type="button"
                                  disabled={isRetrying}
                                  onClick={() => {
                                    setOpenMenuId(null);
                                    void handleRetryProcessing(doc);
                                  }}
                                  className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs text-[#D8DDE2] hover:bg-[#15191D] disabled:opacity-50 cursor-pointer"
                                >
                                  <RotateCw className="h-3.5 w-3.5 text-[#858D96]" />
                                  <span>Retry Extraction</span>
                                </button>
                              )}
                              {lifecycle.canRetryEmbedding && (
                                <button
                                  type="button"
                                  disabled={isRetrying}
                                  onClick={() => {
                                    setOpenMenuId(null);
                                    void handleRetryEmbedding(doc);
                                  }}
                                  className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs text-[#D8DDE2] hover:bg-[#15191D] disabled:opacity-50 cursor-pointer"
                                >
                                  <RotateCw className="h-3.5 w-3.5 text-[#858D96]" />
                                  <span>Retry Embedding</span>
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={() => {
                                  setOpenMenuId(null);
                                  void handleDownload(doc);
                                }}
                                className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs text-[#D8DDE2] hover:bg-[#15191D] cursor-pointer"
                              >
                                <Download className="h-3.5 w-3.5 text-[#858D96]" />
                                <span>Download</span>
                              </button>
                              <div className="my-1 border-t border-[#1D2227]" />
                              <button
                                type="button"
                                onClick={() => {
                                  setOpenMenuId(null);
                                  setDeleteTarget(doc);
                                }}
                                className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-xs text-[#EF4444] hover:bg-[#EF4444]/10 cursor-pointer"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                                <span>Delete</span>
                              </button>
                            </div>
                          )}
                        </td>
                      </tr>

                      {isExpanded && (
                        <tr className="bg-[#0B0D10]">
                          <td colSpan={7} className="px-5 py-3.5">
                            <div className="flex flex-col gap-3 rounded-xl border border-[#1D2227] bg-[#101316] p-3.5 sm:flex-row sm:items-center sm:justify-between">
                              <div className="grid flex-1 grid-cols-2 gap-3 text-xs sm:grid-cols-5">
                                <div>
                                  <p className="text-[10.5px] text-[#858D96]">
                                    Extraction Status
                                  </p>
                                  <p className="mt-0.5 font-medium text-[#F5F5F5]">
                                    {lifecycle.extractionLabel}
                                  </p>
                                </div>
                                <div>
                                  <p className="text-[10.5px] text-[#858D96]">
                                    Chunk Count
                                  </p>
                                  <p className="mt-0.5 font-medium tabular-nums text-[#F5F5F5]">
                                    {chunksText}
                                  </p>
                                </div>
                                <div>
                                  <p className="text-[10.5px] text-[#858D96]">
                                    Embedding Status
                                  </p>
                                  <p className="mt-0.5 font-medium text-[#F5F5F5]">
                                    {lifecycle.embeddingLabel}
                                  </p>
                                </div>
                                <div>
                                  <p className="text-[10.5px] text-[#858D96]">
                                    Embedding Model
                                  </p>
                                  <p className="mt-0.5 truncate font-mono text-[11px] text-[#D8DDE2]">
                                    {activeModel}
                                  </p>
                                </div>
                                <div>
                                  <p className="text-[10.5px] text-[#858D96]">
                                    Dimensions
                                  </p>
                                  <p className="mt-0.5 font-medium tabular-nums text-[#F5F5F5]">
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
                              <div className="mt-2 flex items-center gap-2 rounded-lg border border-[#F59E0B]/30 bg-[#15191D] px-3 py-2 text-[11.5px] text-[#D8DDE2]">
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

          {/* Table Pagination Footer */}
          <div className="flex flex-col gap-3 border-t border-[#1D2227] px-5 py-3.5 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-[12.5px] text-[#B7BDC4]">
              Showing {showingFrom} to {showingTo} of {filteredDocuments.length}{" "}
              documents
            </p>

            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={safePage <= 1}
                onClick={() => setCurrentPage((p) => Math.max(1, p - 1))}
                aria-label="Previous page"
                className="flex h-8 w-8 items-center justify-center rounded-lg border border-[#252A30] bg-[#15191D] text-[#B7BDC4] transition-colors hover:border-[#363D45] hover:text-[#F5F5F5] disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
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
                          ? "bg-[#FFFFFF] text-[#080A0C]"
                          : "border border-[#252A30] bg-[#15191D] text-[#B7BDC4] hover:text-[#F5F5F5]"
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
                className="flex h-8 w-8 items-center justify-center rounded-lg border border-[#252A30] bg-[#15191D] text-[#B7BDC4] transition-colors hover:border-[#363D45] hover:text-[#F5F5F5] disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
              >
                <ChevronRight className="h-4 w-4" />
              </button>
            </div>
          </div>
        </Card>
      )}

      <p className="text-[11.5px] text-[#858D96]">
        Tip: Drag and drop any file anywhere on this page or click{" "}
        <button
          type="button"
          onClick={() => setUploadModalOpen(true)}
          className="text-[#D8DDE2] underline underline-offset-2 hover:text-[#FFFFFF] cursor-pointer"
        >
          Upload Document
        </button>{" "}
        to upload directly to FastAPI &amp; PostgreSQL.
      </p>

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
