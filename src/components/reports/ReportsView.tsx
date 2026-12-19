"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Calendar,
  CheckCircle2,
  Download,
  Eye,
  FileSpreadsheet,
  FileText,
  FolderKanban,
  Layers,
  LayoutGrid,
  List,
  Plus,
  RefreshCw,
  Search,
  Trash2,
} from "lucide-react";
import { CosmicBackdrop } from "@/components/brand/CosmicBackdrop";
import { CosmicPageHero } from "@/components/brand/CosmicPageHero";
import { ReportGenerateModal } from "@/components/reports/ReportGenerateModal";
import {
  ReportPreviewPanel,
  ReportStatusBadge,
} from "@/components/reports/ReportPreviewPanel";
import { StatusPill, TypeBadge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { CosmicTabs } from "@/components/ui/CosmicTabs";
import { Dropdown, type DropdownOption } from "@/components/ui/Dropdown";
import { EmptyState } from "@/components/ui/EmptyState";
import { Modal } from "@/components/ui/Modal";
import { Skeleton } from "@/components/ui/Skeleton";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
import { fetchAiModels, fetchAiProviders } from "@/lib/api/agents";
import { ApiError } from "@/lib/api/client";
import {
  buildSafeReportFilename,
  deleteReportApi,
  exportReportBlob,
  fetchReports,
  fetchReportsDashboard,
  generateReportApi,
  updateReportApi,
} from "@/lib/api/reports";
import type {
  ApiAiModelSummary,
  ApiAiProviderSummary,
  ApiReport,
  ApiReportGeneratePayload,
  ApiReportsDashboard,
  ApiReportUpdatePayload,
} from "@/lib/api/types";
import { formatRelativeTime } from "@/utils/format";

const STATUS_OPTIONS: DropdownOption[] = [
  { label: "All Statuses", value: "all" },
  { label: "Completed", value: "completed" },
  { label: "Failed", value: "failed" },
  { label: "Generating", value: "generating" },
];

const SORT_OPTIONS: DropdownOption[] = [
  { label: "Newest First", value: "desc" },
  { label: "Oldest First", value: "asc" },
];

export function ReportsView() {
  const { isAuthenticated, isInitializing } = useAuth();
  const { projects, documents, addToast, notifyEvent } = useApp();

  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [dashboard, setDashboard] = useState<ApiReportsDashboard | null>(null);
  const [reports, setReports] = useState<ApiReport[]>([]);
  const [providers, setProviders] = useState<ApiAiProviderSummary[]>([]);
  const [models, setModels] = useState<ApiAiModelSummary[]>([]);

  // Filters & Selection
  const [searchQuery, setSearchQuery] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all");
  const [sortOrder, setSortOrder] = useState<"asc" | "desc">("desc");
  const [viewMode, setViewMode] = useState<"table" | "grid">("table");
  const [selectedReportId, setSelectedReportId] = useState<string | null>(null);

  // Modals & Actions
  const [generateOpen, setGenerateOpen] = useState(false);
  const [deletingReport, setDeletingReport] = useState<ApiReport | null>(null);
  const [exportingFormat, setExportingFormat] = useState<"pdf" | "docx" | null>(
    null
  );

  const loadWorkspaceData = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    setLoadError(null);
    try {
      const [dashRes, reportsRes, provRes, modelRes] = await Promise.all([
        fetchReportsDashboard(),
        fetchReports({ limit: 100, sort_order: "desc" }),
        fetchAiProviders(),
        fetchAiModels(),
      ]);
      setDashboard(dashRes);
      setReports(reportsRes.items);
      setProviders(provRes.items);
      setModels(modelRes.items);
      setSelectedReportId((prev) => {
        if (prev && reportsRes.items.some((r) => r.id === prev)) return prev;
        return null;
      });
    } catch (err) {
      setLoadError(
        err instanceof ApiError
          ? err.message
          : "Unable to load Reports workspace from backend."
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (isInitializing || !isAuthenticated) return;
    let active = true;
    Promise.all([
      fetchReportsDashboard(),
      fetchReports({ limit: 100, sort_order: "desc" }),
      fetchAiProviders(),
      fetchAiModels(),
    ])
      .then(([dashRes, reportsRes, provRes, modelRes]) => {
        if (!active) return;
        setDashboard(dashRes);
        setReports(reportsRes.items);
        setProviders(provRes.items);
        setModels(modelRes.items);
        setSelectedReportId((prev) => {
          if (prev && reportsRes.items.some((r) => r.id === prev)) return prev;
          return null;
        });
        setLoadError(null);
      })
      .catch((err) => {
        if (!active) return;
        setLoadError(
          err instanceof ApiError
            ? err.message
            : "Unable to load Reports workspace from backend."
        );
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [isInitializing, isAuthenticated]);

  const categories = useMemo(
    () => dashboard?.categories ?? [],
    [dashboard?.categories]
  );

  const categoryOptions: DropdownOption[] = useMemo(
    () => [
      { label: "All Categories", value: "all" },
      ...categories.map((c) => ({ label: c.label, value: c.key })),
    ],
    [categories]
  );

  const maxCategoryCount = useMemo(
    () => Math.max(1, ...(dashboard?.by_category.map((c) => c.count) ?? [1])),
    [dashboard?.by_category]
  );

  const reportTabItems = useMemo(() => {
    const items = [
      {
        id: "all",
        label: "All",
        badge: dashboard?.total_reports ?? reports.length,
      },
    ];
    for (const c of dashboard?.by_category ?? []) {
      items.push({
        id: c.category,
        label: c.label,
        badge: c.count,
      });
    }
    return items;
  }, [dashboard, reports.length]);

  const filteredReports = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const list = reports.filter((r) => {
      if (categoryFilter !== "all" && r.category !== categoryFilter) return false;
      if (statusFilter !== "all" && r.status !== statusFilter) return false;
      if (q) {
        const docsHay = (r.document_names ?? []).join(" ");
        const hay = `${r.title} ${r.project_name ?? ""} ${r.document_name ?? ""} ${docsHay}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    return [...list].sort((a, b) => {
      const ta = new Date(a.created_at).getTime();
      const tb = new Date(b.created_at).getTime();
      return sortOrder === "asc" ? ta - tb : tb - ta;
    });
  }, [reports, searchQuery, categoryFilter, statusFilter, sortOrder]);

  const selectedReport = useMemo(
    () => reports.find((r) => r.id === selectedReportId) ?? null,
    [reports, selectedReportId]
  );

  async function handleGenerateReport(payload: ApiReportGeneratePayload) {
    const created = await generateReportApi(payload);
    setSelectedReportId(created.id);
    if (created.status === "completed") {
      notifyEvent({
        title: `Generated "${created.title}"`,
        description: "Report saved to workspace library.",
        category: "agent_report_completion",
        variant: "success",
      });
    } else {
      addToast({
        title: created.error_message || `Report "${created.title}" failed`,
        variant: "error",
      });
    }
    await loadWorkspaceData(true);
  }

  async function handleUpdateReport(
    reportId: string,
    payload: ApiReportUpdatePayload
  ) {
    const updated = await updateReportApi(reportId, payload);
    addToast({
      title: `Saved "${updated.title}"`,
      variant: "success",
    });
    await loadWorkspaceData(true);
  }

  async function handleConfirmDelete() {
    if (!deletingReport) return;
    const target = deletingReport;
    try {
      await deleteReportApi(target.id);
      setDeletingReport(null);
      if (selectedReportId === target.id) {
        setSelectedReportId(null);
      }
      addToast({
        title: `Deleted report "${target.title}"`,
        variant: "default",
      });
      await loadWorkspaceData(true);
    } catch (err) {
      addToast({
        title: err instanceof Error ? err.message : "Failed to delete report.",
        variant: "error",
      });
    }
  }

  async function handleExport(report: ApiReport, format: "pdf" | "docx") {
    setExportingFormat(format);
    try {
      const blob = await exportReportBlob(report.id, format);
      const filename = buildSafeReportFilename(report.title, format);
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(url);
      addToast({
        title: `Exported ${filename}`,
        variant: "success",
      });
    } catch (err) {
      addToast({
        title:
          err instanceof Error
            ? err.message
            : `Failed to export ${format.toUpperCase()}.`,
        variant: "error",
      });
    } finally {
      setExportingFormat(null);
    }
  }

  return (
    <div className="space-y-6">
      {selectedReport ? (
        <ReportPreviewPanel
          report={selectedReport}
          categories={categories}
          exportingFormat={exportingFormat}
          onBack={() => setSelectedReportId(null)}
          onExport={handleExport}
          onUpdate={handleUpdateReport}
          onRequestDelete={setDeletingReport}
        />
      ) : (
        <>
          {/* Cosmic Spiral Galaxy Hero */}
          <CosmicPageHero
            title="Reports"
            description="Generate grounded Markdown deliverables from documents and projects, edit reports, verify citations, and export to PDF or DOCX."
            artwork="spiral-galaxy"
            eyebrow={
              <>
                <span>Grounded Reporting</span>
                <span>•</span>
                <span>PDF &amp; DOCX Export</span>
              </>
            }
            actions={
              <>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => void loadWorkspaceData(false)}
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
                  />
                  Refresh
                </Button>
                <Button
                  type="button"
                  variant="primary"
                  size="sm"
                  onClick={() => setGenerateOpen(true)}
                >
                  <Plus className="h-3.5 w-3.5" />
                  Generate Report
                </Button>
              </>
            }
          />

          {/* Load error */}
          {loadError && (
            <div
              role="alert"
              className="flex items-center justify-between gap-3 rounded-xl border border-red-500/40 bg-red-500/10 px-4 py-3 text-xs text-red-400"
            >
              <div className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0" />
                <span>{loadError}</span>
              </div>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={() => void loadWorkspaceData(false)}
              >
                Retry
              </Button>
            </div>
          )}

          {/* Dashboard KPIs */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {loading ? (
              Array.from({ length: 4 }).map((_, idx) => (
                <Skeleton key={idx} className="h-24 rounded-xl" />
              ))
            ) : (
              <>
                <Card variant="interactive" className="p-4">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                      Total Reports
                    </span>
                    <FileSpreadsheet className="h-4 w-4 text-[var(--text-muted)]" />
                  </div>
                  <p className="mt-2 text-2xl font-semibold tabular-nums text-[var(--text-strong)]">
                    {dashboard?.total_reports ?? reports.length}
                  </p>
                  <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                    Stored in workspace library
                  </p>
                </Card>

                <Card variant="interactive" className="p-4">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                      Generation Status
                    </span>
                    <CheckCircle2 className="h-4 w-4 text-[#10B981]" />
                  </div>
                  <div className="mt-2 flex items-baseline gap-2">
                    <p className="text-2xl font-semibold tabular-nums text-[var(--text-strong)]">
                      {dashboard?.completed_reports ?? 0}
                    </p>
                    <StatusPill
                      tone={(dashboard?.failed_reports ?? 0) > 0 ? "danger" : "success"}
                      dot
                      label={
                        (dashboard?.failed_reports ?? 0) > 0
                          ? `${dashboard?.failed_reports} failed`
                          : "Healthy"
                      }
                    />
                  </div>
                  <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                    Completed vs failed runs
                  </p>
                </Card>

                <Card variant="interactive" className="p-4">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                      Report Types
                    </span>
                    <Layers className="h-4 w-4 text-[var(--text-muted)]" />
                  </div>
                  <p className="mt-2 text-2xl font-semibold tabular-nums text-[var(--text-strong)]">
                    {dashboard?.by_category.filter((c) => c.count > 0).length ?? 0}
                    <span className="text-sm font-normal text-[var(--text-muted)]">
                      /{dashboard?.categories.length ?? 5}
                    </span>
                  </p>
                  <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                    Categories with generated reports
                  </p>
                </Card>

                <Card variant="interactive" className="p-4 flex items-end justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <Calendar className="h-3.5 w-3.5 text-[var(--text-muted)] shrink-0" />
                      <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)] truncate">
                        Last Generated
                      </span>
                    </div>
                    <p className="mt-2 text-lg font-semibold text-[var(--text-strong)] truncate">
                      {dashboard?.last_generated_at
                        ? formatRelativeTime(dashboard.last_generated_at)
                        : "None yet"}
                    </p>
                    <p className="mt-1 text-[11px] text-[var(--text-muted)] truncate">
                      {dashboard?.last_generated_at
                        ? new Date(dashboard.last_generated_at).toLocaleDateString()
                        : "Generate your first deliverable"}
                    </p>
                  </div>
                  {dashboard && dashboard.by_category.length > 0 && (
                    <div
                      aria-hidden="true"
                      className="flex h-10 items-end gap-1 shrink-0"
                      title="Distribution across report categories"
                    >
                      {dashboard.by_category.map((c) => {
                        const heightPct = Math.max(18, Math.round((c.count / maxCategoryCount) * 100));
                        return (
                          <span
                            key={c.category}
                            className="w-1.5 rounded-t bg-[var(--chart-stroke)]/70"
                            style={{ height: `${heightPct}%`, opacity: c.count > 0 ? 0.9 : 0.25 }}
                          />
                        );
                      })}
                    </div>
                  )}
                </Card>
              </>
            )}
          </div>

          {/* Cosmic Category Filter Tabs */}
          {dashboard && reportTabItems.length > 1 && (
            <CosmicTabs
              ariaLabel="Report Categories"
              value={categoryFilter}
              onChange={setCategoryFilter}
              items={reportTabItems}
            />
          )}

          {/* Full-Width Report Library */}
          <div className="space-y-4">
            <Card variant="glass" className="p-3">
              <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
                <div className="relative flex-1">
                  <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
                  <input
                    type="text"
                    value={searchQuery}
                    onChange={(e) => setSearchQuery(e.target.value)}
                    placeholder="Search reports by title, project, or document..."
                    aria-label="Search reports by title"
                    className="w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] py-1.5 pl-8 pr-3 text-xs text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
                  />
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <Dropdown
                    size="sm"
                    value={categoryFilter}
                    onChange={setCategoryFilter}
                    options={categoryOptions}
                  />
                  <Dropdown
                    size="sm"
                    value={statusFilter}
                    onChange={setStatusFilter}
                    options={STATUS_OPTIONS}
                  />
                  <Dropdown
                    size="sm"
                    value={sortOrder}
                    onChange={(val) => setSortOrder(val as "asc" | "desc")}
                    options={SORT_OPTIONS}
                  />
                  <div className="inline-flex items-center rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)] p-0.5">
                    <button
                      type="button"
                      aria-label="Table view"
                      onClick={() => setViewMode("table")}
                      className={`rounded-md p-1.5 transition-colors cursor-pointer ${
                        viewMode === "table"
                          ? "bg-[var(--bg-surface)] text-[var(--text-strong)]"
                          : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      <List className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      aria-label="Grid view"
                      onClick={() => setViewMode("grid")}
                      className={`rounded-md p-1.5 transition-colors cursor-pointer ${
                        viewMode === "grid"
                          ? "bg-[var(--bg-surface)] text-[var(--text-strong)]"
                          : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                      }`}
                    >
                      <LayoutGrid className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              </div>
            </Card>

            {loading ? (
              <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
                <Skeleton className="h-32 rounded-xl" />
                <Skeleton className="h-32 rounded-xl" />
                <Skeleton className="h-32 rounded-xl" />
              </div>
            ) : filteredReports.length === 0 ? (
              <EmptyState
                icon={<FileSpreadsheet className="h-5 w-5" />}
                title={
                  reports.length === 0
                    ? "No Reports Generated Yet"
                    : "No Matching Reports"
                }
                description={
                  reports.length === 0
                    ? "Generate a grounded Document Summary, Project Report, or Research briefing."
                    : "Try adjusting your search query or filters."
                }
                action={
                  reports.length === 0 ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="primary"
                      onClick={() => setGenerateOpen(true)}
                    >
                      <Plus className="h-3.5 w-3.5" />
                      Generate First Report
                    </Button>
                  ) : undefined
                }
              />
            ) : viewMode === "table" ? (
              <>
                {/* Desktop Cosmic Report Table */}
                <Card variant="glass" className="hidden md:block p-0 overflow-hidden">
                  <div className="overflow-x-auto">
                    <table className="w-full text-left border-collapse text-xs">
                      <thead>
                        <tr className="border-b border-[var(--border-divider)] bg-[var(--bg-recessed)]/80 text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                          <th className="py-2.5 px-4">Report</th>
                          <th className="py-2.5 px-3">Type</th>
                          <th className="py-2.5 px-3">Source</th>
                          <th className="py-2.5 px-3">Status</th>
                          <th className="py-2.5 px-3">Generated</th>
                          <th className="py-2.5 px-4 text-right">Actions</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--border-divider)]">
                        {filteredReports.map((rep) => {
                          const catLabel =
                            categories.find((c) => c.key === rep.category)?.label ??
                            rep.category.replace(/_/g, " ");
                          const sourceNames =
                            rep.document_names && rep.document_names.length > 0
                              ? rep.document_names
                              : rep.document_name
                              ? [rep.document_name]
                              : [];
                          const sourceLabel =
                            sourceNames.length > 1
                              ? `${sourceNames[0]} (+${sourceNames.length - 1})`
                              : sourceNames[0] ?? rep.project_name ?? "AI Core";
                          const canExport =
                            rep.status !== "generating" &&
                            Boolean(rep.content_markdown && rep.content_markdown.trim());

                          return (
                            <tr
                              key={rep.id}
                              className="transition-colors hover:bg-[var(--bg-hover)]/60"
                            >
                              <td className="py-3 px-4">
                                <button
                                  type="button"
                                  onClick={() => setSelectedReportId(rep.id)}
                                  className="flex items-center gap-2.5 text-left group cursor-pointer"
                                >
                                  <FileText className="h-4 w-4 shrink-0 text-[var(--text-muted)] group-hover:text-[var(--text-primary)]" />
                                  <span className="font-semibold text-[var(--text-strong)] group-hover:underline truncate max-w-xs">
                                    {rep.title}
                                  </span>
                                </button>
                              </td>
                              <td className="py-3 px-3 whitespace-nowrap">
                                <TypeBadge label={catLabel} />
                              </td>
                              <td
                                className="py-3 px-3 text-[var(--text-secondary)] max-w-[200px] truncate"
                                title={sourceNames.join(", ") || sourceLabel}
                              >
                                {sourceLabel}
                              </td>
                              <td className="py-3 px-3 whitespace-nowrap">
                                <ReportStatusBadge status={rep.status} />
                              </td>
                              <td className="py-3 px-3 text-[var(--text-muted)] whitespace-nowrap">
                                {formatRelativeTime(rep.created_at)}
                              </td>
                              <td className="py-3 px-4 text-right whitespace-nowrap">
                                <div className="inline-flex items-center gap-1">
                                  <Button
                                    type="button"
                                    size="sm"
                                    variant="secondary"
                                    aria-label={`Preview ${rep.title}`}
                                    onClick={() => setSelectedReportId(rep.id)}
                                  >
                                    <Eye className="h-3 w-3" />
                                    View
                                  </Button>
                                  <Button
                                    type="button"
                                    size="sm"
                                    variant="ghost"
                                    disabled={!canExport || exportingFormat !== null}
                                    aria-label={`Export ${rep.title} as PDF`}
                                    onClick={() => void handleExport(rep, "pdf")}
                                  >
                                    <Download className="h-3 w-3" />
                                    PDF
                                  </Button>
                                  <Button
                                    type="button"
                                    size="sm"
                                    variant="ghost"
                                    disabled={!canExport || exportingFormat !== null}
                                    aria-label={`Export ${rep.title} as DOCX`}
                                    onClick={() => void handleExport(rep, "docx")}
                                  >
                                    DOCX
                                  </Button>
                                  <button
                                    type="button"
                                    onClick={() => setDeletingReport(rep)}
                                    title="Delete report"
                                    aria-label={`Delete report ${rep.title}`}
                                    className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-red-500/10 hover:text-red-400 cursor-pointer"
                                  >
                                    <Trash2 className="h-3.5 w-3.5" />
                                  </button>
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </Card>

                {/* Mobile Report Cards */}
                <div className="space-y-3 md:hidden">
                  {filteredReports.map((rep) => {
                    const catLabel =
                      categories.find((c) => c.key === rep.category)?.label ??
                      rep.category.replace(/_/g, " ");
                    const sourceNames =
                      rep.document_names && rep.document_names.length > 0
                        ? rep.document_names
                        : rep.document_name
                        ? [rep.document_name]
                        : [];
                    const docSummary =
                      sourceNames.length > 1
                        ? `${sourceNames.length} documents`
                        : sourceNames[0] ?? rep.project_name ?? "AI Core";

                    return (
                      <Card key={rep.id} variant="interactive" className="p-4 space-y-2.5">
                        <div className="flex items-start justify-between gap-2">
                          <button
                            type="button"
                            onClick={() => setSelectedReportId(rep.id)}
                            className="min-w-0 flex-1 text-left cursor-pointer"
                          >
                            <p className="truncate text-sm font-semibold text-[var(--text-strong)]">
                              {rep.title}
                            </p>
                            <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                              <ReportStatusBadge status={rep.status} />
                              <TypeBadge label={catLabel} />
                            </div>
                          </button>
                          <button
                            type="button"
                            onClick={() => setDeletingReport(rep)}
                            aria-label={`Delete report ${rep.title}`}
                            className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-red-500/10 hover:text-red-400 cursor-pointer"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                        <div className="flex items-center justify-between text-[11px] text-[var(--text-muted)] border-t border-[var(--border-divider)] pt-2">
                          <span className="truncate">{docSummary}</span>
                          <span>{formatRelativeTime(rep.created_at)}</span>
                        </div>
                      </Card>
                    );
                  })}
                </div>
              </>
            ) : (
              <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2 xl:grid-cols-3">
                {filteredReports.map((rep) => {
                  const catLabel =
                    categories.find((c) => c.key === rep.category)?.label ??
                    rep.category.replace(/_/g, " ");
                  const sourceNames =
                    rep.document_names && rep.document_names.length > 0
                      ? rep.document_names
                      : rep.document_name
                      ? [rep.document_name]
                      : [];
                  const docSummary =
                    sourceNames.length > 1
                      ? `${sourceNames.length} documents (${sourceNames.slice(0, 2).join(", ")}${sourceNames.length > 2 ? ` +${sourceNames.length - 2}` : ""})`
                      : sourceNames[0] ?? null;

                  return (
                    <Card
                      key={rep.id}
                      variant="interactive"
                      className="relative flex flex-col justify-between overflow-hidden p-4.5"
                    >
                      <CosmicBackdrop variant="spiral-galaxy" placement="corner" withFlares={false} />
                      <div className="relative z-10 flex items-start justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => setSelectedReportId(rep.id)}
                          className="min-w-0 flex-1 text-left cursor-pointer"
                        >
                          <p className="truncate text-sm font-semibold text-[var(--text-strong)]">
                            {rep.title}
                          </p>
                          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                            <ReportStatusBadge status={rep.status} />
                            <TypeBadge label={catLabel} />
                          </div>
                        </button>

                        <button
                          type="button"
                          onClick={() => setDeletingReport(rep)}
                          title="Delete report"
                          aria-label={`Delete report ${rep.title}`}
                          className="rounded-lg p-1.5 text-[var(--text-muted)] hover:bg-red-500/10 hover:text-red-400 cursor-pointer"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>

                      <div className="relative z-10 mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-divider)] pt-2.5 text-[11px] text-[var(--text-muted)]">
                        <div className="flex flex-wrap items-center gap-2 min-w-0">
                          {rep.project_name && (
                            <span className="inline-flex items-center gap-1 truncate max-w-[140px]">
                              <FolderKanban className="h-3 w-3 shrink-0" />
                              <span className="truncate">{rep.project_name}</span>
                            </span>
                          )}
                          {docSummary && (
                            <span
                              title={sourceNames.join(", ")}
                              className="inline-flex items-center gap-1 truncate max-w-[200px]"
                            >
                              <FileText className="h-3 w-3 shrink-0" />
                              <span className="truncate">{docSummary}</span>
                            </span>
                          )}
                          {!rep.project_name && !docSummary && (
                            <span>AI Core</span>
                          )}
                        </div>
                        <span className="shrink-0">
                          {formatRelativeTime(rep.created_at)}
                        </span>
                      </div>
                    </Card>
                  );
                })}
              </div>
            )}
          </div>
        </>
      )}

      {/* Generate Report Modal */}
      <ReportGenerateModal
        open={generateOpen}
        onClose={() => setGenerateOpen(false)}
        categories={categories}
        projects={projects}
        documents={documents}
        providers={providers}
        models={models}
        onGenerate={handleGenerateReport}
      />

      {/* Delete Confirmation Modal */}
      <Modal
        open={Boolean(deletingReport)}
        onClose={() => setDeletingReport(null)}
        title="Delete Report"
        subtitle="Permanently remove this generated report from your workspace library."
        maxWidthClass="max-w-md"
      >
        {deletingReport && (
          <div className="space-y-4">
            <p className="text-xs text-[var(--text-secondary)]">
              Are you sure you want to delete{" "}
              <span className="font-semibold text-[var(--text-primary)]">
                {deletingReport.title}
              </span>
              ? This action cannot be undone.
            </p>
            <div className="flex items-center justify-end gap-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => setDeletingReport(null)}
              >
                Cancel
              </Button>
              <Button
                type="button"
                variant="danger"
                size="sm"
                onClick={() => void handleConfirmDelete()}
              >
                Confirm Delete
              </Button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
