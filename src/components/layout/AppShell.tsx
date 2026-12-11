"use client";

import React, { useEffect, useMemo, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import {
  ArrowRight,
  FileText,
  Folder,
  MessageSquareText,
  Search,
  Sparkles,
} from "lucide-react";
import { Header } from "@/components/layout/Header";
import { Sidebar } from "@/components/layout/Sidebar";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import { Skeleton } from "@/components/ui/Skeleton";
import { ToastContainer } from "@/components/ui/Toast";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
import { SIDEBAR_NAV_ITEMS } from "@/data/navigation";
import { ApiError } from "@/lib/api/client";

const PUBLIC_AUTH_ROUTES = ["/login", "/register"];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { isAuthenticated, isInitializing } = useAuth();
  const {
    documents,
    projects,
    conversations,
    setActiveConversationId,
    createConversation,
    createProject,
    globalSearchOpen,
    setGlobalSearchOpen,
    isNewTaskModalOpen,
    setIsNewTaskModalOpen,
    toasts,
    addToast,
    dismissToast,
  } = useApp();

  const [query, setQuery] = useState("");
  const [projectName, setProjectName] = useState("");
  const [projectDescription, setProjectDescription] = useState("");
  const [creatingProject, setCreatingProject] = useState(false);
  const [projectFormError, setProjectFormError] = useState<string | null>(null);

  const isPublicRoute = PUBLIC_AUTH_ROUTES.includes(pathname);

  useEffect(() => {
    if (!isPublicRoute && !isInitializing && !isAuthenticated) {
      const nextParam =
        pathname && pathname !== "/"
          ? `?next=${encodeURIComponent(pathname)}`
          : "";
      router.replace(`/login${nextParam}`);
    }
  }, [isAuthenticated, isInitializing, isPublicRoute, pathname, router]);

  useEffect(() => {
    if (isPublicRoute || !isAuthenticated) return;
    function onKeyDown(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setGlobalSearchOpen(true);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isAuthenticated, isPublicRoute, setGlobalSearchOpen]);

  const trimmed = query.trim().toLowerCase();

  const matchedDocs = useMemo(() => {
    if (!trimmed) return documents.slice(0, 4);
    return documents
      .filter(
        (d) =>
          d.name.toLowerCase().includes(trimmed) ||
          d.project.toLowerCase().includes(trimmed) ||
          d.type.toLowerCase().includes(trimmed)
      )
      .slice(0, 5);
  }, [documents, trimmed]);

  const matchedProjects = useMemo(() => {
    if (!trimmed) return projects.slice(0, 3);
    return projects
      .filter((p) => p.name.toLowerCase().includes(trimmed))
      .slice(0, 4);
  }, [projects, trimmed]);

  const matchedChats = useMemo(() => {
    if (!trimmed) return conversations.slice(0, 3);
    return conversations
      .filter((c) => c.title.toLowerCase().includes(trimmed))
      .slice(0, 4);
  }, [conversations, trimmed]);

  const matchedRoutes = useMemo(() => {
    if (!trimmed) return [];
    return SIDEBAR_NAV_ITEMS.filter((n) =>
      n.label.toLowerCase().includes(trimmed)
    );
  }, [trimmed]);

  function handleAskRaihaFromSearch() {
    if (!query.trim()) return;
    createConversation(query.trim());
    setGlobalSearchOpen(false);
    setQuery("");
    router.push("/ai-chat");
  }

  async function handleCreateProject(e: React.FormEvent) {
    e.preventDefault();
    if (!projectName.trim() || creatingProject) return;
    setProjectFormError(null);
    setCreatingProject(true);
    try {
      const created = await createProject({
        name: projectName.trim(),
        description: projectDescription.trim() || null,
      });
      addToast({
        title: "Project created",
        description: `"${created.name}" saved to PostgreSQL.`,
        variant: "success",
      });
      setProjectName("");
      setProjectDescription("");
      setIsNewTaskModalOpen(false);
    } catch (err) {
      setProjectFormError(
        err instanceof ApiError ? err.message : "Failed to create project."
      );
    } finally {
      setCreatingProject(false);
    }
  }

  if (isPublicRoute) {
    return (
      <>
        {children}
        <ToastContainer toasts={toasts} onDismiss={dismissToast} />
      </>
    );
  }

  if (isInitializing || !isAuthenticated) {
    return (
      <>
        <div className="flex min-h-screen w-full items-center justify-center bg-[#080A0C] p-6">
          <div className="w-full max-w-md space-y-4">
            <Skeleton className="h-8 w-44" />
            <Skeleton className="h-32 w-full" />
          </div>
        </div>
        {/* Keep route segments in the render tree so Next.js instant-navigation validation runs cleanly */}
        <div className="hidden" aria-hidden="true">
          {children}
        </div>
        <ToastContainer toasts={toasts} onDismiss={dismissToast} />
      </>
    );
  }

  return (
    <div className="flex min-h-screen w-full bg-[#080A0C] text-[#F5F5F5]">
      <Sidebar />

      <div className="flex min-w-0 flex-1 flex-col">
        <Header />
        <main className="flex-1 px-4 py-5 sm:px-7 sm:py-6">{children}</main>
      </div>

      {/* Global Search / Ask RAIHA Command Modal */}
      <Modal
        open={globalSearchOpen}
        onClose={() => setGlobalSearchOpen(false)}
        title="Search & Ask RAIHA"
        subtitle="Jump to documents, projects, routes, or start an AI chat query."
        maxWidthClass="max-w-xl"
      >
        <div className="space-y-4">
          <div className="flex items-center gap-2.5 rounded-[10px] border border-[#252A30] bg-[#15191D] px-3.5 py-2.5">
            <Search className="h-4 w-4 text-[#858D96]" />
            <input
              type="text"
              autoFocus
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && query.trim()) {
                  handleAskRaihaFromSearch();
                }
              }}
              placeholder="Search documents, projects, or ask RAIHA..."
              className="w-full bg-transparent text-sm text-[#F5F5F5] placeholder-[#858D96] focus:outline-none"
            />
          </div>

          {query.trim() && (
            <button
              type="button"
              onClick={handleAskRaihaFromSearch}
              className="flex w-full items-center justify-between rounded-[10px] border border-[#252A30] bg-[#15191D] px-3.5 py-2.5 text-left transition-colors hover:border-[#D8DDE2] cursor-pointer"
            >
              <span className="flex items-center gap-2.5 text-xs font-medium text-[#F5F5F5]">
                <Sparkles className="h-4 w-4 text-[#FFFFFF]" />
                Ask RAIHA: &ldquo;{query.trim()}&rdquo;
              </span>
              <ArrowRight className="h-3.5 w-3.5 text-[#858D96]" />
            </button>
          )}

          {matchedRoutes.length > 0 && (
            <div>
              <p className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-[#858D96]">
                Pages
              </p>
              <div className="space-y-1">
                {matchedRoutes.map((route) => (
                  <button
                    key={route.id}
                    type="button"
                    onClick={() => {
                      setGlobalSearchOpen(false);
                      setQuery("");
                      router.push(route.href);
                    }}
                    className="flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-xs text-[#D8DDE2] hover:bg-[#15191D] cursor-pointer"
                  >
                    <span>{route.label}</span>
                    <ArrowRight className="h-3.5 w-3.5 text-[#858D96]" />
                  </button>
                ))}
              </div>
            </div>
          )}

          <div>
            <p className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-[#858D96]">
              Documents
            </p>
            <div className="space-y-1">
              {matchedDocs.length === 0 ? (
                <p className="px-2 py-2 text-xs text-[#858D96]">
                  No matching documents found.
                </p>
              ) : (
                matchedDocs.map((doc) => (
                  <button
                    key={doc.id}
                    type="button"
                    onClick={() => {
                      setGlobalSearchOpen(false);
                      setQuery("");
                      router.push(`/documents?q=${encodeURIComponent(doc.name)}`);
                    }}
                    className="flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-xs hover:bg-[#15191D] cursor-pointer"
                  >
                    <span className="flex items-center gap-2.5 text-[#F5F5F5]">
                      <FileText className="h-3.5 w-3.5 text-[#858D96]" />
                      {doc.name}
                    </span>
                    <span className="text-[11px] text-[#858D96]">
                      {doc.project} • {doc.sizeLabel}
                    </span>
                  </button>
                ))
              )}
            </div>
          </div>

          <div>
            <p className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-[#858D96]">
              Projects
            </p>
            <div className="space-y-1">
              {matchedProjects.length === 0 ? (
                <p className="px-2 py-2 text-xs text-[#858D96]">
                  No matching projects found.
                </p>
              ) : (
                matchedProjects.map((proj) => (
                  <button
                    key={proj.id}
                    type="button"
                    onClick={() => {
                      setGlobalSearchOpen(false);
                      setQuery("");
                      router.push(`/documents?project_id=${proj.id}`);
                    }}
                    className="flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-xs hover:bg-[#15191D] cursor-pointer"
                  >
                    <span className="flex items-center gap-2.5 text-[#F5F5F5]">
                      <Folder className="h-3.5 w-3.5 text-[#858D96]" />
                      {proj.name}
                    </span>
                    <ArrowRight className="h-3.5 w-3.5 text-[#858D96]" />
                  </button>
                ))
              )}
            </div>
          </div>

          <div>
            <p className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-[#858D96]">
              Recent Chats (Preview)
            </p>
            <div className="space-y-1">
              {matchedChats.map((chat) => (
                <button
                  key={chat.id}
                  type="button"
                  onClick={() => {
                    setActiveConversationId(chat.id);
                    setGlobalSearchOpen(false);
                    setQuery("");
                    router.push("/ai-chat");
                  }}
                  className="flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-xs hover:bg-[#15191D] cursor-pointer"
                >
                  <span className="flex items-center gap-2.5 text-[#F5F5F5]">
                    <MessageSquareText className="h-3.5 w-3.5 text-[#858D96]" />
                    {chat.title}
                  </span>
                  <span className="text-[11px] text-[#858D96]">
                    {chat.lastActivity}
                  </span>
                </button>
              ))}
            </div>
          </div>
        </div>
      </Modal>

      {/* Quick Create Project Modal (backed by POST /api/v1/projects) */}
      <Modal
        open={isNewTaskModalOpen}
        onClose={() => {
          setIsNewTaskModalOpen(false);
          setProjectFormError(null);
        }}
        title="Create New Project"
        subtitle="Organize enterprise documents and workflows in PostgreSQL."
      >
        <form onSubmit={handleCreateProject} className="space-y-4">
          {projectFormError && (
            <div className="rounded-lg border border-[#EF4444]/35 bg-[#EF4444]/10 px-3 py-2 text-xs text-[#EF4444]">
              {projectFormError}
            </div>
          )}

          <div>
            <label className="mb-1.5 block text-xs font-medium text-[#B7BDC4]">
              Project Name
            </label>
            <input
              type="text"
              required
              maxLength={150}
              value={projectName}
              onChange={(e) => setProjectName(e.target.value)}
              placeholder="e.g., RAIHA Core Architecture"
              className="h-10 w-full rounded-[10px] border border-[#252A30] bg-[#15191D] px-3.5 text-sm text-[#F5F5F5] placeholder-[#858D96] focus:border-[#D8DDE2] focus:outline-none"
            />
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-[#B7BDC4]">
              Description (Optional)
            </label>
            <textarea
              rows={3}
              maxLength={2000}
              value={projectDescription}
              onChange={(e) => setProjectDescription(e.target.value)}
              placeholder="Scope, key repositories, or knowledge domain..."
              className="w-full rounded-[10px] border border-[#252A30] bg-[#15191D] p-3 text-sm text-[#F5F5F5] placeholder-[#858D96] focus:border-[#D8DDE2] focus:outline-none"
            />
          </div>

          <div className="flex items-center justify-end gap-2.5 pt-2">
            <Button
              type="button"
              variant="secondary"
              onClick={() => setIsNewTaskModalOpen(false)}
            >
              Cancel
            </Button>
            <Button type="submit" variant="primary" disabled={creatingProject}>
              {creatingProject ? "Creating..." : "Create Project"}
            </Button>
          </div>
        </form>
      </Modal>

      <ToastContainer toasts={toasts} onDismiss={dismissToast} />
    </div>
  );
}
