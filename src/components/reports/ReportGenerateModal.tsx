"use client";

import React, { useMemo, useState } from "react";
import { AlertCircle, Check, FileSpreadsheet, FileText, X } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import { useApp } from "@/context/AppContext";
import type {
  ApiAiModelSummary,
  ApiAiProviderSummary,
  ApiReportCategoryMetadata,
  ApiReportGeneratePayload,
  ReportCategory,
} from "@/lib/api/types";
import type { DocumentItem, ProjectItem } from "@/types";

interface ReportGenerateModalProps {
  open: boolean;
  onClose: () => void;
  categories: ApiReportCategoryMetadata[];
  projects: ProjectItem[];
  documents: DocumentItem[];
  providers: ApiAiProviderSummary[];
  models: ApiAiModelSummary[];
  onGenerate: (payload: ApiReportGeneratePayload) => Promise<void>;
}

const DEFAULT_CATEGORIES: ApiReportCategoryMetadata[] = [
  {
    key: "document_summary",
    label: "Document Summary",
    description: "Structured summary grounded in selected uploaded documents with citations.",
  },
  {
    key: "project_report",
    label: "Project Report",
    description: "Executive report across a project and its indexed documents.",
  },
  {
    key: "research_report",
    label: "Research Report",
    description: "In-depth analytical synthesis with structured findings and references.",
  },
  {
    key: "technical_report",
    label: "Technical Report",
    description: "Architecture, implementation, and engineering assessment.",
  },
  {
    key: "general_ai",
    label: "General AI Report",
    description: "Flexible AI-generated briefing tailored to user instructions.",
  },
];

function GenerateFormBody({
  onClose,
  categories,
  projects,
  documents,
  providers,
  models,
  onGenerate,
}: Omit<ReportGenerateModalProps, "open">) {
  const { userPreferences } = useApp();
  const effectiveCategories =
    categories.length > 0 ? categories : DEFAULT_CATEGORIES;

  const [title, setTitle] = useState("");
  const [category, setCategory] = useState<ReportCategory>("document_summary");
  const [projectId, setProjectId] = useState("");
  const [selectedDocIds, setSelectedDocIds] = useState<string[]>([]);
  const [docSearch, setDocSearch] = useState("");
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [instructions, setInstructions] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const scopedDocuments = useMemo(() => {
    if (!projectId) return documents;
    return documents.filter((d) => d.projectId === projectId);
  }, [documents, projectId]);

  const visibleDocuments = useMemo(() => {
    const q = docSearch.trim().toLowerCase();
    if (!q) return scopedDocuments;
    return scopedDocuments.filter(
      (d) =>
        d.name.toLowerCase().includes(q) ||
        d.type.toLowerCase().includes(q)
    );
  }, [scopedDocuments, docSearch]);

  const selectedDocSet = useMemo(
    () => new Set(selectedDocIds),
    [selectedDocIds]
  );

  const selectedDocumentItems = useMemo(() => {
    const docById = new Map(documents.map((d) => [d.id, d]));
    return selectedDocIds
      .map((id) => docById.get(id))
      .filter((d): d is DocumentItem => Boolean(d));
  }, [documents, selectedDocIds]);

  const filteredModels = useMemo(() => {
    if (!provider) return models;
    return models.filter(
      (m) => m.provider.toLowerCase() === provider.toLowerCase()
    );
  }, [models, provider]);

  function handleProjectChange(nextPid: string) {
    setProjectId(nextPid);
    if (nextPid) {
      const validIds = new Set(
        documents.filter((d) => d.projectId === nextPid).map((d) => d.id)
      );
      setSelectedDocIds((prev) => prev.filter((id) => validIds.has(id)));
    }
  }

  function toggleDocumentSelection(docId: string) {
    setSelectedDocIds((prev) =>
      prev.includes(docId)
        ? prev.filter((id) => id !== docId)
        : [...prev, docId]
    );
  }

  function handleSelectAllVisible() {
    const scopedIds = scopedDocuments.map((d) => d.id);
    setSelectedDocIds(scopedIds);
  }

  function handleClearSelection() {
    setSelectedDocIds([]);
  }

  function handleProviderChange(nextProv: string) {
    setProvider(nextProv);
    if (nextProv && model) {
      const matched = models.find((m) => m.logical_id === model);
      if (matched && matched.provider.toLowerCase() !== nextProv.toLowerCase()) {
        setModel("");
      }
    }
  }

  function handleModelChange(nextModel: string) {
    setModel(nextModel);
    if (nextModel) {
      const matched = models.find((m) => m.logical_id === nextModel);
      if (matched) setProvider(matched.provider);
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const cleanedTitle = title.trim();
    if (!cleanedTitle) {
      setError("Report title is required.");
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      await onGenerate({
        title: cleanedTitle,
        category,
        project_id: projectId || null,
        document_id: selectedDocIds.length === 1 ? selectedDocIds[0] : null,
        document_ids: selectedDocIds,
        instructions: instructions.trim() || null,
        provider: provider || null,
        model: model || null,
      });
      onClose();
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to generate report."
      );
    } finally {
      setSubmitting(false);
    }
  }

  const selectedCategoryMeta = effectiveCategories.find(
    (c) => c.key === category
  );
  const allScopedSelected =
    scopedDocuments.length > 0 &&
    scopedDocuments.every((d) => selectedDocSet.has(d.id));

  return (
    <form
      onSubmit={handleSubmit}
      className="space-y-4 max-h-[78vh] overflow-y-auto pr-1"
    >
      {error && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-400"
        >
          <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      <div>
        <label
          htmlFor="report-title-input"
          className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
        >
          Report Title *
        </label>
        <input
          id="report-title-input"
          type="text"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          maxLength={200}
          placeholder="e.g. Q4 Enterprise Architecture Audit Report"
          className="w-full rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-2 text-xs text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
        />
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="report-category-select"
            className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
          >
            Report Type / Category
          </label>
          <select
            id="report-category-select"
            value={category}
            onChange={(e) => setCategory(e.target.value as ReportCategory)}
            className="w-full rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
          >
            {effectiveCategories.map((cat) => (
              <option key={cat.key} value={cat.key}>
                {cat.label}
              </option>
            ))}
          </select>
          {selectedCategoryMeta && (
            <p className="mt-1 text-[11px] text-[var(--text-muted)]">
              {selectedCategoryMeta.description}
            </p>
          )}
        </div>

        <div>
          <label
            htmlFor="report-project-select"
            className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
          >
            Associated Project (Optional)
          </label>
          <select
            id="report-project-select"
            value={projectId}
            onChange={(e) => handleProjectChange(e.target.value)}
            className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--text-primary)] focus:outline-none"
          >
            <option value="">None (Workspace-wide)</option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
          <p className="mt-1 text-[11px] text-[var(--text-muted)]">
            {projectId
              ? "Document list filtered to selected project."
              : "Showing all authorized workspace documents."}
          </p>
        </div>
      </div>

      {/* Multi-Select Source Documents */}
      <div className="space-y-2 rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/75 p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <span className="text-xs font-medium text-[var(--text-secondary)]">
              Source Documents (Optional)
            </span>
            <span
              data-testid="selected-doc-count"
              className="rounded-full border border-[var(--border-default)] bg-[var(--bg-surface)] px-2 py-0.5 text-[10px] font-medium text-[var(--text-primary)]"
            >
              {selectedDocIds.length === 0
                ? "0 selected (Auto scope)"
                : `${selectedDocIds.length} selected`}
            </span>
          </div>

          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={handleSelectAllVisible}
              disabled={scopedDocuments.length === 0 || allScopedSelected}
              className="rounded-md border border-[var(--border-default)] bg-[var(--bg-surface)] px-2 py-1 text-[11px] font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
            >
              Select All
            </button>
            <button
              type="button"
              onClick={handleClearSelection}
              disabled={selectedDocIds.length === 0}
              className="rounded-md border border-[var(--border-default)] bg-[var(--bg-surface)] px-2 py-1 text-[11px] font-medium text-[var(--text-secondary)] hover:text-[var(--text-primary)] disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
            >
              Clear Selection
            </button>
          </div>
        </div>

        {/* Removable Selected Document Chips */}
        {selectedDocumentItems.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {selectedDocumentItems.map((doc) => (
              <span
                key={doc.id}
                className="inline-flex items-center gap-1 rounded-full border border-[var(--border-default)] bg-[var(--bg-surface)] px-2.5 py-0.5 text-[11px] text-[var(--text-primary)]"
              >
                <FileText className="h-3 w-3 shrink-0 text-[var(--text-muted)]" />
                <span className="max-w-[180px] truncate">{doc.name}</span>
                <button
                  type="button"
                  onClick={() => toggleDocumentSelection(doc.id)}
                  aria-label={`Remove ${doc.name}`}
                  className="ml-0.5 rounded-full p-0.5 text-[var(--text-muted)] hover:bg-[var(--bg-card)] hover:text-[var(--text-primary)] cursor-pointer"
                >
                  <X className="h-2.5 w-2.5" />
                </button>
              </span>
            ))}
          </div>
        )}

        {scopedDocuments.length > 4 && (
          <input
            type="text"
            value={docSearch}
            onChange={(e) => setDocSearch(e.target.value)}
            placeholder="Filter documents by filename..."
            aria-label="Filter source documents"
            className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-2.5 py-1.5 text-[11px] text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--text-primary)] focus:outline-none"
          />
        )}

        {/* Multi-select checkbox list */}
        <div
          role="group"
          aria-label="Source documents selector"
          className="max-h-40 overflow-y-auto rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] divide-y divide-[var(--border-divider)]"
        >
          {visibleDocuments.length === 0 ? (
            <div className="px-3 py-4 text-center text-[11px] text-[var(--text-muted)]">
              {scopedDocuments.length === 0
                ? projectId
                  ? "No authorized documents found in the selected project."
                  : "No authorized documents uploaded yet. Report will use workspace AI context."
                : "No documents match your filter."}
            </div>
          ) : (
            visibleDocuments.map((doc) => {
              const checked = selectedDocSet.has(doc.id);
              return (
                <label
                  key={doc.id}
                  className={`flex items-center justify-between gap-2 px-3 py-2 text-xs transition-colors cursor-pointer ${
                    checked
                      ? "bg-[var(--bg-card)] text-[var(--text-primary)]"
                      : "text-[var(--text-secondary)] hover:bg-[var(--bg-card)]/60"
                  }`}
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleDocumentSelection(doc.id)}
                      className="sr-only"
                    />
                    <span
                      aria-hidden="true"
                      className={`flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors ${
                        checked
                          ? "border-[var(--text-primary)] bg-[var(--text-primary)] text-[var(--bg-page)]"
                          : "border-[var(--border-default)] bg-[var(--bg-surface)]"
                      }`}
                    >
                      {checked && <Check className="h-3 w-3 stroke-[2.5]" />}
                    </span>
                    <span className="truncate font-medium">{doc.name}</span>
                  </div>
                  <span className="shrink-0 rounded border border-[var(--border-default)] bg-[var(--bg-recessed)] px-1.5 py-0.5 text-[10px] uppercase text-[var(--text-muted)]">
                    {doc.type}
                  </span>
                </label>
              );
            })
          )}
        </div>

        <p className="text-[11px] text-[var(--text-muted)]">
          Leave empty for automatic project/workspace grounding, pick one document, or combine multiple documents for cross-document synthesis.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div>
          <label
            htmlFor="report-provider-select"
            className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
          >
            AI Provider
          </label>
          <select
            id="report-provider-select"
            value={provider}
            onChange={(e) => handleProviderChange(e.target.value)}
            className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--text-primary)] focus:outline-none"
          >
            <option value="">
              {userPreferences?.preferred_ai_provider
                ? `Settings Default (${userPreferences.preferred_ai_provider})`
                : "Runtime Default (Auto)"}
            </option>
            {providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.display_name}{" "}
                {p.configured ? "(Configured)" : "(Unconfigured)"}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label
            htmlFor="report-model-select"
            className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
          >
            AI Model
          </label>
          <select
            id="report-model-select"
            value={model}
            onChange={(e) => handleModelChange(e.target.value)}
            className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] focus:border-[var(--text-primary)] focus:outline-none"
          >
            <option value="">
              {userPreferences?.preferred_ai_model
                ? `Settings Default (${userPreferences.preferred_ai_model})`
                : "Provider Default Model"}
            </option>
            {filteredModels.map((m) => (
              <option key={m.logical_id} value={m.logical_id}>
                {m.display_name} ({m.provider})
              </option>
            ))}
          </select>
        </div>
      </div>

      <div>
        <label
          htmlFor="report-instructions-input"
          className="mb-1 block text-xs font-medium text-[var(--text-secondary)]"
        >
          Instructions / Focus Areas (Optional)
        </label>
        <textarea
          id="report-instructions-input"
          rows={3}
          value={instructions}
          onChange={(e) => setInstructions(e.target.value)}
          maxLength={4000}
          placeholder="Specify target audience, sections to emphasize, risks to evaluate, or comparison points..."
          className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--text-primary)] focus:outline-none"
        />
      </div>

      <div className="flex items-center justify-end gap-2 pt-2 border-t border-[var(--border-divider)]">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={onClose}
          disabled={submitting}
        >
          Cancel
        </Button>
        <Button
          type="submit"
          variant="primary"
          size="sm"
          disabled={submitting}
        >
          <FileSpreadsheet className="h-3.5 w-3.5" />
          {submitting ? "Generating Report..." : "Generate Report"}
        </Button>
      </div>
    </form>
  );
}

export function ReportGenerateModal(props: ReportGenerateModalProps) {
  return (
    <Modal
      open={props.open}
      onClose={props.onClose}
      title="Generate AI Report"
      subtitle="Create a grounded Markdown report using RAIHA's RAG pipeline and multi-provider AI runtime."
      maxWidthClass="max-w-2xl"
    >
      {props.open && <GenerateFormBody {...props} />}
    </Modal>
  );
}
