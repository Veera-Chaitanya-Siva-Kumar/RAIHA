"use client";

import React, { useMemo, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  FileText,
  Folder,
  Pencil,
  Plus,
  Search,
  Trash2,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Modal } from "@/components/ui/Modal";
import { Skeleton } from "@/components/ui/Skeleton";
import { useApp } from "@/context/AppContext";
import { ApiError } from "@/lib/api/client";
import type { ProjectItem } from "@/types";
import { formatRelativeTime } from "@/utils/format";

export default function ProjectsPage() {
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

  const [search, setSearch] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [editingProject, setEditingProject] = useState<ProjectItem | null>(null);
  const [deletingProject, setDeletingProject] = useState<ProjectItem | null>(null);

  const [nameInput, setNameInput] = useState("");
  const [descInput, setDescInput] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const docCountByProject = useMemo(() => {
    const counts = new Map<string, number>();
    for (const doc of documents) {
      if (doc.projectId) {
        counts.set(doc.projectId, (counts.get(doc.projectId) ?? 0) + 1);
      }
    }
    return counts;
  }, [documents]);

  const filteredProjects = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return projects;
    return projects.filter(
      (p) =>
        p.name.toLowerCase().includes(q) ||
        (p.description ?? "").toLowerCase().includes(q)
    );
  }, [projects, search]);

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
      await deleteProject(deletingProject.id);
      addToast({
        title: `Deleted project "${deletingProject.name}"`,
        variant: "default",
      });
      setDeletingProject(null);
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
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-[24px] sm:text-[26px] font-semibold tracking-tight text-[var(--text-primary)]">
            Projects
          </h1>
          <p className="mt-0.5 text-[13.5px] text-[var(--text-muted)]">
            Organize enterprise documents and knowledge domains in PostgreSQL.
          </p>
        </div>

        <Button variant="primary" onClick={openCreateModal} className="w-fit">
          <Plus className="h-4 w-4" />
          <span>New Project</span>
        </Button>
      </div>

      {/* Search bar */}
      <div className="relative max-w-md">
        <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--text-muted)]" />
        <input
          type="text"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search projects..."
          className="h-10 w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-card)] pl-10 pr-4 text-[13px] text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--border-active)] focus:outline-none"
        />
      </div>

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
          <Skeleton className="h-40 w-full" />
          <Skeleton className="h-40 w-full" />
          <Skeleton className="h-40 w-full" />
        </div>
      ) : filteredProjects.length === 0 ? (
        <EmptyState
          icon={<Folder className="h-5 w-5" />}
          title={
            projects.length === 0
              ? "No projects created yet"
              : "No projects match your search"
          }
          description={
            projects.length === 0
              ? "Create your first project to organize uploaded documents and upcoming Phase 3 knowledge bases."
              : "Try adjusting your search query."
          }
          action={
            projects.length === 0 ? (
              <Button variant="primary" onClick={openCreateModal}>
                <Plus className="h-4 w-4" />
                <span>Create Project</span>
              </Button>
            ) : (
              <Button variant="secondary" onClick={() => setSearch("")}>
                Clear Search
              </Button>
            )
          }
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {filteredProjects.map((project) => {
            const docCount = docCountByProject.get(project.id) ?? 0;
            return (
              <Card
                key={project.id}
                className="flex flex-col justify-between p-5 transition-colors hover:border-[var(--border-hover)]"
              >
                <div>
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex items-center gap-3 min-w-0">
                      <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full border border-[var(--border-default)] bg-[var(--bg-surface)]">
                        <Folder className="h-4 w-4 text-[var(--text-primary)]" />
                      </div>
                      <div className="min-w-0">
                        <h2 className="truncate text-[15px] font-semibold text-[var(--text-primary)]">
                          {project.name}
                        </h2>
                        <p className="text-[11px] text-[var(--text-muted)]">
                          Updated {formatRelativeTime(project.updatedAt)}
                        </p>
                      </div>
                    </div>

                    <div className="flex items-center gap-1 shrink-0">
                      <button
                        type="button"
                        onClick={() => openEditModal(project)}
                        aria-label={`Edit ${project.name}`}
                        className="rounded-lg p-1.5 text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-surface)] hover:text-[var(--text-primary)] cursor-pointer"
                      >
                        <Pencil className="h-3.5 w-3.5" />
                      </button>
                      <button
                        type="button"
                        onClick={() => setDeletingProject(project)}
                        aria-label={`Delete ${project.name}`}
                        className="rounded-lg p-1.5 text-[var(--text-muted)] transition-colors hover:bg-[#EF4444]/15 hover:text-[#EF4444] cursor-pointer"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>

                  <p className="mt-3 line-clamp-2 min-h-[36px] text-xs leading-relaxed text-[var(--text-body)]">
                    {project.description || "No description provided."}
                  </p>
                </div>

                <div className="mt-4 flex items-center justify-between border-t border-[var(--border-divider)] pt-3">
                  <span className="inline-flex items-center gap-1.5 text-xs text-[var(--text-muted)]">
                    <FileText className="h-3.5 w-3.5" />
                    <span>
                      {docCount} document{docCount === 1 ? "" : "s"}
                    </span>
                  </span>

                  <Link
                    href={`/documents?project_id=${project.id}`}
                    className="text-xs font-medium text-[var(--text-secondary)] hover:text-[var(--text-strong)] hover:underline"
                  >
                    View Documents
                  </Link>
                </div>
              </Card>
            );
          })}
        </div>
      )}

      {/* Create Project Modal */}
      <Modal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        title="New Project"
        subtitle="Create a project stored in PostgreSQL."
      >
        <form onSubmit={handleCreateSubmit} className="space-y-4">
          {formError && (
            <div className="rounded-lg border border-[#EF4444]/35 bg-[#EF4444]/10 px-3 py-2 text-xs text-[#EF4444]">
              {formError}
            </div>
          )}
          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--text-body)]">
              Project Name
            </label>
            <input
              type="text"
              required
              maxLength={150}
              value={nameInput}
              onChange={(e) => setNameInput(e.target.value)}
              placeholder="e.g., Enterprise Knowledge Core"
              className="h-10 w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 text-sm text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--border-active)] focus:outline-none"
            />
          </div>
          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--text-body)]">
              Description
            </label>
            <textarea
              rows={3}
              maxLength={2000}
              value={descInput}
              onChange={(e) => setDescInput(e.target.value)}
              placeholder="Project summary or scope..."
              className="w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-surface)] p-3 text-sm text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--border-active)] focus:outline-none"
            />
          </div>
          <div className="flex justify-end gap-2.5 pt-2">
            <Button
              type="button"
              variant="secondary"
              onClick={() => setCreateOpen(false)}
            >
              Cancel
            </Button>
            <Button type="submit" variant="primary" disabled={submitting}>
              {submitting ? "Creating..." : "Create Project"}
            </Button>
          </div>
        </form>
      </Modal>

      {/* Edit Project Modal */}
      <Modal
        open={Boolean(editingProject)}
        onClose={() => setEditingProject(null)}
        title="Edit Project"
        subtitle="Update project details in PostgreSQL."
      >
        <form onSubmit={handleEditSubmit} className="space-y-4">
          {formError && (
            <div className="rounded-lg border border-[#EF4444]/35 bg-[#EF4444]/10 px-3 py-2 text-xs text-[#EF4444]">
              {formError}
            </div>
          )}
          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--text-body)]">
              Project Name
            </label>
            <input
              type="text"
              required
              maxLength={150}
              value={nameInput}
              onChange={(e) => setNameInput(e.target.value)}
              className="h-10 w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-surface)] px-3.5 text-sm text-[var(--text-primary)] focus:border-[var(--border-active)] focus:outline-none"
            />
          </div>
          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--text-body)]">
              Description
            </label>
            <textarea
              rows={3}
              maxLength={2000}
              value={descInput}
              onChange={(e) => setDescInput(e.target.value)}
              className="w-full rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-surface)] p-3 text-sm text-[var(--text-primary)] focus:border-[var(--border-active)] focus:outline-none"
            />
          </div>
          <div className="flex justify-end gap-2.5 pt-2">
            <Button
              type="button"
              variant="secondary"
              onClick={() => setEditingProject(null)}
            >
              Cancel
            </Button>
            <Button type="submit" variant="primary" disabled={submitting}>
              {submitting ? "Saving..." : "Save Changes"}
            </Button>
          </div>
        </form>
      </Modal>

      {/* Delete Project Confirmation Modal */}
      <Modal
        open={Boolean(deletingProject)}
        onClose={() => setDeletingProject(null)}
        title="Delete Project"
        subtitle="Documents inside this project will remain stored as Unassigned."
        maxWidthClass="max-w-md"
      >
        <div className="space-y-4">
          <p className="text-xs leading-relaxed text-[var(--text-secondary)]">
            Are you sure you want to delete{" "}
            <span className="font-semibold text-[var(--text-strong)]">
              {deletingProject?.name}
            </span>
            ? This action cannot be undone.
          </p>
          <div className="flex justify-end gap-2.5">
            <Button
              variant="secondary"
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
