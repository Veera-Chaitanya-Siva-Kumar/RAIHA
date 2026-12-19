"use client";

import React, { useCallback, useMemo, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  ArrowRight,
  Calendar,
  ChevronLeft,
  ChevronRight,
  Clock,
  FileText,
  Folder,
  FolderKanban,
  LayoutGrid,
  List,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  Trash2,
} from "lucide-react";
import { CosmicBackdrop } from "@/components/brand/CosmicBackdrop";
import { CosmicPageHero } from "@/components/brand/CosmicPageHero";
import { ProjectWorkspacePanel } from "@/components/projects/ProjectWorkspacePanel";
import { StatusPill } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { CosmicTabs } from "@/components/ui/CosmicTabs";
import { Dropdown, type DropdownOption } from "@/components/ui/Dropdown";
import { EmptyState } from "@/components/ui/EmptyState";
import { GitHubMarkIcon } from "@/components/ui/GitHubMarkIcon";
import { Modal } from "@/components/ui/Modal";
import { Skeleton } from "@/components/ui/Skeleton";
import { useApp } from "@/context/AppContext";
import { ApiError } from "@/lib/api/client";
import type { CosmicArtworkVariant } from "@/lib/theme/cosmicAssets";
import type { ProjectItem } from "@/types";
import { formatRelativeTime } from "@/utils/format";

const CARD_COSMIC_ACCENTS: CosmicArtworkVariant[] = [
  "planetary-horizon",
  "saturn-rings",
  "spiral-galaxy",
];

const PAGE_SIZE = 9;

const SORT_OPTIONS: DropdownOption[] = [
  { label: "Sort: Recently Updated", value: "updated_desc" },
  { label: "Sort: Newest Created", value: "created_desc" },
  { label: "Sort: Name (A–Z)", value: "name_asc" },
];

export function ProjectsView() {
  const {
    projects,
    documents,
    isLoadingProjects,
    projectsError,
    refreshProjects,
    createProject,
    updateProject,
    deleteProject,
    addToast,
  } = useApp();

  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(() => {
    if (typeof window !== "undefined") {
      return new URLSearchParams(window.location.search).get("project");
    }
    return null;
  });

  const selectProject = useCallback((id: string | null) => {
    setSelectedProjectId(id);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      if (id) {
        url.searchParams.set("project", id);
      } else {
        url.searchParams.delete("project");
        url.searchParams.delete("tab");
        url.searchParams.delete("conversation");
      }
      window.history.replaceState({}, "", `${url.pathname}${url.search}`);
    }
  }, []);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [sortBy, setSortBy] = useState<string>("updated_desc");
  const [viewMode, setViewMode] = useState<"grid" | "list">("grid");
  const [page, setPage] = useState<number>(1);

  const [createOpen, setCreateOpen] = useState(false);
  const [editingProject, setEditingProject] = useState<ProjectItem | null>(null);
  const [deletingProject, setDeletingProject] = useState<ProjectItem | null>(null);

  const [nameInput, setNameInput] = useState("");
  const [descInput, setDescInput] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const docCountByProject = useMemo(() => {
    const counts = new Map<string, number>();
    for (const p of projects) {
      counts.set(p.id, p.documentCount ?? 0);
    }
    // Live reconcile with documents loaded in context for immediate UI responsiveness
    const contextCounts = new Map<string, number>();
    for (const doc of documents) {
      if (doc.projectId) {
        contextCounts.set(doc.projectId, (contextCounts.get(doc.projectId) ?? 0) + 1);
      }
    }
    if (documents.length > 0) {
      for (const p of projects) {
        counts.set(p.id, contextCounts.get(p.id) ?? 0);
      }
    }
    return counts;
  }, [projects, documents]);

  const dashboardMetrics = useMemo(() => {
    let activeCount = 0;
    let totalDocs = 0;
    let latestProject: ProjectItem | null = null;
    for (const p of projects) {
      if ((p.status || "active").toLowerCase() === "active") {
        activeCount += 1;
      }
      totalDocs += docCountByProject.get(p.id) ?? 0;
      if (
        !latestProject ||
        Date.parse(p.updatedAt) > Date.parse(latestProject.updatedAt)
      ) {
        latestProject = p;
      }
    }
    return {
      total: projects.length,
      active: activeCount,
      totalDocs,
      latestProject,
    };
  }, [projects, docCountByProject]);

  const filteredAndSortedProjects = useMemo(() => {
    const q = search.trim().toLowerCase();
    const list = projects.filter((p) => {
      const count = docCountByProject.get(p.id) ?? 0;
      if (statusFilter === "active" && (p.status || "active").toLowerCase() !== "active") {
        return false;
      }
      if (statusFilter === "with_docs" && count === 0) return false;
      if (statusFilter === "empty" && count > 0) return false;
      if (!q) return true;
      return (
        p.name.toLowerCase().includes(q) ||
        (p.description ?? "").toLowerCase().includes(q)
      );
    });

    list.sort((a, b) => {
      if (sortBy === "name_asc") {
        return a.name.localeCompare(b.name);
      }
      if (sortBy === "created_desc") {
        return Date.parse(b.createdAt) - Date.parse(a.createdAt);
      }
      return Date.parse(b.updatedAt) - Date.parse(a.updatedAt);
    });
    return list;
  }, [projects, docCountByProject, search, statusFilter, sortBy]);

  const totalPages = Math.max(
    1,
    Math.ceil(filteredAndSortedProjects.length / PAGE_SIZE)
  );
  const safePage = Math.min(page, totalPages);
  const paginatedProjects = useMemo(() => {
    const start = (safePage - 1) * PAGE_SIZE;
    return filteredAndSortedProjects.slice(start, start + PAGE_SIZE);
  }, [filteredAndSortedProjects, safePage]);

  const selectedProject = useMemo(
    () =>
      selectedProjectId
        ? projects.find((p) => p.id === selectedProjectId) ?? null
        : null,
    [projects, selectedProjectId]
  );

  function openCreateModal() {
    setNameInput("");
    setDescInput("");
    setFormError(null);
    setCreateOpen(true);
  }

  function openEditModal(project: ProjectItem) {
    setNameInput(project.name);
    setDescInput(project.description ?? "");
    setFormError(null);
    setEditingProject(project);
  }

  async function handleCreateSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!nameInput.trim() || submitting) return;
    setFormError(null);
    setSubmitting(true);
    try {
      const created = await createProject({
        name: nameInput.trim(),
        description: descInput.trim() || null,
      });
      addToast({
        title: `Created project "${created.name}"`,
        variant: "success",
      });
      setCreateOpen(false);
    } catch (err) {
      setFormError(
        err instanceof ApiError ? err.message : "Failed to create project."
      );
    } finally {
      setSubmitting(false);
    }
  }

  async function handleEditSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!editingProject || !nameInput.trim() || submitting) return;
    setFormError(null);
    setSubmitting(true);
    try {
      const updated = await updateProject(editingProject.id, {
        name: nameInput.trim(),
        description: descInput.trim() || null,
      });
      addToast({
        title: `Updated project "${updated.name}"`,
        variant: "success",
      });
      setEditingProject(null);
    } catch (err) {
      setFormError(
        err instanceof ApiError ? err.message : "Failed to update project."
      );
    } finally {
      setSubmitting(false);
    }
  }

  async function handleDeleteConfirm() {
    if (!deletingProject || submitting) return;
    setSubmitting(true);
    try {
      const deletedId = deletingProject.id;
      const deletedName = deletingProject.name;
      await deleteProject(deletedId);
      addToast({
        title: `Deleted project "${deletedName}"`,
        description: "Associated documents remain safely preserved.",
        variant: "default",
      });
      setDeletingProject(null);
      if (selectedProjectId === deletedId) {
        selectProject(null);
      }
    } catch (err) {
      addToast({
        title: "Failed to delete project",
        description:
          err instanceof ApiError ? err.message : "Unexpected error occurred.",
        variant: "error",
      });
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="space-y-6">
      {selectedProject ? (
        <ProjectWorkspacePanel
          key={selectedProject.id}
          project={selectedProject}
          onBack={() => selectProject(null)}
          onEditProject={openEditModal}
          onDeleteProject={setDeletingProject}
        />
      ) : (
        <>
          {/* Planetary Horizon Hero */}
          <CosmicPageHero
            title="Projects"
            description="Organize knowledge, documents, and AI workflows by project workspace with scoped RAG and persistent Project AI Chat."
            artwork="planetary-horizon"
            eyebrow={
              <>
                <span>Scoped Workspaces</span>
                <span>•</span>
                <span>Project-Isolated RAG</span>
              </>
            }
            actions={
              <>
                <Link href="/github-analysis">
                  <Button variant="secondary" size="sm">
                    <GitHubMarkIcon className="h-3.5 w-3.5" />
                    Import GitHub
                  </Button>
                </Link>
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => void refreshProjects()}
                  disabled={isLoadingProjects}
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${isLoadingProjects ? "animate-spin" : ""}`}
                  />
                  Refresh
                </Button>
                <Button variant="primary" size="sm" onClick={openCreateModal}>
                  <Plus className="h-4 w-4" />
                  <span>New Project</span>
                </Button>
              </>
            }
          />

          {/* Dashboard Metrics Strip */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
            <Card variant="interactive" className="p-4">
              <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                <span>Total Projects</span>
                <FolderKanban className="h-3.5 w-3.5" />
              </div>
              <div className="mt-2.5 text-[24px] font-semibold tabular-nums text-[var(--text-strong)]">
                {dashboardMetrics.total}
              </div>
              <div className="mt-1 text-[11.5px] text-[var(--text-muted)]">
                PostgreSQL workspaces
              </div>
            </Card>

            <Card variant="interactive" className="p-4">
              <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                <span>Active Projects</span>
                <Folder className="h-3.5 w-3.5" />
              </div>
              <div className="mt-2.5 text-[24px] font-semibold tabular-nums text-[#10B981]">
                {dashboardMetrics.active}
              </div>
              <div className="mt-1 text-[11.5px] text-[var(--text-muted)]">
                Ready for document indexing
              </div>
            </Card>

            <Card variant="interactive" className="p-4">
              <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                <span>Assigned Documents</span>
                <FileText className="h-3.5 w-3.5" />
              </div>
              <div className="mt-2.5 text-[24px] font-semibold tabular-nums text-[var(--text-strong)]">
                {dashboardMetrics.totalDocs}
              </div>
              <div className="mt-1 text-[11.5px] text-[var(--text-muted)]">
                Linked across all projects
              </div>
            </Card>

            <Card variant="interactive" className="p-4">
              <div className="flex items-center justify-between text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                <span>Recently Updated</span>
                <Clock className="h-3.5 w-3.5" />
              </div>
              <div className="mt-2.5 text-[14px] font-semibold text-[var(--text-strong)] truncate">
                {dashboardMetrics.latestProject
                  ? dashboardMetrics.latestProject.name
                  : "—"}
              </div>
              <div className="mt-1.5 text-[11.5px] text-[var(--text-muted)]">
                {dashboardMetrics.latestProject
                  ? `Updated ${formatRelativeTime(dashboardMetrics.latestProject.updatedAt)}`
                  : "No projects updated yet"}
              </div>
            </Card>
          </div>

          {/* Search, Filter Tabs & Sort Toolbar */}
          <CosmicTabs
            ariaLabel="Project Workspace Filter"
            value={statusFilter}
            onChange={(val) => {
              setStatusFilter(val);
              setPage(1);
            }}
            items={[
              { id: "all", label: "All Projects", badge: projects.length },
              { id: "active", label: "Active", badge: dashboardMetrics.active },
              {
                id: "with_docs",
                label: "With Documents",
                badge: projects.filter((p) => (docCountByProject.get(p.id) ?? 0) > 0).length,
              },
              {
                id: "empty",
                label: "Empty",
                badge: projects.filter((p) => (docCountByProject.get(p.id) ?? 0) === 0).length,
              },
            ]}
            rightSlot={
              <div className="flex flex-wrap items-center gap-2">
                <div className="relative min-w-[200px] sm:w-56">
                  <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
                  <input
                    type="text"
                    value={search}
                    onChange={(e) => {
                      setSearch(e.target.value);
                      setPage(1);
                    }}
                    placeholder="Search projects..."
                    aria-label="Search projects"
                    className="h-8 w-full rounded-[10px] border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] pl-8 pr-3 text-xs text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--cosmic-rim-active)] focus:outline-none"
                  />
                </div>
                <Dropdown
                  size="sm"
                  options={SORT_OPTIONS}
                  value={sortBy}
                  onChange={(val) => {
                    setSortBy(val);
                    setPage(1);
                  }}
                  className="w-44"
                />
                <div className="inline-flex items-center rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)] p-0.5">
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
                  <button
                    type="button"
                    aria-label="List view"
                    onClick={() => setViewMode("list")}
                    className={`rounded-md p-1.5 transition-colors cursor-pointer ${
                      viewMode === "list"
                        ? "bg-[var(--bg-surface)] text-[var(--text-strong)]"
                        : "text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    <List className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            }
          />

          {/* Error banner */}
          {projectsError && (
            <div className="flex items-center justify-between gap-3 rounded-xl border border-[#EF4444]/35 bg-[#EF4444]/10 px-4 py-3 text-xs text-[#EF4444]">
              <span className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0" />
                {projectsError}
              </span>
              <Button
                size="sm"
                variant="secondary"
                onClick={() => void refreshProjects()}
              >
                Retry
              </Button>
            </div>
          )}

          {/* Loading skeletons */}
          {isLoadingProjects && projects.length === 0 ? (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
              <Skeleton className="h-44 w-full rounded-xl" />
              <Skeleton className="h-44 w-full rounded-xl" />
              <Skeleton className="h-44 w-full rounded-xl" />
            </div>
          ) : paginatedProjects.length === 0 ? (
            <EmptyState
              icon={<Folder className="h-5 w-5" />}
              title={
                projects.length === 0
                  ? "No projects created yet"
                  : "No projects match your filters"
              }
              description={
                projects.length === 0
                  ? "Create your first project to organize uploaded documents and run project-scoped AI Chat."
                  : "Try adjusting your search query or filter selection."
              }
              action={
                projects.length === 0 ? (
                  <Button variant="primary" onClick={openCreateModal}>
                    <Plus className="h-4 w-4" />
                    <span>Create Project</span>
                  </Button>
                ) : (
                  <Button
                    variant="secondary"
                    onClick={() => {
                      setSearch("");
                      setStatusFilter("all");
                      setPage(1);
                    }}
                  >
                    Reset Filters
                  </Button>
                )
              }
            />
          ) : (
            <div className="space-y-4">
              {viewMode === "grid" ? (
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
                  {paginatedProjects.map((project, idx) => {
                    const docCount = docCountByProject.get(project.id) ?? 0;
                    const accent = CARD_COSMIC_ACCENTS[idx % CARD_COSMIC_ACCENTS.length];
                    return (
                      <Card
                        key={project.id}
                        variant="interactive"
                        className="relative flex flex-col justify-between overflow-hidden p-5"
                      >
                        <CosmicBackdrop variant={accent} placement="corner" withFlares={false} />
                        <div className="relative z-10">
                          <div className="flex items-start justify-between gap-3">
                            <div className="flex items-center gap-3 min-w-0">
                              <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--bg-surface)]">
                                <Folder className="h-4 w-4 text-[var(--text-strong)]" />
                              </div>
                              <div className="min-w-0">
                                <button
                                  type="button"
                                  onClick={() => selectProject(project.id)}
                                  className="truncate text-[15px] font-semibold text-[var(--text-strong)] hover:underline text-left block max-w-full cursor-pointer"
                                >
                                  {project.name}
                                </button>
                                <div className="flex items-center gap-2 mt-0.5">
                                  <StatusPill
                                    dot
                                    tone="success"
                                    label={project.status || "Active"}
                                    className="capitalize text-[10px] py-0"
                                  />
                                  <span className="text-[11px] text-[var(--text-muted)]">
                                    Updated {formatRelativeTime(project.updatedAt)}
                                  </span>
                                </div>
                              </div>
                            </div>

                            <div className="flex items-center gap-1 shrink-0">
                              <button
                                type="button"
                                onClick={() => openEditModal(project)}
                                title="Edit project"
                                aria-label={`Edit ${project.name}`}
                                className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-surface)] hover:text-[var(--text-primary)] cursor-pointer"
                              >
                                <Pencil className="h-3.5 w-3.5" />
                              </button>
                              <button
                                type="button"
                                onClick={() => setDeletingProject(project)}
                                title="Delete project"
                                aria-label={`Delete ${project.name}`}
                                className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--text-muted)] transition-colors hover:bg-[#EF4444]/10 hover:text-[#EF4444] cursor-pointer"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          </div>

                          <p className="mt-3 text-[12.5px] leading-relaxed text-[var(--text-muted)] line-clamp-2 min-h-[2.4rem]">
                            {project.description || "No description provided."}
                          </p>
                        </div>

                        <div className="relative z-10 mt-4 pt-3.5 border-t border-[var(--border-divider)] flex items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2.5 text-[11.5px] text-[var(--text-body)] tabular-nums">
                            <span className="inline-flex items-center gap-1.5">
                              <FileText className="h-3.5 w-3.5 text-[var(--text-muted)]" />
                              {docCount} doc{docCount === 1 ? "" : "s"}
                            </span>
                            <span className="inline-flex items-center gap-1 text-[var(--text-muted)]">
                              <Calendar className="h-3 w-3" />
                              {project.createdAt.slice(0, 10)}
                            </span>
                          </div>

                          <Button
                            variant="secondary"
                            size="sm"
                            onClick={() => selectProject(project.id)}
                          >
                            <span>Open</span>
                            <ArrowRight className="h-3.5 w-3.5" />
                          </Button>
                        </div>
                      </Card>
                    );
                  })}
                </div>
              ) : (
                <Card variant="glass" className="overflow-hidden p-0">
                  <div className="overflow-x-auto">
                    <table className="w-full text-left border-collapse text-[12.5px]">
                      <thead>
                        <tr className="border-b border-[var(--border-divider)] bg-[var(--bg-recessed)] text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                          <th className="py-2.5 px-4">Project</th>
                          <th className="py-2.5 px-3">Status</th>
                          <th className="py-2.5 px-3">Documents</th>
                          <th className="py-2.5 px-3">Updated</th>
                          <th className="py-2.5 px-4 text-right">Actions</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--border-divider)]">
                        {paginatedProjects.map((project) => {
                          const docCount = docCountByProject.get(project.id) ?? 0;
                          return (
                            <tr
                              key={project.id}
                              className="transition-colors hover:bg-[var(--bg-hover)]/65"
                            >
                              <td className="py-3 px-4">
                                <button
                                  type="button"
                                  onClick={() => selectProject(project.id)}
                                  className="font-semibold text-[var(--text-strong)] hover:underline text-left cursor-pointer"
                                >
                                  {project.name}
                                </button>
                                <p className="text-[11px] text-[var(--text-muted)] truncate max-w-md">
                                  {project.description || "No description provided."}
                                </p>
                              </td>
                              <td className="py-3 px-3">
                                <StatusPill dot tone="success" label={project.status || "Active"} className="capitalize" />
                              </td>
                              <td className="py-3 px-3 font-mono tabular-nums text-[var(--text-primary)]">
                                {docCount}
                              </td>
                              <td className="py-3 px-3 text-[var(--text-muted)]">
                                {formatRelativeTime(project.updatedAt)}
                              </td>
                              <td className="py-3 px-4 text-right whitespace-nowrap">
                                <div className="inline-flex items-center gap-1.5">
                                  <Button
                                    variant="secondary"
                                    size="sm"
                                    onClick={() => selectProject(project.id)}
                                  >
                                    Open Workspace
                                  </Button>
                                  <Button
                                    variant="ghost"
                                    size="sm"
                                    onClick={() => openEditModal(project)}
                                    aria-label={`Edit ${project.name}`}
                                  >
                                    <Pencil className="h-3.5 w-3.5" />
                                  </Button>
                                  <Button
                                    variant="ghost"
                                    size="sm"
                                    onClick={() => setDeletingProject(project)}
                                    aria-label={`Delete ${project.name}`}
                                  >
                                    <Trash2 className="h-3.5 w-3.5 text-[#EF4444]" />
                                  </Button>
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </Card>
              )}

              {totalPages > 1 && (
                <div className="flex flex-wrap items-center justify-between gap-3 pt-1 text-[12px] text-[var(--text-muted)]">
                  <div>
                    Showing{" "}
                    <span className="text-[var(--text-primary)]">
                      {(safePage - 1) * PAGE_SIZE + 1}
                    </span>
                    –
                    <span className="text-[var(--text-primary)]">
                      {Math.min(safePage * PAGE_SIZE, filteredAndSortedProjects.length)}
                    </span>{" "}
                    of{" "}
                    <span className="text-[var(--text-primary)]">
                      {filteredAndSortedProjects.length}
                    </span>{" "}
                    projects
                  </div>
                  <div className="flex items-center gap-2">
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => setPage((p) => Math.max(1, p - 1))}
                      disabled={safePage <= 1}
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                      Previous
                    </Button>
                    <span className="font-mono text-[11px]">
                      Page {safePage} / {totalPages}
                    </span>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                      disabled={safePage >= totalPages}
                    >
                      Next
                      <ChevronRight className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
              )}
            </div>
          )}
        </>
      )}

      {/* Create Project Modal */}
      <Modal
        open={createOpen}
        onClose={() => !submitting && setCreateOpen(false)}
        title="New Project"
        subtitle="Create a PostgreSQL-backed project workspace for organizing documents."
      >
        <form onSubmit={(e) => void handleCreateSubmit(e)} className="space-y-4">
          {formError && (
            <div className="flex items-start gap-2 rounded-lg border border-[#EF4444]/35 bg-[#EF4444]/10 px-3 py-2 text-xs text-[#EF4444]">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{formError}</span>
            </div>
          )}
          <div>
            <label
              htmlFor="create-project-name"
              className="block text-[11.5px] font-medium text-[var(--text-body)] mb-1.5"
            >
              Project Name
            </label>
            <input
              id="create-project-name"
              type="text"
              required
              maxLength={150}
              value={nameInput}
              onChange={(e) => setNameInput(e.target.value)}
              placeholder="e.g. Enterprise Knowledge Core"
              className="h-10 w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-recessed)] px-3 text-[13px] text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--border-active)] focus:outline-none"
            />
          </div>
          <div>
            <label
              htmlFor="create-project-desc"
              className="block text-[11.5px] font-medium text-[var(--text-body)] mb-1.5"
            >
              Description (optional)
            </label>
            <textarea
              id="create-project-desc"
              rows={3}
              maxLength={2000}
              value={descInput}
              onChange={(e) => setDescInput(e.target.value)}
              placeholder="Brief overview of documents and scope..."
              className="w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-recessed)] p-3 text-[13px] text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--border-active)] focus:outline-none resize-none"
            />
          </div>
          <div className="flex items-center justify-end gap-2.5 pt-1">
            <Button
              type="button"
              variant="secondary"
              disabled={submitting}
              onClick={() => setCreateOpen(false)}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              variant="primary"
              disabled={!nameInput.trim() || submitting}
            >
              {submitting ? "Creating..." : "Create Project"}
            </Button>
          </div>
        </form>
      </Modal>

      {/* Edit Project Modal */}
      <Modal
        open={editingProject !== null}
        onClose={() => !submitting && setEditingProject(null)}
        title="Edit Project"
        subtitle="Update project metadata stored in PostgreSQL."
      >
        <form onSubmit={(e) => void handleEditSubmit(e)} className="space-y-4">
          {formError && (
            <div className="flex items-start gap-2 rounded-lg border border-[#EF4444]/35 bg-[#EF4444]/10 px-3 py-2 text-xs text-[#EF4444]">
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>{formError}</span>
            </div>
          )}
          <div>
            <label
              htmlFor="edit-project-name"
              className="block text-[11.5px] font-medium text-[var(--text-body)] mb-1.5"
            >
              Project Name
            </label>
            <input
              id="edit-project-name"
              type="text"
              required
              maxLength={150}
              value={nameInput}
              onChange={(e) => setNameInput(e.target.value)}
              className="h-10 w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-recessed)] px-3 text-[13px] text-[var(--text-primary)] focus:border-[var(--border-active)] focus:outline-none"
            />
          </div>
          <div>
            <label
              htmlFor="edit-project-desc"
              className="block text-[11.5px] font-medium text-[var(--text-body)] mb-1.5"
            >
              Description
            </label>
            <textarea
              id="edit-project-desc"
              rows={3}
              maxLength={2000}
              value={descInput}
              onChange={(e) => setDescInput(e.target.value)}
              className="w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-recessed)] p-3 text-[13px] text-[var(--text-primary)] focus:border-[var(--border-active)] focus:outline-none resize-none"
            />
          </div>
          <div className="flex items-center justify-end gap-2.5 pt-1">
            <Button
              type="button"
              variant="secondary"
              disabled={submitting}
              onClick={() => setEditingProject(null)}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              variant="primary"
              disabled={!nameInput.trim() || submitting}
            >
              {submitting ? "Saving..." : "Save Changes"}
            </Button>
          </div>
        </form>
      </Modal>

      {/* Delete Project Modal */}
      <Modal
        open={deletingProject !== null}
        onClose={() => !submitting && setDeletingProject(null)}
        title="Delete Project"
        subtitle="Confirm project removal."
      >
        <div className="space-y-4">
          <p className="text-[13px] text-[var(--text-body)]">
            Are you sure you want to delete{" "}
            <span className="font-semibold text-[var(--text-primary)]">
              {deletingProject?.name}
            </span>
            ? Associated documents will be cleanly unlinked and remain intact in Documents and
            Knowledge Base.
          </p>
          <div className="flex items-center justify-end gap-2.5 pt-2">
            <Button
              variant="secondary"
              disabled={submitting}
              onClick={() => setDeletingProject(null)}
            >
              Cancel
            </Button>
            <Button
              variant="danger"
              disabled={submitting}
              onClick={() => void handleDeleteConfirm()}
            >
              {submitting ? "Deleting..." : "Delete Project"}
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
}
