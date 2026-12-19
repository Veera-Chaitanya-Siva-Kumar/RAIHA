"use client";

import React, { useCallback, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import {
  ArrowLeft,
  BookOpen,
  Calendar,
  Clock,
  FileText,
  Folder,
  Link2,
  Loader2,
  MessageSquareText,
  Pencil,
  Plus,
  Search,
  Trash2,
  Unlink,
  Upload,
} from "lucide-react";
import { DocumentStatusBadge } from "@/components/documents/DocumentStatusBadge";
import { UploadModal } from "@/components/documents/UploadModal";
import { KnowledgeBaseDocumentModal } from "@/components/knowledge-base/KnowledgeBaseDocumentModal";
import { ProjectChatWorkspace } from "@/components/projects/ProjectChatWorkspace";
import { StatusPill, TypeBadge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { CosmicTabs } from "@/components/ui/CosmicTabs";
import { EmptyState } from "@/components/ui/EmptyState";
import { FileTypeIcon } from "@/components/ui/FileTypeIcon";
import { Modal } from "@/components/ui/Modal";
import { useApp } from "@/context/AppContext";
import { ApiError } from "@/lib/api/client";
import {
  attachDocumentToProjectApi,
  removeDocumentFromProjectApi,
} from "@/lib/api/projects";
import { deriveDocumentLifecycleState } from "@/lib/documents/processingStatus";
import type { DocumentItem, ProjectItem } from "@/types";
import { formatRelativeTime } from "@/utils/format";

type WorkspaceTab = "overview" | "documents" | "chat";

export interface ProjectWorkspacePanelProps {
  project: ProjectItem;
  onBack: () => void;
  onEditProject: (project: ProjectItem) => void;
  onDeleteProject: (project: ProjectItem) => void;
}

export function ProjectWorkspacePanel({
  project,
  onBack,
  onEditProject,
  onDeleteProject,
}: ProjectWorkspacePanelProps) {
  const router = useRouter();
  const {
    documents,
    embeddingEnabled,
    refreshProjects,
    refreshDocuments,
    createConversation,
    addToast,
  } = useApp();

  const [activeTab, setActiveTabState] = useState<WorkspaceTab>(() => {
    if (typeof window !== "undefined") {
      const tab = new URLSearchParams(window.location.search).get("tab");
      if (tab === "overview" || tab === "documents" || tab === "chat") {
        return tab;
      }
    }
    return "overview";
  });

  const setActiveTab = useCallback((tab: WorkspaceTab) => {
    setActiveTabState(tab);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      url.searchParams.set("tab", tab);
      if (tab !== "chat") {
        url.searchParams.delete("conversation");
      }
      window.history.replaceState({}, "", `${url.pathname}${url.search}`);
    }
  }, []);

  const [docSearch, setDocSearch] = useState("");
  const [uploadOpen, setUploadOpen] = useState(false);
  const [attachModalOpen, setAttachModalOpen] = useState(false);
  const [attachSearch, setAttachSearch] = useState("");
  const [attachingDocId, setAttachingDocId] = useState<string | null>(null);
  const [detachingDoc, setDetachingDoc] = useState<DocumentItem | null>(null);
  const [isDetaching, setIsDetaching] = useState(false);
  const [inspectDocId, setInspectDocId] = useState<string | null>(null);

  const projectDocs = useMemo(
    () =>
      documents
        .filter((d) => d.projectId === project.id)
        .sort((a, b) => b.uploadedTimestamp - a.uploadedTimestamp),
    [documents, project.id]
  );

  const filteredProjectDocs = useMemo(() => {
    const q = docSearch.trim().toLowerCase();
    if (!q) return projectDocs;
    return projectDocs.filter(
      (d) =>
        d.name.toLowerCase().includes(q) || d.type.toLowerCase().includes(q)
    );
  }, [projectDocs, docSearch]);

  const attachableDocs = useMemo(() => {
    const q = attachSearch.trim().toLowerCase();
    return documents
      .filter((d) => d.projectId !== project.id)
      .filter((d) => (!q ? true : d.name.toLowerCase().includes(q)));
  }, [documents, project.id, attachSearch]);

  const stats = useMemo(() => {
    let indexed = 0;
    let processing = 0;
    let failed = 0;
    for (const d of projectDocs) {
      const life = deriveDocumentLifecycleState({
        doc: d,
        statusDetail: null,
        embeddingEnabled,
      });
      if (d.embeddingStatus === "completed") indexed += 1;
      if (life.isActive) processing += 1;
      if (
        d.processingStatus === "failed" ||
        d.processingStatus === "requires_ocr" ||
        d.embeddingStatus === "failed"
      ) {
        failed += 1;
      }
    }
    return {
      total: projectDocs.length,
      indexed,
      processing,
      failed,
    };
  }, [projectDocs, embeddingEnabled]);

  const recentActivity = useMemo(() => {
    return projectDocs.slice(0, 6).map((d) => {
      const life = deriveDocumentLifecycleState({
        doc: d,
        statusDetail: null,
        embeddingEnabled,
      });
      return {
        id: d.id,
        name: d.name,
        statusLabel: life.label,
        tone: life.tone,
        isActive: life.isActive,
        timeLabel: d.embeddedAt
          ? `Indexed ${formatRelativeTime(d.embeddedAt)}`
          : `Added ${d.uploadedAt}`,
      };
    });
  }, [projectDocs, embeddingEnabled]);

  const handleAttachDoc = useCallback(
    async (doc: DocumentItem) => {
      if (attachingDocId) return;
      setAttachingDocId(doc.id);
      try {
        await attachDocumentToProjectApi(project.id, doc.id);
        await Promise.all([refreshProjects(), refreshDocuments()]);
        addToast({
          title: `Associated "${doc.name}"`,
          description: `Document is now linked to ${project.name}.`,
          variant: "success",
        });
        setAttachModalOpen(false);
      } catch (err) {
        addToast({
          title: "Failed to associate document",
          description:
            err instanceof ApiError ? err.message : "Unable to update project association.",
          variant: "error",
        });
      } finally {
        setAttachingDocId(null);
      }
    },
    [attachingDocId, project.id, project.name, refreshProjects, refreshDocuments, addToast]
  );

  const handleConfirmDetach = useCallback(async () => {
    if (!detachingDoc || isDetaching) return;
    setIsDetaching(true);
    try {
      await removeDocumentFromProjectApi(project.id, detachingDoc.id);
      await Promise.all([refreshProjects(), refreshDocuments()]);
      addToast({
        title: `Removed "${detachingDoc.name}" from project`,
        description: "The document remains safely stored in Documents and Knowledge Base.",
        variant: "default",
      });
      setDetachingDoc(null);
    } catch (err) {
      addToast({
        title: "Failed to remove association",
        description:
          err instanceof ApiError ? err.message : "Unable to unlink document.",
        variant: "error",
      });
    } finally {
      setIsDetaching(false);
    }
  }, [detachingDoc, isDetaching, project.id, refreshProjects, refreshDocuments, addToast]);

  const handleLaunchFullAiChat = useCallback(
    (draftPrompt?: string) => {
      const prompt =
        draftPrompt?.trim() ||
        `Summarize the key topics, findings, and architecture details across documents in the "${project.name}" project.`;
      createConversation(prompt, { projectId: project.id, documentId: null });
      router.push("/ai-chat");
    },
    [project.id, project.name, createConversation, router]
  );

  return (
    <div className="space-y-5">
      {/* Workspace Breadcrumb & Header */}
      <Card variant="glass" className="p-5 flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="space-y-1.5 min-w-0">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-1.5 text-[12px] font-medium text-[var(--text-muted)] hover:text-[var(--text-primary)] transition-colors cursor-pointer"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            <span>Back to All Projects</span>
          </button>

          <div className="flex flex-wrap items-center gap-2.5">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-[var(--cosmic-rim-border)] bg-[var(--bg-surface)]">
              <Folder className="h-4 w-4 text-[var(--text-primary)]" />
            </div>
            <h1 className="text-[22px] sm:text-[24px] font-semibold tracking-tight text-[var(--text-primary)] truncate">
              {project.name}
            </h1>
            <StatusPill
              tone={project.status === "archived" ? "warning" : "success"}
              label={project.status || "Active"}
            />
          </div>

          <p className="text-[13px] text-[var(--text-muted)]">
            {project.description || "No project description provided."}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <Button variant="secondary" size="sm" onClick={() => onEditProject(project)}>
            <Pencil className="h-3.5 w-3.5" />
            Edit
          </Button>
          <Button variant="danger" size="sm" onClick={() => onDeleteProject(project)}>
            <Trash2 className="h-3.5 w-3.5" />
            Delete
          </Button>
        </div>
      </Card>

      {/* Workspace Tabs */}
      <CosmicTabs<WorkspaceTab>
        ariaLabel="Project Workspace Sections"
        value={activeTab}
        onChange={setActiveTab}
        items={[
          {
            id: "overview",
            label: "Overview",
            icon: <BookOpen className="h-3.5 w-3.5" />,
          },
          {
            id: "documents",
            label: "Documents",
            icon: <FileText className="h-3.5 w-3.5" />,
            badge: projectDocs.length,
          },
          {
            id: "chat",
            label: "AI Chat",
            icon: <MessageSquareText className="h-3.5 w-3.5" />,
          },
        ]}
        rightSlot={
          <div className="flex items-center gap-3 text-[11px] text-[var(--text-muted)] px-1">
            <span className="inline-flex items-center gap-1">
              <Calendar className="h-3 w-3" />
              Created {project.createdAt.slice(0, 10)}
            </span>
            <span className="inline-flex items-center gap-1">
              <Clock className="h-3 w-3" />
              Updated {formatRelativeTime(project.updatedAt)}
            </span>
          </div>
        }
      />

      {/* OVERVIEW TAB */}
      {activeTab === "overview" && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3.5">
            <Card variant="interactive" className="p-4">
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                Associated Documents
              </div>
              <div className="mt-2 text-[22px] font-semibold text-[var(--text-strong)] tabular-nums">
                {stats.total}
              </div>
              <div className="mt-0.5 text-[11.5px] text-[var(--text-muted)]">
                In this project workspace
              </div>
            </Card>

            <Card variant="interactive" className="p-4">
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                Indexed for RAG
              </div>
              <div className="mt-2 text-[22px] font-semibold text-[#10B981] tabular-nums">
                {stats.indexed}
              </div>
              <div className="mt-0.5 text-[11.5px] text-[var(--text-muted)]">
                Ready for project AI Chat
              </div>
            </Card>

            <Card variant="interactive" className="p-4">
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                Processing
              </div>
              <div className="mt-2 text-[22px] font-semibold text-[var(--text-strong)] tabular-nums">
                {stats.processing}
              </div>
              <div className="mt-0.5 text-[11.5px] text-[var(--text-muted)]">
                Active extraction or embedding
              </div>
            </Card>

            <Card variant="interactive" className="p-4">
              <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                Failed Jobs
              </div>
              <div
                className={`mt-2 text-[22px] font-semibold tabular-nums ${
                  stats.failed > 0 ? "text-[#EF4444]" : "text-[var(--text-strong)]"
                }`}
              >
                {stats.failed}
              </div>
              <div className="mt-0.5 text-[11.5px] text-[var(--text-muted)]">
                Requires attention if &gt; 0
              </div>
            </Card>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <Card variant="glass" className="p-5 space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-[14px] font-medium text-[var(--text-strong)]">
                  Project Information
                </h2>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => onEditProject(project)}
                >
                  Edit Details
                </Button>
              </div>

              <div className="space-y-2.5 text-[12.5px]">
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3">
                  <div className="text-[11px] text-[var(--text-muted)]">Name</div>
                  <div className="mt-0.5 font-medium text-[var(--text-strong)]">
                    {project.name}
                  </div>
                </div>
                <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3">
                  <div className="text-[11px] text-[var(--text-muted)]">Description</div>
                  <div className="mt-0.5 text-[var(--text-body)] whitespace-pre-wrap">
                    {project.description || "No description provided."}
                  </div>
                </div>
                <div className="grid grid-cols-2 gap-2.5">
                  <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3">
                    <div className="text-[11px] text-[var(--text-muted)]">Created</div>
                    <div className="mt-0.5 text-[var(--text-primary)]">
                      {project.createdAt.slice(0, 10)}
                    </div>
                  </div>
                  <div className="rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3">
                    <div className="text-[11px] text-[var(--text-muted)]">Last Updated</div>
                    <div className="mt-0.5 text-[var(--text-primary)]">
                      {formatRelativeTime(project.updatedAt)}
                    </div>
                  </div>
                </div>
              </div>
            </Card>

            <Card className="p-5 space-y-3">
              <div className="flex items-center justify-between">
                <h2 className="text-[14px] font-medium text-[var(--text-strong)]">
                  Recent Project Activity
                </h2>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setActiveTab("documents")}
                >
                  View All Documents
                </Button>
              </div>

              {recentActivity.length === 0 ? (
                <EmptyState
                  icon={<FileText className="h-5 w-5" />}
                  title="No Activity Yet"
                  description="Upload or associate documents to start building project knowledge."
                  action={
                    <Button
                      variant="primary"
                      size="sm"
                      onClick={() => setUploadOpen(true)}
                    >
                      <Upload className="h-3.5 w-3.5" />
                      Upload Document
                    </Button>
                  }
                />
              ) : (
                <div className="space-y-2">
                  {recentActivity.map((item) => (
                    <div
                      key={item.id}
                      className="flex items-center justify-between gap-3 rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] px-3 py-2.5 text-[12px]"
                    >
                      <div className="min-w-0">
                        <button
                          type="button"
                          onClick={() => setInspectDocId(item.id)}
                          className="font-medium text-[var(--text-strong)] hover:underline truncate block max-w-[260px] cursor-pointer"
                        >
                          {item.name}
                        </button>
                        <div className="text-[11px] text-[var(--text-muted)]">
                          {item.timeLabel}
                        </div>
                      </div>
                      <DocumentStatusBadge
                        label={item.statusLabel}
                        tone={item.tone}
                        isActive={item.isActive}
                      />
                    </div>
                  ))}
                </div>
              )}
            </Card>
          </div>
        </div>
      )}

      {/* DOCUMENTS TAB */}
      {activeTab === "documents" && (
        <Card className="p-0 overflow-hidden">
          <div className="px-4 py-3.5 border-b border-[var(--border-divider)] flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
            <div>
              <h2 className="text-[14px] font-medium text-[var(--text-strong)]">
                Project Documents
              </h2>
              <p className="mt-0.5 text-[12px] text-[var(--text-muted)]">
                Upload new files, link existing documents, inspect extracted chunks, or safely
                unlink documents.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-[180px] flex-1 sm:flex-initial">
                <Search className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-[var(--text-muted)]" />
                <input
                  type="text"
                  value={docSearch}
                  onChange={(e) => setDocSearch(e.target.value)}
                  placeholder="Filter project documents..."
                  className="h-8 w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-card)] pl-8 pr-3 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--border-active)] focus:outline-none"
                />
              </div>

              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  setAttachSearch("");
                  setAttachModalOpen(true);
                }}
              >
                <Link2 className="h-3.5 w-3.5" />
                Associate Existing
              </Button>

              <Button variant="primary" size="sm" onClick={() => setUploadOpen(true)}>
                <Plus className="h-3.5 w-3.5" />
                Upload to Project
              </Button>
            </div>
          </div>

          <div className="p-4">
            {filteredProjectDocs.length === 0 ? (
              <EmptyState
                icon={<FileText className="h-5 w-5" />}
                title={
                  projectDocs.length === 0
                    ? "No Documents Associated Yet"
                    : "No Matching Project Documents"
                }
                description={
                  projectDocs.length === 0
                    ? "Upload a document directly to this project or associate an existing document from your workspace."
                    : "Try clearing your search filter."
                }
                action={
                  projectDocs.length === 0 ? (
                    <div className="flex flex-wrap items-center justify-center gap-2">
                      <Button variant="primary" size="sm" onClick={() => setUploadOpen(true)}>
                        <Upload className="h-3.5 w-3.5" />
                        Upload Document
                      </Button>
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => setAttachModalOpen(true)}
                      >
                        <Link2 className="h-3.5 w-3.5" />
                        Associate Existing
                      </Button>
                    </div>
                  ) : (
                    <Button variant="secondary" size="sm" onClick={() => setDocSearch("")}>
                      Reset Search
                    </Button>
                  )
                }
              />
            ) : (
              <>
                {/* Desktop Table */}
                <div className="hidden md:block rounded-xl border border-[var(--border-divider)] overflow-hidden">
                  <div className="overflow-x-auto">
                    <table className="w-full text-left border-collapse">
                      <thead>
                        <tr className="border-b border-[var(--border-divider)] bg-[var(--bg-recessed)] text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                          <th className="py-2.5 px-3.5">Document</th>
                          <th className="py-2.5 px-3">Format / Size</th>
                          <th className="py-2.5 px-3">Status</th>
                          <th className="py-2.5 px-3">Uploaded</th>
                          <th className="py-2.5 px-3.5 text-right">Actions</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--border-divider)] text-[12.5px]">
                        {filteredProjectDocs.map((doc) => {
                          const life = deriveDocumentLifecycleState({
                            doc,
                            statusDetail: null,
                            embeddingEnabled,
                          });
                          return (
                            <tr
                              key={doc.id}
                              className="hover:bg-[var(--bg-hover)] transition-colors"
                            >
                              <td className="py-2.5 px-3.5">
                                <div className="flex items-center gap-2.5">
                                  <FileTypeIcon type={doc.type} />
                                  <button
                                    type="button"
                                    onClick={() => setInspectDocId(doc.id)}
                                    className="font-medium text-[var(--text-strong)] hover:underline text-left cursor-pointer"
                                  >
                                    {doc.name}
                                  </button>
                                </div>
                              </td>
                              <td className="py-2.5 px-3 whitespace-nowrap">
                                <div className="flex items-center gap-1.5">
                                  <TypeBadge label={doc.type} />
                                  <span className="text-[11.5px] text-[var(--text-muted)]">
                                    {doc.sizeLabel}
                                  </span>
                                </div>
                              </td>
                              <td className="py-2.5 px-3 whitespace-nowrap">
                                <DocumentStatusBadge
                                  label={life.label}
                                  tone={life.tone}
                                  isActive={life.isActive}
                                />
                              </td>
                              <td className="py-2.5 px-3 text-[11.5px] text-[var(--text-muted)] whitespace-nowrap">
                                {doc.uploadedAt}
                              </td>
                              <td className="py-2.5 px-3.5 text-right whitespace-nowrap">
                                <div className="inline-flex items-center gap-1.5">
                                  <Button
                                    variant="secondary"
                                    size="sm"
                                    onClick={() => setInspectDocId(doc.id)}
                                  >
                                    Inspect
                                  </Button>
                                  <Button
                                    variant="ghost"
                                    size="sm"
                                    onClick={() => setDetachingDoc(doc)}
                                    title="Remove from project without deleting the document"
                                  >
                                    <Unlink className="h-3.5 w-3.5" />
                                    Remove
                                  </Button>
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
                  {filteredProjectDocs.map((doc) => {
                    const life = deriveDocumentLifecycleState({
                      doc,
                      statusDetail: null,
                      embeddingEnabled,
                    });
                    return (
                      <div
                        key={doc.id}
                        className="rounded-xl border border-[var(--border-divider)] bg-[var(--bg-recessed)] p-3.5 space-y-2"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="flex items-center gap-2 min-w-0">
                            <FileTypeIcon type={doc.type} />
                            <div className="min-w-0">
                              <div className="text-[13px] font-medium text-[var(--text-strong)] truncate">
                                {doc.name}
                              </div>
                              <div className="text-[11px] text-[var(--text-muted)]">
                                {doc.type} · {doc.sizeLabel}
                              </div>
                            </div>
                          </div>
                          <DocumentStatusBadge
                            label={life.label}
                            tone={life.tone}
                            isActive={life.isActive}
                          />
                        </div>
                        <div className="flex items-center justify-end gap-2">
                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => setInspectDocId(doc.id)}
                          >
                            Inspect
                          </Button>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => setDetachingDoc(doc)}
                          >
                            Remove
                          </Button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </>
            )}
          </div>
        </Card>
      )}

      {/* AI CHAT TAB */}
      {activeTab === "chat" && (
        <ProjectChatWorkspace
          project={project}
          indexedDocCount={stats.indexed}
          totalDocCount={stats.total}
          onInspectDocument={(docId) => setInspectDocId(docId)}
          onLaunchFullAiChat={(draft) => handleLaunchFullAiChat(draft)}
        />
      )}

      {/* Existing Upload Modal pre-scoped to this Project */}
      <UploadModal
        key={`proj-upload-${project.id}-${uploadOpen ? "open" : "closed"}`}
        open={uploadOpen}
        onClose={() => {
          setUploadOpen(false);
          void refreshProjects();
        }}
        defaultProjectId={project.id}
      />

      {/* Associate Existing Document Modal */}
      <Modal
        open={attachModalOpen}
        onClose={() => !attachingDocId && setAttachModalOpen(false)}
        title="Associate Existing Document"
        subtitle={`Link an owned document into "${project.name}".`}
        maxWidthClass="max-w-lg"
      >
        <div className="space-y-3">
          <div className="relative">
            <Search className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-[var(--text-muted)]" />
            <input
              type="text"
              value={attachSearch}
              onChange={(e) => setAttachSearch(e.target.value)}
              placeholder="Search your documents..."
              className="h-9 w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-recessed)] pl-8 pr-3 text-[12.5px] text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--border-active)] focus:outline-none"
            />
          </div>

          {attachableDocs.length === 0 ? (
            <EmptyState
              icon={<FileText className="h-5 w-5" />}
              title="No Available Documents"
              description="All matching owned documents are already associated with this project."
            />
          ) : (
            <div className="max-h-72 overflow-y-auto space-y-2 pr-1">
              {attachableDocs.map((doc) => (
                <div
                  key={doc.id}
                  className="flex items-center justify-between gap-3 rounded-lg border border-[var(--border-divider)] bg-[var(--bg-recessed)] px-3 py-2 text-[12px]"
                >
                  <div className="flex items-center gap-2 min-w-0">
                    <FileTypeIcon type={doc.type} />
                    <div className="min-w-0">
                      <div className="font-medium text-[var(--text-strong)] truncate">
                        {doc.name}
                      </div>
                      <div className="text-[11px] text-[var(--text-muted)]">
                        {doc.type} · {doc.sizeLabel} · Current: {doc.project}
                      </div>
                    </div>
                  </div>
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={attachingDocId !== null}
                    onClick={() => void handleAttachDoc(doc)}
                  >
                    {attachingDocId === doc.id ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      "Associate"
                    )}
                  </Button>
                </div>
              ))}
            </div>
          )}
        </div>
      </Modal>

      {/* Safe Unlink Confirmation Modal */}
      <Modal
        open={detachingDoc !== null}
        onClose={() => !isDetaching && setDetachingDoc(null)}
        title="Remove Document from Project"
        subtitle="Non-destructive association removal."
      >
        <div className="space-y-4">
          <p className="text-[13px] text-[var(--text-body)]">
            Remove{" "}
            <span className="font-semibold text-[var(--text-primary)]">
              {detachingDoc?.name}
            </span>{" "}
            from{" "}
            <span className="font-semibold text-[var(--text-primary)]">
              {project.name}
            </span>
            ? The file and its extracted knowledge chunks will remain intact in Documents and
            Knowledge Base.
          </p>
          <div className="flex items-center justify-end gap-2.5 pt-2">
            <Button
              variant="secondary"
              size="sm"
              disabled={isDetaching}
              onClick={() => setDetachingDoc(null)}
            >
              Cancel
            </Button>
            <Button
              variant="primary"
              size="sm"
              disabled={isDetaching}
              onClick={() => void handleConfirmDetach()}
            >
              {isDetaching ? "Removing..." : "Remove Association"}
            </Button>
          </div>
        </div>
      </Modal>

      {/* Reuse Knowledge Base Document Inspector Modal */}
      <KnowledgeBaseDocumentModal
        key={inspectDocId ? `proj-inspect-${inspectDocId}` : "closed"}
        documentId={inspectDocId}
        initialTab="extracted"
        onClose={() => setInspectDocId(null)}
        onActionCompleted={() => void refreshDocuments()}
      />
    </div>
  );
}
