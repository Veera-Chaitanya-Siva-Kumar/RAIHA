"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  BookOpen,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock,
  Cpu,
  Database,
  FileSearch,
  History,
  Layers,
  Loader2,
  RefreshCw,
  RotateCw,
  Search,
  Sparkles,
} from "lucide-react";
import { CosmicBackdrop } from "@/components/brand/CosmicBackdrop";
import { CosmicPageHero } from "@/components/brand/CosmicPageHero";
import { DocumentStatusBadge } from "@/components/documents/DocumentStatusBadge";
import { KnowledgeBaseDocumentModal } from "@/components/knowledge-base/KnowledgeBaseDocumentModal";
import { StatusPill, TypeBadge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { CosmicTabs } from "@/components/ui/CosmicTabs";
import { Dropdown, type DropdownOption } from "@/components/ui/Dropdown";
import { EmptyState } from "@/components/ui/EmptyState";
import { FileTypeIcon } from "@/components/ui/FileTypeIcon";
import { Skeleton } from "@/components/ui/Skeleton";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
import { ApiError } from "@/lib/api/client";
import {
  fetchDocuments,
  retryDocumentEmbeddingApi,
  retryDocumentProcessingApi,
} from "@/lib/api/documents";
import {
  fetchKnowledgeBaseJobs,
  fetchKnowledgeBaseOverview,
  semanticSearchKnowledgeBase,
} from "@/lib/api/knowledgeBase";
import type {
  ApiDocument,
  ApiKnowledgeBaseJobItem,
  ApiKnowledgeBaseOverview,
  ApiSemanticSearchHit,
  ApiSemanticSearchResponse,
} from "@/lib/api/types";
import {
  deriveDocumentLifecycleState,
  isExtractableType,
  sanitizeProcessingError,
} from "@/lib/documents/processingStatus";
import type { DocumentFileType, DocumentItem } from "@/types";
import { formatFileSize, formatRelativeTime } from "@/utils/format";

type KnowledgeBaseTab = "records" | "search" | "history" | "health";

const RECORDS_PAGE_SIZE = 10;
const JOBS_PAGE_SIZE = 10;

const FILE_TYPE_OPTIONS: DropdownOption[] = [
  { label: "All Formats", value: "" },
  { label: "PDF", value: "PDF" },
  { label: "DOCX", value: "DOCX" },
  { label: "TXT", value: "TXT" },
];

const JOB_STATUS_OPTIONS: DropdownOption[] = [
  { label: "All Statuses", value: "" },
  { label: "Queued", value: "queued" },
  { label: "Processing", value: "processing" },
  { label: "Completed", value: "completed" },
  { label: "Failed", value: "failed" },
];

const JOB_TYPE_OPTIONS: DropdownOption[] = [
  { label: "All Job Types", value: "" },
  { label: "Extraction", value: "extraction" },
  { label: "Embedding", value: "embedding" },
];

const SEARCH_LIMIT_OPTIONS: DropdownOption[] = [
  { label: "Top 5", value: "5" },
  { label: "Top 10", value: "10" },
  { label: "Top 20", value: "20" },
];

function mapApiDocToItem(doc: ApiDocument): DocumentItem {
  const rawUpper = doc.file_type?.toUpperCase() || "TXT";
  const normalizedType = (
    ["PDF", "DOCX", "CSV", "FIGMA", "TXT", "CODE"].includes(rawUpper)
      ? rawUpper
      : "CODE"
  ) as DocumentFileType;
  return {
    id: doc.id,
    name: doc.original_filename,
    serverFilename: doc.filename,
    type: normalizedType,
    mimeType: doc.mime_type,
    project: "Workspace",
    projectId: doc.project_id,
    sizeBytes: doc.file_size,
    sizeLabel: formatFileSize(doc.file_size),
    uploadedAt: formatRelativeTime(doc.created_at),
    uploadedTimestamp: new Date(doc.created_at).getTime(),
    processingStatus: doc.processing_status,
    embeddingStatus: doc.embedding_status ?? "pending",
    embeddedModel: doc.embedded_model ?? null,
    embeddedDimensions: doc.embedded_dimensions ?? null,
    embeddedAt: doc.embedded_at ?? null,
    embeddingErrorCode: doc.embedding_error_code ?? null,
  };
}

function getJobStatusClasses(status: string): string {
  switch (status.toLowerCase()) {
    case "completed":
      return "border-[#10B981]/35 bg-[#10B981]/10 text-[#10B981]";
    case "processing":
    case "queued":
      return "border-[#3B82F6]/35 bg-[#3B82F6]/10 text-[var(--status-info-text)]";
    case "failed":
      return "border-[#EF4444]/35 bg-[#EF4444]/10 text-[#EF4444]";
    default:
      return "border-[var(--border-default)] bg-[var(--bg-surface)] text-[var(--text-body)]";
  }
}

export function KnowledgeBaseView() {
  const { isAuthenticated, isInitializing } = useAuth();
  const { documents, addToast, refreshDocuments } = useApp();

  const [activeTab, setActiveTab] = useState<KnowledgeBaseTab>("records");
  const [refreshNonce, setRefreshNonce] = useState<number>(0);

  // Overview state
  const [overview, setOverview] = useState<ApiKnowledgeBaseOverview | null>(null);
  const [overviewLoading, setOverviewLoading] = useState<boolean>(true);
  const [overviewError, setOverviewError] = useState<string | null>(null);

  // Knowledge Records state
  const [records, setRecords] = useState<ApiDocument[]>([]);
  const [recordsTotal, setRecordsTotal] = useState<number>(0);
  const [recordsLoading, setRecordsLoading] = useState<boolean>(true);
  const [recordsError, setRecordsError] = useState<string | null>(null);
  const [recordsSearchInput, setRecordsSearchInput] = useState<string>("");
  const [recordsSearch, setRecordsSearch] = useState<string>("");
  const [recordsTypeFilter, setRecordsTypeFilter] = useState<string>("");
  const [recordsOffset, setRecordsOffset] = useState<number>(0);

  // Semantic Search state
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [searchLimit, setSearchLimit] = useState<string>("5");
  const [searchDocId, setSearchDocId] = useState<string>("");
  const [searchLoading, setSearchLoading] = useState<boolean>(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [searchResponse, setSearchResponse] =
    useState<ApiSemanticSearchResponse | null>(null);

  // Ingestion History state
  const [jobs, setJobs] = useState<ApiKnowledgeBaseJobItem[]>([]);
  const [jobsTotal, setJobsTotal] = useState<number>(0);
  const [jobsLoading, setJobsLoading] = useState<boolean>(true);
  const [jobsError, setJobsError] = useState<string | null>(null);
  const [jobStatusFilter, setJobStatusFilter] = useState<string>("");
  const [jobTypeFilter, setJobTypeFilter] = useState<string>("");
  const [jobSearchInput, setJobSearchInput] = useState<string>("");
  const [jobSearch, setJobSearch] = useState<string>("");
  const [jobsOffset, setJobsOffset] = useState<number>(0);

  // Document Inspector & action states
  const [inspectorState, setInspectorState] = useState<{
    documentId: string;
    initialTab: "extracted" | "chunks";
    highlightChunkId: string | null;
  } | null>(null);
  const [retryingIds, setRetryingIds] = useState<Set<string>>(() => new Set());

  const searchAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    const t = setTimeout(() => {
      setRecordsSearch(recordsSearchInput.trim());
      setRecordsOffset(0);
    }, 250);
    return () => clearTimeout(t);
  }, [recordsSearchInput]);

  useEffect(() => {
    const t = setTimeout(() => {
      setJobSearch(jobSearchInput.trim());
      setJobsOffset(0);
    }, 250);
    return () => clearTimeout(t);
  }, [jobSearchInput]);

  // Load Overview
  useEffect(() => {
    if (isInitializing || !isAuthenticated) return;
    const controller = new AbortController();

    async function loadOverview() {
      setOverviewLoading(true);
      setOverviewError(null);
      try {
        const res = await fetchKnowledgeBaseOverview({ signal: controller.signal });
        if (!controller.signal.aborted) {
          setOverview(res);
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        setOverviewError(
          err instanceof ApiError
            ? err.message
            : "Unable to load Knowledge Base overview."
        );
      } finally {
        if (!controller.signal.aborted) {
          setOverviewLoading(false);
        }
      }
    }

    void loadOverview();
    return () => controller.abort();
  }, [isInitializing, isAuthenticated, refreshNonce]);

  // Load Knowledge Records
  useEffect(() => {
    if (isInitializing || !isAuthenticated) return;
    let cancelled = false;

    async function loadRecords() {
      setRecordsLoading(true);
      setRecordsError(null);
      try {
        const res = await fetchDocuments({
          search: recordsSearch || undefined,
          file_type: recordsTypeFilter || undefined,
          limit: RECORDS_PAGE_SIZE,
          offset: recordsOffset,
        });
        if (!cancelled) {
          setRecords(res.items);
          setRecordsTotal(res.total);
        }
      } catch (err) {
        if (cancelled) return;
        setRecordsError(
          err instanceof ApiError ? err.message : "Unable to load knowledge records."
        );
      } finally {
        if (!cancelled) {
          setRecordsLoading(false);
        }
      }
    }

    void loadRecords();
    return () => {
      cancelled = true;
    };
  }, [
    isInitializing,
    isAuthenticated,
    recordsSearch,
    recordsTypeFilter,
    recordsOffset,
    refreshNonce,
  ]);

  // Load Ingestion History Jobs
  useEffect(() => {
    if (isInitializing || !isAuthenticated) return;
    const controller = new AbortController();

    async function loadJobs() {
      setJobsLoading(true);
      setJobsError(null);
      try {
        const res = await fetchKnowledgeBaseJobs(
          {
            status: jobStatusFilter || undefined,
            job_type: jobTypeFilter || undefined,
            search: jobSearch || undefined,
            limit: JOBS_PAGE_SIZE,
            offset: jobsOffset,
          },
          { signal: controller.signal }
        );
        if (!controller.signal.aborted) {
          setJobs(res.items);
          setJobsTotal(res.total);
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        setJobsError(
          err instanceof ApiError ? err.message : "Unable to load ingestion history."
        );
      } finally {
        if (!controller.signal.aborted) {
          setJobsLoading(false);
        }
      }
    }

    void loadJobs();
    return () => controller.abort();
  }, [
    isInitializing,
    isAuthenticated,
    jobStatusFilter,
    jobTypeFilter,
    jobSearch,
    jobsOffset,
    refreshNonce,
  ]);

  // Poll automatically while processing documents or active jobs exist
  const hasActivePipelineWork = Boolean(
    overview &&
      (overview.processing_documents > 0 ||
        overview.queued_jobs > 0 ||
        overview.processing_jobs > 0)
  );

  useEffect(() => {
    if (!isAuthenticated || !hasActivePipelineWork) return;
    const timer = setInterval(() => {
      setRefreshNonce((n) => n + 1);
    }, 3500);
    return () => clearInterval(timer);
  }, [isAuthenticated, hasActivePipelineWork]);

  const handleTriggerRefresh = useCallback(() => {
    setRefreshNonce((n) => n + 1);
    void refreshDocuments();
  }, [refreshDocuments]);

  const handleRetryAction = useCallback(
    async (
      key: string,
      documentId: string,
      documentName: string,
      kind: "processing" | "embedding"
    ) => {
      if (retryingIds.has(key)) return;
      setRetryingIds((prev) => {
        const next = new Set(prev);
        next.add(key);
        return next;
      });
      try {
        if (kind === "processing") {
          await retryDocumentProcessingApi(documentId);
          addToast({
            title: "Extraction Re-queued",
            description: `Queued text extraction and chunking for ${documentName}.`,
            variant: "success",
          });
        } else {
          await retryDocumentEmbeddingApi(documentId);
          addToast({
            title: "Re-indexing Queued",
            description: `Queued vector embedding for ${documentName}.`,
            variant: "success",
          });
        }
        handleTriggerRefresh();
      } catch (err) {
        addToast({
          title: kind === "processing" ? "Retry Failed" : "Re-index Failed",
          description:
            err instanceof ApiError
              ? err.message
              : "Unable to queue processing request.",
          variant: "error",
        });
      } finally {
        setRetryingIds((prev) => {
          const next = new Set(prev);
          next.delete(key);
          return next;
        });
      }
    },
    [retryingIds, addToast, handleTriggerRefresh]
  );

  const handleExecuteSemanticSearch = useCallback(
    async (e: React.FormEvent) => {
      e.preventDefault();
      const trimmed = searchQuery.trim();
      if (!trimmed || searchLoading) return;

      searchAbortRef.current?.abort();
      const controller = new AbortController();
      searchAbortRef.current = controller;

      setSearchLoading(true);
      setSearchError(null);
      try {
        const res = await semanticSearchKnowledgeBase(
          {
            query: trimmed,
            limit: Number(searchLimit) || 5,
            document_id: searchDocId || null,
          },
          { signal: controller.signal }
        );
        if (!controller.signal.aborted) {
          setSearchResponse(res);
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        setSearchResponse(null);
        setSearchError(
          err instanceof ApiError
            ? err.message
            : "Semantic search failed due to an unexpected error."
        );
      } finally {
        if (!controller.signal.aborted) {
          setSearchLoading(false);
        }
      }
    },
    [searchQuery, searchLimit, searchDocId, searchLoading]
  );

  const searchDocumentOptions: DropdownOption[] = useMemo(() => {
    const opts: DropdownOption[] = [{ label: "All Owned Documents", value: "" }];
    for (const doc of records) {
      opts.push({ label: doc.original_filename, value: doc.id });
    }
    return opts;
  }, [records]);

  const recordsTotalPages = Math.max(1, Math.ceil(recordsTotal / RECORDS_PAGE_SIZE));
  const recordsCurrentPage = Math.floor(recordsOffset / RECORDS_PAGE_SIZE) + 1;
  const jobsTotalPages = Math.max(1, Math.ceil(jobsTotal / JOBS_PAGE_SIZE));
  const jobsCurrentPage = Math.floor(jobsOffset / JOBS_PAGE_SIZE) + 1;

  const qdrantHealthy = overview?.qdrant_status === "healthy";
  const embeddingActive = Boolean(overview?.embedding_enabled);

  const formatDistribution = useMemo(() => {
    const counts = { PDF: 0, DOCX: 0, TXT: 0, Code: 0, Other: 0 };
    for (const d of documents) {
      if (d.type === "PDF") counts.PDF += 1;
      else if (d.type === "DOCX") counts.DOCX += 1;
      else if (d.type === "TXT") counts.TXT += 1;
      else if (d.type === "CODE") counts.Code += 1;
      else counts.Other += 1;
    }
    return [
      { label: "PDF", count: counts.PDF, dot: "bg-[var(--text-strong)]" },
      { label: "DOCX", count: counts.DOCX, dot: "bg-[#A1A1AA]" },
      { label: "TXT", count: counts.TXT, dot: "bg-[#71717A]" },
      { label: "Code", count: counts.Code, dot: "bg-[#52525B]" },
      { label: "Other", count: counts.Other, dot: "bg-[#3F3F46]" },
    ];
  }, [documents]);

  return (
    <div className="space-y-6 pb-4">
      {/* Planetary Cosmic Hero Header */}
      <CosmicPageHero
        title="Knowledge Base"
        description="Your organization's intelligent knowledge layer — inspect indexed documents, extracted chunks, semantic retrieval, and Qdrant vector health."
        artwork="planetary-horizon"
        eyebrow={
          <>
            <span>Vector Layer</span>
            <span>•</span>
            <span>PostgreSQL + Qdrant</span>
          </>
        }
        actions={
          <>
            <Button
              variant="secondary"
              size="sm"
              onClick={handleTriggerRefresh}
              disabled={overviewLoading}
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${overviewLoading ? "animate-spin" : ""}`}
              />
              Sync
            </Button>
            <Link href="/documents">
              <Button variant="primary" size="sm">
                Manage Documents
              </Button>
            </Link>
          </>
        }
      />

      {/* Overview KPI Dashboard */}
      {overviewLoading && !overview ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3.5">
          {Array.from({ length: 5 }).map((_, i) => (
            <Skeleton key={i} className="h-28 rounded-xl" />
          ))}
        </div>
      ) : overviewError ? (
        <Card className="p-4 border-[#EF4444]/35 bg-[#EF4444]/10 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-[13px] text-[var(--text-body)]">
            <AlertCircle className="h-4 w-4 text-[#EF4444] shrink-0" />
            <span>{overviewError}</span>
          </div>
          <Button variant="secondary" size="sm" onClick={handleTriggerRefresh}>
            Retry
          </Button>
        </Card>
      ) : overview ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3.5">
          <Card variant="interactive" className="p-4 flex flex-col justify-between">
            <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
              <span>Indexed Documents</span>
              <BookOpen className="h-3.5 w-3.5" />
            </div>
            <div className="mt-2.5 text-[24px] font-semibold tabular-nums text-[var(--text-strong)]">
              {overview.indexed_documents}
            </div>
            <div className="mt-1 text-[11.5px] text-[var(--text-muted)]">
              {overview.extracted_documents} extracted · {overview.total_documents} total
            </div>
          </Card>

          <Card variant="interactive" className="p-4 flex flex-col justify-between">
            <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
              <span>Knowledge Chunks</span>
              <Layers className="h-3.5 w-3.5" />
            </div>
            <div className="mt-2.5 text-[24px] font-semibold tabular-nums text-[var(--text-strong)]">
              {overview.total_chunks.toLocaleString()}
            </div>
            <div className="mt-1 text-[11.5px] text-[var(--text-muted)]">
              {overview.embedded_chunks.toLocaleString()} embedded in index
            </div>
          </Card>

          <Card variant="interactive" className="p-4 flex flex-col justify-between">
            <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
              <span>Processing</span>
              <Clock className="h-3.5 w-3.5" />
            </div>
            <div className="mt-2.5 flex items-center gap-2 text-[24px] font-semibold tabular-nums text-[var(--text-strong)]">
              <span>{overview.processing_documents}</span>
              {overview.processing_documents > 0 && (
                <Loader2 className="h-4 w-4 animate-spin text-[var(--status-info-text)]" />
              )}
            </div>
            <div className="mt-1 text-[11.5px] text-[var(--text-muted)]">
              {overview.queued_jobs} queued · {overview.processing_jobs} active
            </div>
          </Card>

          <Card variant="interactive" className="p-4 flex flex-col justify-between">
            <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
              <span>Failed Jobs</span>
              <AlertCircle
                className={`h-3.5 w-3.5 ${
                  overview.failed_jobs > 0 ? "text-[#EF4444]" : ""
                }`}
              />
            </div>
            <div
              className={`mt-2.5 text-[24px] font-semibold tabular-nums ${
                overview.failed_jobs > 0 ? "text-[#EF4444]" : "text-[var(--text-strong)]"
              }`}
            >
              {overview.failed_jobs}
            </div>
            <div className="mt-1 text-[11.5px] text-[var(--text-muted)]">
              {overview.failed_documents} failed doc{overview.failed_documents === 1 ? "" : "s"}
            </div>
          </Card>

          <Card variant="interactive" className="p-4 flex flex-col justify-between">
            <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
              <span>Qdrant Vector Store</span>
              <Database className="h-3.5 w-3.5" />
            </div>
            <div className="mt-2 flex items-center gap-2 flex-wrap">
              <StatusPill
                dot
                tone={qdrantHealthy ? "success" : "danger"}
                label={qdrantHealthy ? "Healthy" : "Unavailable"}
              />
              <span className="text-[11px] font-mono text-[var(--text-primary)]">
                {overview.embedding_dimensions}d
              </span>
            </div>
            <div className="mt-1.5 text-[11.5px] text-[var(--text-muted)] truncate">
              {overview.embedding_model}
            </div>
          </Card>
        </div>
      ) : null}

      {/* Cosmic Workspace Navigation Bar */}
      <CosmicTabs
        ariaLabel="Knowledge Base Sections"
        value={activeTab}
        onChange={setActiveTab}
        items={[
          {
            id: "records",
            label: "Knowledge Records",
            icon: <BookOpen className="h-3.5 w-3.5" />,
            badge: recordsTotal,
          },
          {
            id: "search",
            label: "Semantic Search",
            icon: <Sparkles className="h-3.5 w-3.5" />,
          },
          {
            id: "history",
            label: "Ingestion History",
            icon: <History className="h-3.5 w-3.5" />,
            badge: jobsTotal,
          },
          {
            id: "health",
            label: "Embedding Health",
            icon: <Cpu className="h-3.5 w-3.5" />,
          },
        ]}
        rightSlot={
          overview ? (
            <span className="hidden sm:inline-flex items-center rounded-md border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)] px-2 py-0.5 font-mono text-[11px] text-[var(--text-muted)]">
              {overview.collection_name}
            </span>
          ) : null
        }
      />

      {/* TAB 1: KNOWLEDGE RECORDS + COSMIC KNOWLEDGE OVERVIEW */}
      {activeTab === "records" && (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-12 items-start">
          <Card variant="glass" className="xl:col-span-8 p-0 overflow-hidden">
          <div className="px-4 py-3.5 border-b border-[var(--border-divider)] flex flex-col md:flex-row md:items-center md:justify-between gap-3">
            <div>
              <h2 className="text-[14px] font-medium text-[var(--text-strong)]">
                Knowledge Records
              </h2>
              <p className="mt-0.5 text-[12px] text-[var(--text-muted)]">
                Browse owned documents, inspect extracted text and chunk references, or re-index
                vectors.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-[200px] flex-1 sm:flex-initial">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-[var(--text-muted)]" />
                <input
                  type="text"
                  value={recordsSearchInput}
                  onChange={(e) => setRecordsSearchInput(e.target.value)}
                  placeholder="Search document names..."
                  className="h-8 w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-card)] pl-8 pr-3 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--border-active)] focus:outline-none"
                />
              </div>

              <Dropdown
                size="sm"
                options={FILE_TYPE_OPTIONS}
                value={recordsTypeFilter}
                onChange={(val) => {
                  setRecordsTypeFilter(val);
                  setRecordsOffset(0);
                }}
                className="w-36"
              />
            </div>
          </div>

          <div className="p-4">
            {recordsLoading ? (
              <div className="space-y-2.5">
                {Array.from({ length: 5 }).map((_, idx) => (
                  <Skeleton key={idx} className="h-14 rounded-xl" />
                ))}
              </div>
            ) : recordsError ? (
              <EmptyState
                icon={<AlertCircle className="h-5 w-5" />}
                title="Unable to Load Knowledge Records"
                description={recordsError}
                action={
                  <Button variant="secondary" size="sm" onClick={handleTriggerRefresh}>
                    Retry
                  </Button>
                }
              />
            ) : records.length === 0 ? (
              <EmptyState
                icon={<FileSearch className="h-5 w-5" />}
                title={
                  recordsSearch || recordsTypeFilter
                    ? "No Matching Knowledge Records"
                    : "No Documents in Knowledge Base"
                }
                description={
                  recordsSearch || recordsTypeFilter
                    ? "Try clearing your document search or format filter."
                    : "Upload PDF, DOCX, or TXT files in Documents to populate the Knowledge Base."
                }
                action={
                  recordsSearch || recordsTypeFilter ? (
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => {
                        setRecordsSearchInput("");
                        setRecordsSearch("");
                        setRecordsTypeFilter("");
                        setRecordsOffset(0);
                      }}
                    >
                      Reset Filters
                    </Button>
                  ) : (
                    <Link href="/documents">
                      <Button variant="primary" size="sm">
                        Go to Documents
                      </Button>
                    </Link>
                  )
                }
              />
            ) : (
              <div className="space-y-4">
                {/* Desktop Table */}
                <div className="hidden md:block rounded-xl border border-[var(--border-divider)] overflow-hidden">
                  <div className="overflow-x-auto">
                    <table className="w-full text-left border-collapse">
                      <thead>
                        <tr className="border-b border-[var(--border-divider)] bg-[var(--bg-recessed)] text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                          <th className="py-2.5 px-3.5">Document</th>
                          <th className="py-2.5 px-3">Format / Size</th>
                          <th className="py-2.5 px-3">Index Status</th>
                          <th className="py-2.5 px-3">Embedding</th>
                          <th className="py-2.5 px-3">Last Indexed</th>
                          <th className="py-2.5 px-3.5 text-right">Actions</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--border-divider)] text-[12.5px]">
                        {records.map((doc) => {
                          const docItem = mapApiDocToItem(doc);
                          const lifecycle = deriveDocumentLifecycleState({
                            doc: docItem,
                            statusDetail: null,
                            embeddingEnabled: embeddingActive,
                          });
                          const extractable = isExtractableType(doc.file_type);
                          const canReindex =
                            extractable &&
                            doc.processing_status === "completed" &&
                            embeddingActive &&
                            !lifecycle.isActive;
                          const canRetryProc =
                            extractable &&
                            (doc.processing_status === "failed" ||
                              doc.processing_status === "requires_ocr") &&
                            !lifecycle.isActive;
                          const rowBusy = retryingIds.has(`rec-${doc.id}`);

                          return (
                            <tr
                              key={doc.id}
                              className="hover:bg-[var(--bg-hover)] transition-colors"
                            >
                              <td className="py-2.5 px-3.5">
                                <div className="flex items-center gap-2.5 min-w-0">
                                  <FileTypeIcon type={docItem.type} />
                                  <div className="min-w-0">
                                    <button
                                      type="button"
                                      onClick={() =>
                                        setInspectorState({
                                          documentId: doc.id,
                                          initialTab: "extracted",
                                          highlightChunkId: null,
                                        })
                                      }
                                      className="font-medium text-[var(--text-strong)] hover:underline text-left truncate block max-w-xs cursor-pointer"
                                    >
                                      {doc.original_filename}
                                    </button>
                                    <div className="text-[11px] text-[var(--text-muted)]">
                                      Uploaded {formatRelativeTime(doc.created_at)}
                                    </div>
                                  </div>
                                </div>
                              </td>
                              <td className="py-2.5 px-3 whitespace-nowrap">
                                <div className="flex items-center gap-1.5">
                                  <TypeBadge label={doc.file_type} />
                                  <span className="text-[11.5px] text-[var(--text-muted)]">
                                    {formatFileSize(doc.file_size)}
                                  </span>
                                </div>
                              </td>
                              <td className="py-2.5 px-3 whitespace-nowrap">
                                <DocumentStatusBadge
                                  label={lifecycle.label}
                                  tone={lifecycle.tone}
                                  isActive={lifecycle.isActive}
                                />
                              </td>
                              <td className="py-2.5 px-3 text-[11.5px] text-[var(--text-body)] whitespace-nowrap">
                                {doc.embedded_model ? (
                                  <span className="font-mono">
                                    {doc.embedded_model} ({doc.embedded_dimensions ?? "—"}d)
                                  </span>
                                ) : (
                                  <span className="text-[var(--text-muted)]">
                                    {lifecycle.embeddingLabel}
                                  </span>
                                )}
                              </td>
                              <td className="py-2.5 px-3 text-[11.5px] text-[var(--text-muted)] whitespace-nowrap">
                                {doc.embedded_at
                                  ? formatRelativeTime(doc.embedded_at)
                                  : "Not indexed"}
                              </td>
                              <td className="py-2.5 px-3.5 text-right whitespace-nowrap">
                                <div className="inline-flex items-center gap-1.5">
                                  <Button
                                    variant="secondary"
                                    size="sm"
                                    onClick={() =>
                                      setInspectorState({
                                        documentId: doc.id,
                                        initialTab: "extracted",
                                        highlightChunkId: null,
                                      })
                                    }
                                  >
                                    Inspect
                                  </Button>
                                  {canRetryProc ? (
                                    <Button
                                      variant="ghost"
                                      size="sm"
                                      disabled={rowBusy}
                                      onClick={() =>
                                        void handleRetryAction(
                                          `rec-${doc.id}`,
                                          doc.id,
                                          doc.original_filename,
                                          "processing"
                                        )
                                      }
                                    >
                                      {rowBusy ? (
                                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                      ) : (
                                        <RotateCw className="h-3.5 w-3.5" />
                                      )}
                                      Retry
                                    </Button>
                                  ) : canReindex ? (
                                    <Button
                                      variant="ghost"
                                      size="sm"
                                      disabled={rowBusy}
                                      onClick={() =>
                                        void handleRetryAction(
                                          `rec-${doc.id}`,
                                          doc.id,
                                          doc.original_filename,
                                          "embedding"
                                        )
                                      }
                                      title="Queue embedding re-index for this document"
                                    >
                                      {rowBusy ? (
                                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                      ) : (
                                        <RotateCw className="h-3.5 w-3.5" />
                                      )}
                                      Re-index
                                    </Button>
                                  ) : null}
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* Mobile Cards */}
                <div className="md:hidden space-y-2.5">
                  {records.map((doc) => {
                    const docItem = mapApiDocToItem(doc);
                    const lifecycle = deriveDocumentLifecycleState({
                      doc: docItem,
                      statusDetail: null,
                      embeddingEnabled: embeddingActive,
                    });
                    return (
                      <div
                        key={doc.id}
                        className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3.5 space-y-2.5"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="flex items-center gap-2 min-w-0">
                            <FileTypeIcon type={docItem.type} />
                            <div className="min-w-0">
                              <div className="text-[13px] font-medium text-[var(--text-strong)] truncate">
                                {doc.original_filename}
                              </div>
                              <div className="text-[11px] text-[var(--text-muted)]">
                                {doc.file_type} · {formatFileSize(doc.file_size)}
                              </div>
                            </div>
                          </div>
                          <DocumentStatusBadge
                            label={lifecycle.label}
                            tone={lifecycle.tone}
                            isActive={lifecycle.isActive}
                          />
                        </div>
                        <div className="flex items-center justify-between gap-2 text-[11px] text-[var(--text-muted)]">
                          <span>
                            {doc.embedded_at
                              ? `Indexed ${formatRelativeTime(doc.embedded_at)}`
                              : lifecycle.embeddingLabel}
                          </span>
                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() =>
                              setInspectorState({
                                documentId: doc.id,
                                initialTab: "extracted",
                                highlightChunkId: null,
                              })
                            }
                          >
                            Inspect
                          </Button>
                        </div>
                      </div>
                    );
                  })}
                </div>

                {/* Pagination */}
                <div className="flex flex-wrap items-center justify-between gap-3 pt-1 text-[12px] text-[var(--text-muted)]">
                  <div>
                    Showing <span className="text-[var(--text-primary)]">{recordsOffset + 1}</span>
                    –
                    <span className="text-[var(--text-primary)]">
                      {Math.min(recordsOffset + records.length, recordsTotal)}
                    </span>{" "}
                    of <span className="text-[var(--text-primary)]">{recordsTotal}</span> documents
                  </div>
                  <div className="flex items-center gap-2">
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() =>
                        setRecordsOffset((p) => Math.max(0, p - RECORDS_PAGE_SIZE))
                      }
                      disabled={recordsOffset === 0}
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                      Previous
                    </Button>
                    <span className="font-mono text-[11px] text-[var(--text-body)]">
                      Page {recordsCurrentPage} / {recordsTotalPages}
                    </span>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => setRecordsOffset((p) => p + RECORDS_PAGE_SIZE)}
                      disabled={recordsOffset + records.length >= recordsTotal}
                    >
                      Next
                      <ChevronRight className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
              </div>
            )}
          </div>
        </Card>

          {/* Cosmic Knowledge Overview Card */}
          <Card variant="glass" className="xl:col-span-4 relative overflow-hidden p-5 space-y-5">
            <CosmicBackdrop variant="planetary-horizon" placement="corner" withFlares={false} />

            <div className="relative z-10 flex items-center justify-between gap-2">
              <div>
                <h2 className="text-[15px] font-semibold text-[var(--text-strong)]">
                  Knowledge Overview
                </h2>
                <p className="text-[11px] text-[var(--text-muted)]">
                  Format breakdown &amp; vector readiness
                </p>
              </div>
              {overview && (
                <StatusPill
                  dot
                  tone={qdrantHealthy ? "success" : "danger"}
                  label={qdrantHealthy ? "Synced" : "Check Index"}
                />
              )}
            </div>

            <div className="relative z-10 flex items-center gap-5">
              {/* Monochrome cosmic orb centerpiece */}
              <div className="relative flex h-28 w-28 shrink-0 items-center justify-center rounded-full border border-[var(--cosmic-rim-hover)] bg-[radial-gradient(circle_at_35%_30%,var(--orb-stop-1),var(--orb-stop-2)_45%,var(--orb-stop-3)_82%,var(--orb-stop-4))] shadow-[var(--cosmic-glow-soft)]">
                <div className="flex h-20 w-20 flex-col items-center justify-center rounded-full border border-[var(--cosmic-rim-border)] bg-[var(--bg-card)]/85 backdrop-blur-sm">
                  <span className="text-[22px] font-semibold leading-none tabular-nums text-[var(--text-strong)]">
                    {overview ? overview.total_documents : recordsTotal}
                  </span>
                  <span className="mt-1 text-[10px] font-medium text-[var(--text-muted)]">
                    Documents
                  </span>
                </div>
              </div>

              <div className="flex-1 space-y-2">
                {formatDistribution.map((item) => (
                  <div
                    key={item.label}
                    className="flex items-center justify-between text-xs"
                  >
                    <span className="flex items-center gap-2 text-[var(--text-secondary)]">
                      <span
                        className={`h-2 w-2 rounded-full border border-[var(--cosmic-rim-border)] ${item.dot}`}
                      />
                      <span>{item.label}</span>
                    </span>
                    <span className="font-mono font-medium tabular-nums text-[var(--text-strong)]">
                      {item.count}
                    </span>
                  </div>
                ))}
              </div>
            </div>

            {overview && (
              <div className="relative z-10 space-y-2 border-t border-[var(--border-divider)] pt-3.5 text-[11.5px]">
                <div className="flex items-center justify-between">
                  <span className="text-[var(--text-muted)]">User Vectors</span>
                  <span className="font-mono text-[var(--text-strong)]">
                    {overview.user_vectors_count !== null
                      ? overview.user_vectors_count.toLocaleString()
                      : "Unavailable"}
                  </span>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-[var(--text-muted)]">Last Indexed</span>
                  <span className="text-[var(--text-secondary)]">
                    {overview.last_indexed_at
                      ? formatRelativeTime(overview.last_indexed_at)
                      : "Not indexed yet"}
                  </span>
                </div>
                <div className="pt-1">
                  <Button
                    variant="secondary"
                    size="sm"
                    className="w-full"
                    onClick={() => setActiveTab("search")}
                  >
                    <Sparkles className="h-3.5 w-3.5" />
                    Search Knowledge Vectors
                  </Button>
                </div>
              </div>
            )}
          </Card>
        </div>
      )}

      {/* TAB 2: SEMANTIC SEARCH */}
      {activeTab === "search" && (
        <Card variant="glass" className="p-0 overflow-hidden">
          <div className="px-4 py-3.5 border-b border-[var(--border-divider)]">
            <h2 className="text-[14px] font-medium text-[var(--text-strong)]">
              Semantic Knowledge Search
            </h2>
            <p className="mt-0.5 text-[12px] text-[var(--text-muted)]">
              Query indexed knowledge chunks using vector similarity backed by PostgreSQL hydration.
            </p>
          </div>

          <div className="p-4 sm:p-5 space-y-5">
            <form
              onSubmit={(e) => void handleExecuteSemanticSearch(e)}
              className="flex flex-col lg:flex-row lg:items-center gap-2.5"
            >
              <div className="relative flex-1">
                <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-[var(--text-muted)]" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Enter a natural-language query across your indexed documents..."
                  className="h-10 w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-card)] pl-9 pr-3 text-[13px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--border-active)] focus:outline-none"
                />
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <Dropdown
                  options={searchDocumentOptions}
                  value={searchDocId}
                  onChange={setSearchDocId}
                  className="w-full sm:w-52"
                />
                <Dropdown
                  options={SEARCH_LIMIT_OPTIONS}
                  value={searchLimit}
                  onChange={setSearchLimit}
                  className="w-28"
                />
                <Button
                  type="submit"
                  variant="primary"
                  size="md"
                  disabled={!searchQuery.trim() || searchLoading}
                >
                  {searchLoading ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : (
                    <Search className="h-4 w-4" />
                  )}
                  Search
                </Button>
              </div>
            </form>

            {searchLoading ? (
              <div className="space-y-3">
                {Array.from({ length: 3 }).map((_, idx) => (
                  <Skeleton key={idx} className="h-28 rounded-xl" />
                ))}
              </div>
            ) : searchError ? (
              <EmptyState
                icon={<AlertCircle className="h-5 w-5" />}
                title="Semantic Search Unavailable"
                description={searchError}
              />
            ) : !searchResponse ? (
              <EmptyState
                icon={<Sparkles className="h-5 w-5" />}
                title="Search Your Knowledge Base"
                description="Run a natural-language query to retrieve ranked vector chunks with page references and similarity scores."
              />
            ) : searchResponse.results.length === 0 ? (
              <EmptyState
                icon={<FileSearch className="h-5 w-5" />}
                title="No Matching Knowledge Chunks"
                description="No indexed chunks matched your query. Ensure documents have completed embedding indexing or try broader keywords."
              />
            ) : (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-[var(--text-muted)]">
                  <span>
                    Retrieved{" "}
                    <span className="font-medium text-[var(--text-primary)]">
                      {searchResponse.results.length}
                    </span>{" "}
                    relevant chunk{searchResponse.results.length === 1 ? "" : "s"}
                  </span>
                  <span className="font-mono text-[11px]">
                    {searchResponse.model} · {searchResponse.dimensions}d
                  </span>
                </div>

                {searchResponse.results.map((hit: ApiSemanticSearchHit) => (
                  <div
                    key={hit.chunk_id}
                    className="cosmic-card-interactive rounded-xl border p-4 space-y-2.5"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2 min-w-0">
                        <span className="font-medium text-[13px] text-[var(--text-strong)] truncate">
                          {hit.document_name}
                        </span>
                        <TypeBadge label={hit.file_type} />
                        <span className="inline-flex items-center rounded border border-[var(--border-divider)] bg-[var(--bg-card)] px-2 py-0.5 text-[11px] font-mono text-[var(--text-body)]">
                          Chunk #{hit.chunk_index + 1}
                        </span>
                        <span className="inline-flex items-center rounded border border-[var(--border-divider)] bg-[var(--bg-card)] px-2 py-0.5 text-[11px] text-[var(--text-muted)]">
                          {hit.page_numbers.length > 0
                            ? `Page${hit.page_numbers.length > 1 ? "s" : ""} ${hit.page_numbers.join(", ")}`
                            : "Full Document"}
                        </span>
                        <span className="inline-flex items-center rounded border border-[#10B981]/35 bg-[#10B981]/10 px-2 py-0.5 text-[11px] font-mono font-medium text-[#10B981]">
                          Score {hit.score.toFixed(3)}
                        </span>
                      </div>

                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() =>
                          setInspectorState({
                            documentId: hit.document_id,
                            initialTab: "chunks",
                            highlightChunkId: hit.chunk_id,
                          })
                        }
                      >
                        Open Document
                      </Button>
                    </div>

                    <p className="text-[12.5px] leading-relaxed text-[var(--text-body)] whitespace-pre-wrap break-words">
                      {hit.content}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </div>
        </Card>
      )}

      {/* TAB 3: INGESTION HISTORY */}
      {activeTab === "history" && (
        <Card className="p-0 overflow-hidden">
          <div className="px-4 py-3.5 border-b border-[var(--border-divider)] flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
            <div>
              <h2 className="text-[14px] font-medium text-[var(--text-strong)]">
                Ingestion &amp; Indexing History
              </h2>
              <p className="mt-0.5 text-[12px] text-[var(--text-muted)]">
                Track extraction and vector embedding jobs, failure diagnostics, and eligible retry
                actions.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-[180px] flex-1 sm:flex-initial">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-[var(--text-muted)]" />
                <input
                  type="text"
                  value={jobSearchInput}
                  onChange={(e) => setJobSearchInput(e.target.value)}
                  placeholder="Filter by document..."
                  className="h-8 w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-card)] pl-8 pr-3 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--border-active)] focus:outline-none"
                />
              </div>

              <Dropdown
                size="sm"
                options={JOB_TYPE_OPTIONS}
                value={jobTypeFilter}
                onChange={(val) => {
                  setJobTypeFilter(val);
                  setJobsOffset(0);
                }}
                className="w-36"
              />
              <Dropdown
                size="sm"
                options={JOB_STATUS_OPTIONS}
                value={jobStatusFilter}
                onChange={(val) => {
                  setJobStatusFilter(val);
                  setJobsOffset(0);
                }}
                className="w-36"
              />
            </div>
          </div>

          <div className="p-4">
            {jobsLoading ? (
              <div className="space-y-2.5">
                {Array.from({ length: 5 }).map((_, idx) => (
                  <Skeleton key={idx} className="h-14 rounded-xl" />
                ))}
              </div>
            ) : jobsError ? (
              <EmptyState
                icon={<AlertCircle className="h-5 w-5" />}
                title="Unable to Load Ingestion History"
                description={jobsError}
              />
            ) : jobs.length === 0 ? (
              <EmptyState
                icon={<History className="h-5 w-5" />}
                title="No Ingestion Jobs Found"
                description={
                  jobStatusFilter || jobTypeFilter || jobSearch
                    ? "No processing jobs match your current filters."
                    : "Upload documents or trigger re-indexing to view processing activity."
                }
              />
            ) : (
              <div className="space-y-4">
                <div className="hidden md:block rounded-xl border border-[var(--border-divider)] overflow-hidden">
                  <div className="overflow-x-auto">
                    <table className="w-full text-left border-collapse">
                      <thead>
                        <tr className="border-b border-[var(--border-divider)] bg-[var(--bg-recessed)] text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                          <th className="py-2.5 px-3.5">Document</th>
                          <th className="py-2.5 px-3">Job Type</th>
                          <th className="py-2.5 px-3">Status</th>
                          <th className="py-2.5 px-3">Chunks</th>
                          <th className="py-2.5 px-3">Created</th>
                          <th className="py-2.5 px-3">Completed</th>
                          <th className="py-2.5 px-3">Error Details</th>
                          <th className="py-2.5 px-3.5 text-right">Actions</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--border-divider)] text-[12px]">
                        {jobs.map((job) => {
                          const safeErr =
                            job.status === "failed"
                              ? sanitizeProcessingError({
                                  errorCode: job.error_code,
                                  errorMessage: job.error_message,
                                })
                              : null;
                          const canRetryJob =
                            job.status === "failed" ||
                            (job.job_type === "embedding" &&
                              job.status === "completed" &&
                              job.document_processing_status === "completed" &&
                              embeddingActive);
                          const isBusy = retryingIds.has(`job-${job.id}`);

                          return (
                            <tr
                              key={job.id}
                              className="hover:bg-[var(--bg-hover)] transition-colors"
                            >
                              <td className="py-2.5 px-3.5">
                                <button
                                  type="button"
                                  onClick={() =>
                                    setInspectorState({
                                      documentId: job.document_id,
                                      initialTab: "extracted",
                                      highlightChunkId: null,
                                    })
                                  }
                                  className="font-medium text-[var(--text-strong)] hover:underline text-left cursor-pointer"
                                >
                                  {job.document_name}
                                </button>
                                <div className="text-[11px] text-[var(--text-muted)]">
                                  Attempt {job.attempt_count}/{job.max_attempts}
                                </div>
                              </td>
                              <td className="py-2.5 px-3 capitalize text-[var(--text-body)] whitespace-nowrap">
                                {job.job_type}
                              </td>
                              <td className="py-2.5 px-3 whitespace-nowrap">
                                <span
                                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium capitalize ${getJobStatusClasses(
                                    job.status
                                  )}`}
                                >
                                  {job.status}
                                </span>
                              </td>
                              <td className="py-2.5 px-3 font-mono text-[var(--text-body)] whitespace-nowrap">
                                {job.chunks_count > 0 ? job.chunks_count : "—"}
                              </td>
                              <td className="py-2.5 px-3 text-[var(--text-muted)] whitespace-nowrap">
                                {formatRelativeTime(job.created_at)}
                              </td>
                              <td className="py-2.5 px-3 text-[var(--text-muted)] whitespace-nowrap">
                                {job.completed_at
                                  ? formatRelativeTime(job.completed_at)
                                  : "—"}
                              </td>
                              <td className="py-2.5 px-3 text-[11.5px] text-[#EF4444] max-w-xs">
                                {safeErr || (
                                  <span className="text-[var(--text-muted)]">—</span>
                                )}
                              </td>
                              <td className="py-2.5 px-3.5 text-right whitespace-nowrap">
                                {canRetryJob ? (
                                  <Button
                                    variant="secondary"
                                    size="sm"
                                    disabled={isBusy}
                                    onClick={() =>
                                      void handleRetryAction(
                                        `job-${job.id}`,
                                        job.document_id,
                                        job.document_name,
                                        job.job_type === "embedding"
                                          ? "embedding"
                                          : "processing"
                                      )
                                    }
                                  >
                                    {isBusy ? (
                                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                    ) : (
                                      <RotateCw className="h-3.5 w-3.5" />
                                    )}
                                    {job.status === "failed" ? "Retry" : "Re-index"}
                                  </Button>
                                ) : (
                                  <Button
                                    variant="ghost"
                                    size="sm"
                                    onClick={() =>
                                      setInspectorState({
                                        documentId: job.document_id,
                                        initialTab: "extracted",
                                        highlightChunkId: null,
                                      })
                                    }
                                  >
                                    Inspect
                                  </Button>
                                )}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>

                {/* Mobile Job Cards */}
                <div className="md:hidden space-y-2.5">
                  {jobs.map((job) => {
                    const safeErr =
                      job.status === "failed"
                        ? sanitizeProcessingError({
                            errorCode: job.error_code,
                            errorMessage: job.error_message,
                          })
                        : null;
                    return (
                      <div
                        key={job.id}
                        className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3.5 space-y-2 text-[12px]"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <div className="font-medium text-[var(--text-strong)] truncate">
                              {job.document_name}
                            </div>
                            <div className="text-[11px] text-[var(--text-muted)] capitalize">
                              {job.job_type} · Chunks: {job.chunks_count}
                            </div>
                          </div>
                          <span
                            className={`inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-[10px] font-medium capitalize ${getJobStatusClasses(
                              job.status
                            )}`}
                          >
                            {job.status}
                          </span>
                        </div>
                        {safeErr && (
                          <div className="text-[11px] text-[#EF4444]">{safeErr}</div>
                        )}
                        <div className="flex items-center justify-between text-[11px] text-[var(--text-muted)]">
                          <span>Created {formatRelativeTime(job.created_at)}</span>
                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() =>
                              setInspectorState({
                                documentId: job.document_id,
                                initialTab: "extracted",
                                highlightChunkId: null,
                              })
                            }
                          >
                            Inspect
                          </Button>
                        </div>
                      </div>
                    );
                  })}
                </div>

                {/* Jobs Pagination */}
                <div className="flex flex-wrap items-center justify-between gap-3 pt-1 text-[12px] text-[var(--text-muted)]">
                  <div>
                    Showing <span className="text-[var(--text-primary)]">{jobsOffset + 1}</span>–
                    <span className="text-[var(--text-primary)]">
                      {Math.min(jobsOffset + jobs.length, jobsTotal)}
                    </span>{" "}
                    of <span className="text-[var(--text-primary)]">{jobsTotal}</span> jobs
                  </div>
                  <div className="flex items-center gap-2">
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => setJobsOffset((p) => Math.max(0, p - JOBS_PAGE_SIZE))}
                      disabled={jobsOffset === 0}
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                      Previous
                    </Button>
                    <span className="font-mono text-[11px] text-[var(--text-body)]">
                      Page {jobsCurrentPage} / {jobsTotalPages}
                    </span>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => setJobsOffset((p) => p + JOBS_PAGE_SIZE)}
                      disabled={jobsOffset + jobs.length >= jobsTotal}
                    >
                      Next
                      <ChevronRight className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
              </div>
            )}
          </div>
        </Card>
      )}

      {/* TAB 4: EMBEDDING & INDEX HEALTH */}
      {activeTab === "health" && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <Card className="p-5 space-y-4">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Cpu className="h-4 w-4 text-[var(--text-primary)]" />
                <h2 className="text-[14px] font-medium text-[var(--text-strong)]">
                  Embedding Configuration (Read-Only)
                </h2>
              </div>
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                  overview?.embedding_enabled
                    ? "border-[#10B981]/35 bg-[#10B981]/10 text-[#10B981]"
                    : "border-[#F59E0B]/35 bg-[#F59E0B]/10 text-[#F59E0B]"
                }`}
              >
                {overview?.embedding_enabled ? "Enabled" : "Disabled"}
              </span>
            </div>

            {overview ? (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-[12.5px]">
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3">
                  <div className="text-[11px] text-[var(--text-muted)]">Active Provider</div>
                  <div className="mt-1 font-medium capitalize text-[var(--text-strong)]">
                    {overview.embedding_provider}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3">
                  <div className="text-[11px] text-[var(--text-muted)]">Active Model</div>
                  <div className="mt-1 font-mono font-medium text-[var(--text-strong)]">
                    {overview.embedding_model}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3">
                  <div className="text-[11px] text-[var(--text-muted)]">Vector Dimensions</div>
                  <div className="mt-1 font-mono text-[var(--text-primary)]">
                    {overview.embedding_dimensions}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3">
                  <div className="text-[11px] text-[var(--text-muted)]">Batch Size</div>
                  <div className="mt-1 font-mono text-[var(--text-primary)]">
                    {overview.embedding_batch_size} chunks / batch
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3 sm:col-span-2 flex items-center justify-between">
                  <span className="text-[12px] text-[var(--text-body)]">
                    Provider Credentials Configured
                  </span>
                  <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-[var(--text-strong)]">
                    {overview.embedding_provider_configured ? (
                      <>
                        <CheckCircle2 className="h-3.5 w-3.5 text-[#10B981]" />
                        Configured
                      </>
                    ) : (
                      <>
                        <AlertCircle className="h-3.5 w-3.5 text-[#EF4444]" />
                        Not Configured
                      </>
                    )}
                  </span>
                </div>
              </div>
            ) : (
              <Skeleton className="h-44 rounded-xl" />
            )}

            <p className="text-[11.5px] leading-relaxed text-[var(--text-muted)]">
              Embedding settings are server-managed to preserve collection dimension compatibility
              and prevent accidental vector mismatches across existing indexed chunks.
            </p>
          </Card>

          <Card className="p-5 space-y-4">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Database className="h-4 w-4 text-[var(--text-primary)]" />
                <h2 className="text-[14px] font-medium text-[var(--text-strong)]">
                  Vector Database &amp; Collection Health
                </h2>
              </div>
              {overview && (
                <span
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
                    qdrantHealthy
                      ? "border-[#10B981]/35 bg-[#10B981]/10 text-[#10B981]"
                      : "border-[#EF4444]/35 bg-[#EF4444]/10 text-[#EF4444]"
                  }`}
                >
                  {qdrantHealthy ? "Connected" : "Unavailable"}
                </span>
              )}
            </div>

            {overview ? (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-[12.5px]">
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3 sm:col-span-2">
                  <div className="text-[11px] text-[var(--text-muted)]">Target Collection</div>
                  <div className="mt-1 font-mono text-[12px] text-[var(--text-strong)] break-all">
                    {overview.collection_name}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3">
                  <div className="text-[11px] text-[var(--text-muted)]">
                    Your Indexed Vectors
                  </div>
                  <div className="mt-1 font-mono font-medium text-[var(--text-strong)]">
                    {overview.user_vectors_count !== null
                      ? overview.user_vectors_count.toLocaleString()
                      : "Unavailable"}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3">
                  <div className="text-[11px] text-[var(--text-muted)]">
                    Collection Points
                  </div>
                  <div className="mt-1 font-mono text-[var(--text-primary)]">
                    {overview.collection_points_count !== null
                      ? `${overview.collection_points_count.toLocaleString()} points${
                          overview.collection_indexed_vectors_count &&
                          overview.collection_indexed_vectors_count > 0
                            ? ` (${overview.collection_indexed_vectors_count.toLocaleString()} indexed)`
                            : ""
                        }`
                      : "Unavailable"}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3">
                  <div className="text-[11px] text-[var(--text-muted)]">
                    Schema Compatibility
                  </div>
                  <div className="mt-1 font-medium text-[var(--text-primary)]">
                    {overview.collection_compatible === true
                      ? "Verified"
                      : overview.collection_compatible === false
                      ? "Incompatible"
                      : overview.collection_exists
                      ? "Unknown"
                      : "Pending First Index"}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3">
                  <div className="text-[11px] text-[var(--text-muted)]">
                    Last Successful Index
                  </div>
                  <div className="mt-1 text-[var(--text-body)]">
                    {overview.last_indexed_at
                      ? formatRelativeTime(overview.last_indexed_at)
                      : "Not indexed yet"}
                  </div>
                </div>
              </div>
            ) : (
              <Skeleton className="h-44 rounded-xl" />
            )}

            {overview && (
              <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3 text-[12px] text-[var(--text-body)]">
                <span className="font-medium text-[var(--text-strong)]">Status: </span>
                <span>{overview.qdrant_detail}</span>
              </div>
            )}
          </Card>
        </div>
      )}

      {/* Knowledge Document Inspector Modal */}
      <KnowledgeBaseDocumentModal
        key={
          inspectorState
            ? `${inspectorState.documentId}:${inspectorState.initialTab}:${inspectorState.highlightChunkId ?? ""}`
            : "closed"
        }
        documentId={inspectorState?.documentId ?? null}
        initialTab={inspectorState?.initialTab ?? "extracted"}
        highlightChunkId={inspectorState?.highlightChunkId ?? null}
        onClose={() => setInspectorState(null)}
        onActionCompleted={handleTriggerRefresh}
      />
    </div>
  );
}
