"use client";

import React, { useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  Clock,
  Download,
  FileText,
  FolderKanban,
  Pencil,
  Save,
  Trash2,
  X,
} from "lucide-react";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { CosmicBackdrop } from "@/components/brand/CosmicBackdrop";
import { StatusPill, TypeBadge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import type {
  ApiReport,
  ApiReportCategoryMetadata,
  ApiReportUpdatePayload,
  ReportCategory,
} from "@/lib/api/types";

interface ReportPreviewPanelProps {
  report: ApiReport;
  categories: ApiReportCategoryMetadata[];
  exportingFormat: "pdf" | "docx" | null;
  onBack?: () => void;
  onExport: (report: ApiReport, format: "pdf" | "docx") => Promise<void>;
  onUpdate: (reportId: string, payload: ApiReportUpdatePayload) => Promise<void>;
  onRequestDelete: (report: ApiReport) => void;
}

export function ReportStatusBadge({ status }: { status: string }) {
  const toneMap: Record<string, "success" | "danger" | "info" | "neutral"> = {
    completed: "success",
    failed: "danger",
    generating: "info",
  };
  const label = status.charAt(0).toUpperCase() + status.slice(1);
  return (
    <StatusPill
      tone={toneMap[status] ?? "neutral"}
      dot={status !== "generating"}
      icon={status === "generating" ? <Clock className="h-3 w-3 animate-spin" /> : undefined}
      label={label}
    />
  );
}

function ReportPreviewEditor({
  report,
  categories,
  exportingFormat,
  onBack,
  onExport,
  onUpdate,
  onRequestDelete,
}: ReportPreviewPanelProps) {
  const [editing, setEditing] = useState(false);
  const [titleDraft, setTitleDraft] = useState(report.title);
  const [categoryDraft, setCategoryDraft] = useState<ReportCategory>(
    (report.category as ReportCategory) || "general_ai"
  );
  const [contentDraft, setContentDraft] = useState(report.content_markdown ?? "");
  const [saving, setSaving] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);

  const canExport =
    report.status !== "generating" &&
    Boolean(report.content_markdown && report.content_markdown.trim());

  const categoryLabel =
    categories.find((c) => c.key === report.category)?.label ??
    report.category.replace(/_/g, " ");

  const sourceDocNames =
    report.document_names && report.document_names.length > 0
      ? report.document_names
      : report.document_name
      ? [report.document_name]
      : [];

  async function handleSaveEdit(e: React.FormEvent) {
    e.preventDefault();
    const cleanedTitle = titleDraft.trim();
    const cleanedContent = contentDraft.trim();
    if (!cleanedTitle) {
      setEditError("Report title cannot be empty.");
      return;
    }
    if (!cleanedContent) {
      setEditError("Report content cannot be empty.");
      return;
    }
    setSaving(true);
    setEditError(null);
    try {
      await onUpdate(report.id, {
        title: cleanedTitle,
        category: categoryDraft,
        content_markdown: cleanedContent,
      });
      setEditing(false);
    } catch (err) {
      setEditError(
        err instanceof Error ? err.message : "Failed to save report changes."
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card variant="glass" className="relative w-full overflow-hidden p-5 space-y-4">
      <CosmicBackdrop variant="spiral-galaxy" placement="corner" withFlares={false} />
      {/* Compact Header */}
      <div className="relative z-10 space-y-3 border-b border-[var(--border-divider)] pb-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            {onBack && (
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={onBack}
              >
                <ArrowLeft className="h-3.5 w-3.5" />
                Back to Reports
              </Button>
            )}
            <ReportStatusBadge status={report.status} />
            <TypeBadge label={categoryLabel} />
            {report.grounding_status && (
              <TypeBadge
                label={
                  report.used_rag
                    ? `RAG: ${report.grounding_status}`
                    : report.grounding_status
                }
              />
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5 shrink-0">
            {!editing && (
              <>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  disabled={!canExport || exportingFormat !== null}
                  onClick={() => void onExport(report, "pdf")}
                >
                  <Download className="h-3.5 w-3.5" />
                  {exportingFormat === "pdf" ? "Exporting..." : "PDF"}
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  disabled={!canExport || exportingFormat !== null}
                  onClick={() => void onExport(report, "docx")}
                >
                  <Download className="h-3.5 w-3.5" />
                  {exportingFormat === "docx" ? "Exporting..." : "DOCX"}
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => {
                    setTitleDraft(report.title);
                    setCategoryDraft(
                      (report.category as ReportCategory) || "general_ai"
                    );
                    setContentDraft(report.content_markdown ?? "");
                    setEditError(null);
                    setEditing(true);
                  }}
                >
                  <Pencil className="h-3.5 w-3.5" />
                  Edit
                </Button>
              </>
            )}
            <Button
              type="button"
              size="sm"
              variant="danger"
              onClick={() => onRequestDelete(report)}
              aria-label={`Delete ${report.title}`}
            >
              <Trash2 className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>

        <div className="min-w-0 space-y-2">
          <h2 className="text-lg font-semibold text-[var(--text-primary)] break-words">
            {report.title}
          </h2>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[11px] text-[var(--text-muted)]">
            <span>
              Created {new Date(report.created_at).toLocaleString()}
            </span>
            {report.project_name && (
              <span className="inline-flex items-center gap-1 text-[var(--text-secondary)]">
                <FolderKanban className="h-3 w-3" />
                {report.project_name}
              </span>
            )}
            {report.provider && (
              <span>
                {report.provider} / {report.logical_model ?? report.model}
              </span>
            )}
            {report.latency_ms != null && (
              <span>{Math.round(report.latency_ms)} ms</span>
            )}
          </div>

          {sourceDocNames.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
              <span className="text-[11px] font-medium text-[var(--text-muted)]">
                Sources ({sourceDocNames.length}):
              </span>
              {sourceDocNames.map((docName, idx) => (
                <span
                  key={`${docName}-${idx}`}
                  className="inline-flex items-center gap-1 rounded-md border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/80 px-2 py-0.5 text-[11px] text-[var(--text-secondary)]"
                >
                  <FileText className="h-3 w-3 shrink-0" />
                  <span className="max-w-[240px] truncate">{docName}</span>
                </span>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Instructions Note */}
      {report.instructions && (
        <div className="relative z-10 rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/75 px-3 py-2 text-[11px] text-[var(--text-muted)]">
          <span className="font-medium text-[var(--text-secondary)]">
            Generation Instructions:{" "}
          </span>
          {report.instructions}
        </div>
      )}

      {/* Error State */}
      {report.error_message && !editing && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2.5 text-xs text-red-400"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <div>
            <p className="font-semibold">
              {report.error_code ?? "REPORT_GENERATION_FAILED"}
            </p>
            <p className="mt-0.5">{report.error_message}</p>
          </div>
        </div>
      )}

      {/* Editor vs Dedicated Scrollable Preview */}
      {editing ? (
        <form onSubmit={handleSaveEdit} className="space-y-3">
          {editError && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-400"
            >
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{editError}</span>
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div className="sm:col-span-2">
              <label
                htmlFor="edit-report-title"
                className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
              >
                Title
              </label>
              <input
                id="edit-report-title"
                type="text"
                value={titleDraft}
                onChange={(e) => setTitleDraft(e.target.value)}
                maxLength={200}
                className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--text-primary)] focus:outline-none"
              />
            </div>

            <div>
              <label
                htmlFor="edit-report-category"
                className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
              >
                Category
              </label>
              <select
                id="edit-report-category"
                value={categoryDraft}
                onChange={(e) =>
                  setCategoryDraft(e.target.value as ReportCategory)
                }
                className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--text-primary)] focus:outline-none"
              >
                {categories.map((cat) => (
                  <option key={cat.key} value={cat.key}>
                    {cat.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <label
              htmlFor="edit-report-markdown"
              className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
            >
              Markdown Content
            </label>
            <textarea
              id="edit-report-markdown"
              rows={16}
              value={contentDraft}
              onChange={(e) => setContentDraft(e.target.value)}
              className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 font-mono text-xs text-[var(--text-primary)] focus:border-[var(--text-primary)] focus:outline-none"
            />
          </div>

          <div className="flex items-center justify-end gap-2">
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => setEditing(false)}
            >
              <X className="h-3.5 w-3.5" />
              Cancel
            </Button>
            <Button
              type="submit"
              size="sm"
              variant="primary"
              disabled={saving}
            >
              <Save className="h-3.5 w-3.5" />
              {saving ? "Saving..." : "Save Report"}
            </Button>
          </div>
        </form>
      ) : (
        <div
          data-testid="report-content-scroll"
          className="relative z-10 max-h-[calc(100vh-19rem)] min-h-[300px] overflow-y-auto pr-1 space-y-4"
        >
          {report.content_markdown ? (
            <div className="cosmic-card rounded-xl border p-5 sm:p-6">
              <MarkdownRenderer content={report.content_markdown} />
            </div>
          ) : (
            <div className="rounded-xl border border-dashed border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)] p-8 text-center text-xs text-[var(--text-muted)]">
              No report content generated. Click Edit to author content manually or generate a new report.
            </div>
          )}

          {report.citations.length > 0 && (
            <div className="space-y-2 border-t border-[var(--border-divider)] pt-3">
              <h3 className="flex items-center gap-1.5 text-xs font-semibold text-[var(--text-secondary)]">
                <FileText className="h-3.5 w-3.5" />
                Source References &amp; Citations ({report.citations.length})
              </h3>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {report.citations.map((cit, idx) => (
                  <div
                    key={`${cit.chunk_id}-${idx}`}
                    className="cosmic-card flex items-center justify-between gap-2 rounded-lg border px-3 py-2 text-[11px]"
                  >
                    <span className="truncate font-medium text-[var(--text-primary)]">
                      [{cit.citation_id}] {cit.document_name}
                    </span>
                    <span className="shrink-0 font-mono text-[var(--text-muted)]">
                      Chunk {cit.chunk_index}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}

export function ReportPreviewPanel(props: ReportPreviewPanelProps) {
  return <ReportPreviewEditor key={props.report.id} {...props} />;
}
