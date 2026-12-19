"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { FolderCode, Layers, Shield, ShieldCheck } from "lucide-react";
import { CosmicPageHero } from "@/components/brand/CosmicPageHero";
import { GitHubConnectionCard } from "@/components/github/GitHubConnectionCard";
import { GitHubDisconnectModal } from "@/components/github/GitHubDisconnectModal";
import { GitHubRepositoryDependenciesPanel } from "@/components/github/GitHubRepositoryDependenciesPanel";
import { GitHubRepositoryFileExplorer } from "@/components/github/GitHubRepositoryFileExplorer";
import { GitHubRepositorySecurityPanel } from "@/components/github/GitHubRepositorySecurityPanel";
import { GitHubRepositorySelector } from "@/components/github/GitHubRepositorySelector";
import { GitHubRepositoryTable } from "@/components/github/GitHubRepositoryTable";
import { StatusPill } from "@/components/ui/Badge";
import { CosmicTabs } from "@/components/ui/CosmicTabs";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
import { ApiError } from "@/lib/api/client";
import {
  cancelGitHubRepositorySync,
  disconnectGitHub,
  fetchGitHubConnection,
  fetchRegisteredGitHubRepositories,
  getGitHubRepositorySyncStatus,
  removeRegisteredGitHubRepository,
  startGitHubOAuth,
  triggerGitHubDependencyAnalysis,
  triggerGitHubRepositorySync,
  triggerGitHubVulnerabilityScan,
} from "@/lib/api/github";
import type {
  ApiGitHubConnection,
  ApiGitHubRepository,
  ApiGitHubRepositorySyncStatusResponse,
} from "@/lib/api/types";
import {
  filterRegisteredRepositories,
  isGitHubRepoSyncActive,
  isGitHubSyncJobActiveStatus,
  parseGitHubOAuthCallbackParams,
  parseGitHubSecurityApiError,
} from "@/lib/github/githubHelpers";

export function GitHubAnalysisView() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { isAuthenticated, isInitializing } = useAuth();
  const { addToast } = useApp();

  const [connection, setConnection] = useState<ApiGitHubConnection | null>(null);
  const [repositories, setRepositories] = useState<ApiGitHubRepository[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [refreshTick, setRefreshTick] = useState(0);
  const [isStartingOAuth, setIsStartingOAuth] = useState(false);
  const [isDisconnecting, setIsDisconnecting] = useState(false);
  const [disconnectModalOpen, setDisconnectModalOpen] = useState(false);
  const [selectorOpen, setSelectorOpen] = useState(false);
  const [removingRepoId, setRemovingRepoId] = useState<string | null>(null);
  const [selectedRepoId, setSelectedRepoId] = useState<string | null>(null);
  const [syncStatusByRepoId, setSyncStatusByRepoId] = useState<
    Record<string, ApiGitHubRepositorySyncStatusResponse>
  >({});
  const [triggeringSyncRepoIds, setTriggeringSyncRepoIds] = useState<Set<string>>(
    () => new Set()
  );
  const [triggeringDepRepoIds, setTriggeringDepRepoIds] = useState<Set<string>>(
    () => new Set()
  );
  const [triggeringScanRepoIds, setTriggeringScanRepoIds] = useState<Set<string>>(
    () => new Set()
  );
  const [cancellingSyncRepoIds, setCancellingSyncRepoIds] = useState<Set<string>>(
    () => new Set()
  );
  const [workspaceTab, setWorkspaceTab] = useState<"files" | "dependencies" | "security">(
    "files"
  );
  const [explorerRefreshTokenByRepoId, setExplorerRefreshTokenByRepoId] = useState<
    Record<string, number>
  >({});
  const [searchQuery, setSearchQuery] = useState("");
  const [visibilityFilter, setVisibilityFilter] = useState<
    "all" | "private" | "public"
  >("all");
  const handledCallbackRef = useRef<string | null>(null);
  const wasSyncActiveRef = useRef<Set<string>>(new Set());
  const isMountedRef = useRef<boolean>(true);
  const explorerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);

  useEffect(() => {
    if (isInitializing) return;
    if (!isAuthenticated) {
      let active = true;
      void Promise.resolve().then(() => {
        if (!active) return;
        setConnection(null);
        setRepositories([]);
        setIsLoading(false);
      });
      return () => {
        active = false;
      };
    }

    let cancelled = false;
    void Promise.resolve()
      .then(() => {
        if (!cancelled) setIsLoading(true);
        return Promise.all([
          fetchGitHubConnection(),
          fetchRegisteredGitHubRepositories(),
        ]);
      })
      .then(([connRes, reposRes]) => {
        if (cancelled) return;
        setConnection(connRes);
        setRepositories(reposRes.items);
        if (reposRes.items.length > 0) {
          void Promise.allSettled(
            reposRes.items.map((repo) => getGitHubRepositorySyncStatus(repo.id))
          ).then((results) => {
            if (cancelled) return;
            setSyncStatusByRepoId((prev) => {
              const next = { ...prev };
              for (const res of results) {
                if (res.status === "fulfilled") {
                  next[res.value.repository_id] = res.value;
                }
              }
              return next;
            });
          });
        }
      })
      .catch((err) => {
        if (cancelled) return;
        const msg =
          err instanceof ApiError
            ? err.message
            : "Unable to load GitHub connection state.";
        addToast({
          variant: "error",
          title: "GitHub Sync Failed",
          description: msg,
        });
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [isInitializing, isAuthenticated, refreshTick, addToast]);

  const activeSyncRepoIds = useMemo(
    () =>
      repositories
        .filter((repo) =>
          isGitHubRepoSyncActive(repo, syncStatusByRepoId[repo.id] ?? null)
        )
        .map((repo) => repo.id),
    [repositories, syncStatusByRepoId]
  );
  const activeSyncRepoIdsKey = activeSyncRepoIds.join(",");

  useEffect(() => {
    for (const repoId of activeSyncRepoIds) {
      wasSyncActiveRef.current.add(repoId);
    }
  }, [activeSyncRepoIds]);

  useEffect(() => {
    if (!isAuthenticated || !activeSyncRepoIdsKey) return;
    const ids = activeSyncRepoIdsKey.split(",").filter(Boolean);
    if (ids.length === 0) return;

    let cancelled = false;
    const poll = async () => {
      const settled = await Promise.allSettled(
        ids.map((id) => getGitHubRepositorySyncStatus(id))
      );
      if (cancelled) return;

      const updates: Record<string, ApiGitHubRepositorySyncStatusResponse> = {};
      const newlyFinished: ApiGitHubRepositorySyncStatusResponse[] = [];
      for (const res of settled) {
        if (res.status === "fulfilled") {
          const statusObj = res.value;
          updates[statusObj.repository_id] = statusObj;
          const stillActive =
            isGitHubSyncJobActiveStatus(statusObj.active_job?.status) ||
            statusObj.sync_status === "queued" ||
            statusObj.sync_status === "synchronizing" ||
            statusObj.sync_status === "retrying";
          if (!stillActive && wasSyncActiveRef.current.has(statusObj.repository_id)) {
            wasSyncActiveRef.current.delete(statusObj.repository_id);
            newlyFinished.push(statusObj);
          }
        }
      }

      if (Object.keys(updates).length > 0) {
        setSyncStatusByRepoId((prev) => ({ ...prev, ...updates }));
      }

      if (newlyFinished.length > 0) {
        setExplorerRefreshTokenByRepoId((prev) => {
          const next = { ...prev };
          for (const done of newlyFinished) {
            next[done.repository_id] = (next[done.repository_id] ?? 0) + 1;
          }
          return next;
        });

        for (const done of newlyFinished) {
          const repoName =
            repositories.find((r) => r.id === done.repository_id)?.full_name ||
            "Repository";
          if (
            done.sync_status === "failed" ||
            done.sync_status === "requires_resync" ||
            done.sync_status === "partially_completed" ||
            done.latest_job?.status === "failed"
          ) {
            const jobScope = done.latest_job?.job_scope;
            const title =
              jobScope === "vulnerability_scan"
                ? "Vulnerability Scan Failed"
                : jobScope === "dependency_analysis"
                ? "Dependency Analysis Failed"
                : "Repository Sync Failed";
            addToast({
              variant: "error",
              title,
              description:
                done.latest_job?.error_message ||
                `Operation failed for ${repoName}.`,
            });
          } else if (done.latest_job?.status === "cancelled") {
            const jobScope = done.latest_job?.job_scope;
            const title =
              jobScope === "vulnerability_scan"
                ? "Vulnerability Scan Cancelled"
                : jobScope === "dependency_analysis"
                ? "Dependency Analysis Cancelled"
                : "Synchronization Cancelled";
            addToast({
              variant: "default",
              title,
              description: `Operation was cancelled for ${repoName}.`,
            });
          } else if (done.latest_job?.job_scope === "vulnerability_scan") {
            addToast({
              variant: "success",
              title: "Vulnerability Scan Complete",
              description: `OSV vulnerability findings for ${repoName} are ready.`,
            });
          } else if (done.latest_job?.job_scope === "dependency_analysis") {
            addToast({
              variant: "success",
              title: "Dependency Analysis Complete",
              description: `Dependency inventory for ${repoName} is ready.`,
            });
          } else {
            addToast({
              variant: "success",
              title: "Repository Indexed",
              description: `${repoName} source files and classification snapshot are ready.`,
            });
          }
        }

        void fetchRegisteredGitHubRepositories()
          .then((reposRes) => {
            if (isMountedRef.current) {
              setRepositories(reposRes.items);
            }
          })
          .catch(() => {
            // Repository list refresh can recover on next workspace reload
          });
      }
    };

    const initialTimer = setTimeout(() => {
      void poll();
    }, 500);
    const timer = setInterval(() => {
      void poll();
    }, 2000);

    return () => {
      cancelled = true;
      clearTimeout(initialTimer);
      clearInterval(timer);
    };
  }, [isAuthenticated, activeSyncRepoIdsKey, repositories, addToast]);

  const handleTriggerSync = useCallback(
    async (repo: ApiGitHubRepository) => {
      if (
        triggeringSyncRepoIds.has(repo.id) ||
        isGitHubRepoSyncActive(repo, syncStatusByRepoId[repo.id] ?? null)
      ) {
        return;
      }

      setTriggeringSyncRepoIds((prev) => {
        const next = new Set(prev);
        next.add(repo.id);
        return next;
      });

      try {
        const job = await triggerGitHubRepositorySync(repo.id, {
          mode: "auto",
          scope: "full_pipeline",
        });
        wasSyncActiveRef.current.add(repo.id);
        setRepositories((prev) =>
          prev.map((item) =>
            item.id === repo.id
              ? { ...item, sync_status: "queued", last_sync_error_code: null }
              : item
          )
        );
        setSyncStatusByRepoId((prev) => {
          const existing = prev[repo.id];
          return {
            ...prev,
            [repo.id]: {
              repository_id: repo.id,
              active_sync_id: existing?.active_sync_id ?? null,
              sync_status: "queued",
              intelligence_level:
                existing?.intelligence_level ?? repo.intelligence_level ?? "none",
              is_accessible: repo.is_accessible,
              last_synced_at: existing?.last_synced_at ?? repo.last_synced_at ?? null,
              last_synced_commit_sha:
                existing?.last_synced_commit_sha ?? repo.last_synced_commit_sha ?? null,
              last_synced_tree_sha: existing?.last_synced_tree_sha ?? null,
              last_sync_error_code: null,
              sync_summary: existing?.sync_summary ?? {},
              active_job: job,
              latest_job: job,
            },
          };
        });
        addToast({
          variant: "default",
          title: "Synchronization Started",
          description: `Indexing ${repo.full_name} (tree discovery, source retrieval, classification).`,
        });
      } catch (err) {
        if (err instanceof ApiError && err.code === "GITHUB_SYNC_ALREADY_ACTIVE") {
          try {
            const latestStatus = await getGitHubRepositorySyncStatus(repo.id);
            setSyncStatusByRepoId((prev) => ({ ...prev, [repo.id]: latestStatus }));
          } catch {
            // Keep existing status
          }
          addToast({
            variant: "default",
            title: "Synchronization Already Active",
            description: `${repo.full_name} already has a sync job queued or running.`,
          });
        } else {
          const msg =
            err instanceof ApiError
              ? err.message
              : `Unable to start synchronization for ${repo.full_name}.`;
          addToast({
            variant: "error",
            title: "Unable to Start Sync",
            description: msg,
          });
        }
      } finally {
        setTriggeringSyncRepoIds((prev) => {
          const next = new Set(prev);
          next.delete(repo.id);
          return next;
        });
      }
    },
    [triggeringSyncRepoIds, syncStatusByRepoId, addToast]
  );

  const handleCancelSync = useCallback(
    async (repo: ApiGitHubRepository) => {
      if (cancellingSyncRepoIds.has(repo.id)) return;
      setCancellingSyncRepoIds((prev) => {
        const next = new Set(prev);
        next.add(repo.id);
        return next;
      });
      try {
        await cancelGitHubRepositorySync(repo.id);
        const latestStatus = await getGitHubRepositorySyncStatus(repo.id);
        setSyncStatusByRepoId((prev) => ({ ...prev, [repo.id]: latestStatus }));
      } catch (err) {
        const msg =
          err instanceof ApiError
            ? err.message
            : `Unable to cancel operation for ${repo.full_name}.`;
        addToast({
          variant: "error",
          title: "Cancel Job Failed",
          description: msg,
        });
      } finally {
        setCancellingSyncRepoIds((prev) => {
          const next = new Set(prev);
          next.delete(repo.id);
          return next;
        });
      }
    },
    [cancellingSyncRepoIds, addToast]
  );

  // Check active job status whenever a repository is selected so running background jobs resume polling
  useEffect(() => {
    if (!isAuthenticated || !selectedRepoId) return;
    let cancelled = false;
    void getGitHubRepositorySyncStatus(selectedRepoId)
      .then((statusObj) => {
        if (cancelled) return;
        setSyncStatusByRepoId((prev) => ({ ...prev, [selectedRepoId]: statusObj }));
      })
      .catch(() => {
        // Non-fatal: panels still load repository snapshot state independently
      });
    return () => {
      cancelled = true;
    };
  }, [isAuthenticated, selectedRepoId]);

  const handleTriggerDependencyAnalysis = useCallback(
    async (repo: ApiGitHubRepository, force = false) => {
      if (
        triggeringDepRepoIds.has(repo.id) ||
        isGitHubRepoSyncActive(repo, syncStatusByRepoId[repo.id] ?? null)
      ) {
        return;
      }

      setTriggeringDepRepoIds((prev) => {
        const next = new Set(prev);
        next.add(repo.id);
        return next;
      });

      try {
        const job = await triggerGitHubDependencyAnalysis(repo.id, { force });
        wasSyncActiveRef.current.add(repo.id);
        setSyncStatusByRepoId((prev) => {
          const existing = prev[repo.id];
          return {
            ...prev,
            [repo.id]: {
              repository_id: repo.id,
              active_sync_id: existing?.active_sync_id ?? null,
              sync_status: existing?.sync_status ?? repo.sync_status,
              intelligence_level:
                existing?.intelligence_level ?? repo.intelligence_level ?? "none",
              is_accessible: repo.is_accessible,
              last_synced_at: existing?.last_synced_at ?? repo.last_synced_at ?? null,
              last_synced_commit_sha:
                existing?.last_synced_commit_sha ?? repo.last_synced_commit_sha ?? null,
              last_synced_tree_sha: existing?.last_synced_tree_sha ?? null,
              last_sync_error_code: existing?.last_sync_error_code ?? null,
              sync_summary: existing?.sync_summary ?? {},
              active_job: job,
              latest_job: job,
            },
          };
        });
        addToast({
          variant: "default",
          title: "Dependency Analysis Started",
          description: `Parsing manifests and lockfiles for ${repo.full_name}.`,
        });
      } catch (err) {
        const parsed = parseGitHubSecurityApiError(err);
        if (parsed.kind === "job_active") {
          try {
            const latestStatus = await getGitHubRepositorySyncStatus(repo.id);
            setSyncStatusByRepoId((prev) => ({ ...prev, [repo.id]: latestStatus }));
          } catch {
            // Keep existing status
          }
        }
        addToast({
          variant: parsed.kind === "job_active" ? "default" : "error",
          title:
            parsed.kind === "job_active"
              ? "Job Already Active"
              : "Unable to Start Dependency Analysis",
          description: parsed.message,
        });
      } finally {
        setTriggeringDepRepoIds((prev) => {
          const next = new Set(prev);
          next.delete(repo.id);
          return next;
        });
      }
    },
    [triggeringDepRepoIds, syncStatusByRepoId, addToast]
  );

  const handleTriggerVulnerabilityScan = useCallback(
    async (
      repo: ApiGitHubRepository,
      options?: { force?: boolean; force_refresh?: boolean }
    ) => {
      if (
        triggeringScanRepoIds.has(repo.id) ||
        isGitHubRepoSyncActive(repo, syncStatusByRepoId[repo.id] ?? null)
      ) {
        return;
      }

      setTriggeringScanRepoIds((prev) => {
        const next = new Set(prev);
        next.add(repo.id);
        return next;
      });

      try {
        const job = await triggerGitHubVulnerabilityScan(repo.id, {
          force: options?.force ?? false,
          force_refresh: options?.force_refresh ?? false,
        });
        wasSyncActiveRef.current.add(repo.id);
        setSyncStatusByRepoId((prev) => {
          const existing = prev[repo.id];
          return {
            ...prev,
            [repo.id]: {
              repository_id: repo.id,
              active_sync_id: existing?.active_sync_id ?? null,
              sync_status: existing?.sync_status ?? repo.sync_status,
              intelligence_level:
                existing?.intelligence_level ?? repo.intelligence_level ?? "none",
              is_accessible: repo.is_accessible,
              last_synced_at: existing?.last_synced_at ?? repo.last_synced_at ?? null,
              last_synced_commit_sha:
                existing?.last_synced_commit_sha ?? repo.last_synced_commit_sha ?? null,
              last_synced_tree_sha: existing?.last_synced_tree_sha ?? null,
              last_sync_error_code: existing?.last_sync_error_code ?? null,
              sync_summary: existing?.sync_summary ?? {},
              active_job: job,
              latest_job: job,
            },
          };
        });
        addToast({
          variant: "default",
          title: "Vulnerability Scan Started",
          description: `Evaluating ${repo.full_name} dependencies against OSV advisories.`,
        });
      } catch (err) {
        const parsed = parseGitHubSecurityApiError(err);
        if (parsed.kind === "job_active") {
          try {
            const latestStatus = await getGitHubRepositorySyncStatus(repo.id);
            setSyncStatusByRepoId((prev) => ({ ...prev, [repo.id]: latestStatus }));
          } catch {
            // Keep existing status
          }
        }
        addToast({
          variant: parsed.kind === "job_active" ? "default" : "error",
          title:
            parsed.kind === "job_active"
              ? "Job Already Active"
              : "Unable to Start Vulnerability Scan",
          description: parsed.message,
        });
      } finally {
        setTriggeringScanRepoIds((prev) => {
          const next = new Set(prev);
          next.delete(repo.id);
          return next;
        });
      }
    },
    [triggeringScanRepoIds, syncStatusByRepoId, addToast]
  );

  const refreshWorkspaceData = useCallback(() => {
    setRefreshTick((t) => t + 1);
  }, []);

  // Handle OAuth callback return query (?github_status=connected | error&reason=...) once
  useEffect(() => {
    const statusParam = searchParams.get("github_status");
    const reasonParam = searchParams.get("reason") || "";
    const callbackKey = `${statusParam || ""}:${reasonParam}`;
    if (!statusParam || handledCallbackRef.current === callbackKey) return;

    handledCallbackRef.current = callbackKey;
    const parsed = parseGitHubOAuthCallbackParams(searchParams);
    if (parsed.status === "connected") {
      addToast({
        variant: "success",
        title: "GitHub Connected",
        description: parsed.message || "GitHub App authorization completed.",
      });
    } else if (parsed.status === "error") {
      addToast({
        variant: "error",
        title: "GitHub Authorization Failed",
        description: parsed.message || "GitHub authorization did not complete.",
      });
    }
    router.replace("/github-analysis");
  }, [searchParams, addToast, router]);

  async function handleConnectGitHub() {
    setIsStartingOAuth(true);
    try {
      const res = await startGitHubOAuth();
      window.location.assign(res.authorize_url);
    } catch (err) {
      setIsStartingOAuth(false);
      const msg =
        err instanceof ApiError
          ? err.message
          : "Unable to initiate GitHub authorization.";
      addToast({
        variant: "error",
        title: "Connection Unavailable",
        description: msg,
      });
    }
  }

  async function handleConfirmDisconnect() {
    setIsDisconnecting(true);
    try {
      await disconnectGitHub();
      setDisconnectModalOpen(false);
      setSelectorOpen(false);
      setConnection((prev) =>
        prev
          ? {
              ...prev,
              connected: false,
              github_username: null,
              github_user_id: null,
              avatar_url: null,
              installation_id: null,
              permissions: {},
              connected_at: null,
              token_expires_at: null,
              reconnect_required: false,
            }
          : null
      );
      setRepositories((prev) =>
        prev.map((repo) => ({ ...repo, is_accessible: false }))
      );
      addToast({
        variant: "success",
        title: "GitHub Disconnected",
        description:
          "GitHub access was disconnected and encrypted credentials were purged.",
      });
    } catch (err) {
      const msg =
        err instanceof ApiError ? err.message : "Failed to disconnect GitHub account.";
      addToast({
        variant: "error",
        title: "Disconnect Failed",
        description: msg,
      });
    } finally {
      setIsDisconnecting(false);
    }
  }

  function handleRepositorySelected(repo: ApiGitHubRepository) {
    setRepositories((prev) => {
      const filtered = prev.filter((item) => item.id !== repo.id);
      return [repo, ...filtered];
    });
    addToast({
      variant: "success",
      title: "Repository Added",
      description: `${repo.full_name} has been registered.`,
    });
  }

  async function handleRemoveRepository(repo: ApiGitHubRepository) {
    setRemovingRepoId(repo.id);
    try {
      await removeRegisteredGitHubRepository(repo.id);
      setRepositories((prev) => prev.filter((item) => item.id !== repo.id));
      setSelectedRepoId((prev) => (prev === repo.id ? null : prev));
      addToast({
        variant: "default",
        title: "Repository Removed",
        description: `${repo.full_name} was removed from your RAIHA workspace.`,
      });
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.message
          : `Failed to remove ${repo.full_name}.`;
      addToast({
        variant: "error",
        title: "Removal Failed",
        description: msg,
      });
    } finally {
      setRemovingRepoId(null);
    }
  }

  const filteredRepositories = useMemo(
    () => filterRegisteredRepositories(repositories, searchQuery, visibilityFilter),
    [repositories, searchQuery, visibilityFilter]
  );

  const selectedRepository = useMemo(
    () => repositories.find((repo) => repo.id === selectedRepoId) ?? null,
    [repositories, selectedRepoId]
  );

  return (
    <div className="space-y-6">
      {/* Cosmic Spiral Galaxy Hero */}
      <CosmicPageHero
        title="GitHub Intelligence"
        description="Connect your GitHub App authorization, inspect repository source files with redaction, map dependency ecosystems, and monitor OSV vulnerabilities."
        artwork="spiral-galaxy"
        eyebrow={
          <>
            <span>Read-Only Supply Chain &amp; Code</span>
            <span>•</span>
            <span>Zero Repo Write Access</span>
          </>
        }
        actions={
          <StatusPill
            icon={<ShieldCheck className="h-3.5 w-3.5" />}
            tone="success"
            label="Least-Privilege Read-Only Scope"
          />
        }
      />

      {/* GitHub Connection Panel */}
      <GitHubConnectionCard
        connection={connection}
        isLoading={isLoading}
        isStartingOAuth={isStartingOAuth}
        onConnect={() => void handleConnectGitHub()}
        onOpenSelector={() => setSelectorOpen(true)}
        onOpenDisconnectModal={() => setDisconnectModalOpen(true)}
        onRefreshStatus={refreshWorkspaceData}
      />

      {/* Selected Repositories Table */}
      <GitHubRepositoryTable
        repositories={filteredRepositories}
        totalCount={repositories.length}
        isLoading={isLoading}
        isConnected={Boolean(connection?.connected)}
        searchQuery={searchQuery}
        visibilityFilter={visibilityFilter}
        removingRepoId={removingRepoId}
        selectedRepoId={selectedRepository?.id || null}
        syncStatusByRepoId={syncStatusByRepoId}
        triggeringSyncRepoIds={triggeringSyncRepoIds}
        cancellingSyncRepoIds={cancellingSyncRepoIds}
        onSearchChange={setSearchQuery}
        onVisibilityFilterChange={setVisibilityFilter}
        onOpenSelector={() => setSelectorOpen(true)}
        onConnect={() => void handleConnectGitHub()}
        onSelectRepository={(repo) => {
          setSelectedRepoId(repo.id);
          requestAnimationFrame(() => {
            explorerRef.current?.scrollIntoView({
              behavior: "smooth",
              block: "start",
            });
          });
        }}
        onSyncRepository={(repo) => void handleTriggerSync(repo)}
        onCancelSyncRepository={(repo) => void handleCancelSync(repo)}
        onRemoveRepository={(repo) => void handleRemoveRepository(repo)}
      />

      {/* Stage 2D & Milestone 3 Repository Intelligence Workspace */}
      {selectedRepository && (
        <div ref={explorerRef} className="scroll-mt-20 space-y-3">
          {/* Cosmic Workspace Tab Switcher */}
          <CosmicTabs<"files" | "dependencies" | "security">
            ariaLabel="Repository Intelligence Sections"
            value={workspaceTab}
            onChange={setWorkspaceTab}
            items={[
              {
                id: "files",
                label: "File Intelligence",
                icon: <FolderCode className="h-3.5 w-3.5" />,
              },
              {
                id: "dependencies",
                label: "Dependencies",
                icon: <Layers className="h-3.5 w-3.5" />,
              },
              {
                id: "security",
                label: "Security / Vulnerabilities",
                icon: <Shield className="h-3.5 w-3.5" />,
              },
            ]}
            rightSlot={
              <div className="text-[11px] text-[var(--text-muted)] truncate px-1">
                Active repository:{" "}
                <span className="font-mono text-[var(--text-strong)]">
                  {selectedRepository.full_name}
                </span>
              </div>
            }
          />

          {workspaceTab === "files" && (
            <GitHubRepositoryFileExplorer
              key={selectedRepository.id}
              repository={selectedRepository}
              syncStatusDetail={syncStatusByRepoId[selectedRepository.id] ?? null}
              isSyncTriggering={triggeringSyncRepoIds.has(selectedRepository.id)}
              isSyncCancelling={cancellingSyncRepoIds.has(selectedRepository.id)}
              externalRefreshToken={explorerRefreshTokenByRepoId[selectedRepository.id] ?? 0}
              onTriggerSync={() => void handleTriggerSync(selectedRepository)}
              onCancelSync={() => void handleCancelSync(selectedRepository)}
              onClose={() => setSelectedRepoId(null)}
            />
          )}

          {workspaceTab === "dependencies" && (
            <GitHubRepositoryDependenciesPanel
              key={`deps-${selectedRepository.id}`}
              repository={selectedRepository}
              syncStatusDetail={syncStatusByRepoId[selectedRepository.id] ?? null}
              isDependencyTriggering={triggeringDepRepoIds.has(selectedRepository.id)}
              isSyncCancelling={cancellingSyncRepoIds.has(selectedRepository.id)}
              externalRefreshToken={explorerRefreshTokenByRepoId[selectedRepository.id] ?? 0}
              onTriggerDependencyAnalysis={(force) =>
                void handleTriggerDependencyAnalysis(selectedRepository, force)
              }
              onTriggerSync={() => void handleTriggerSync(selectedRepository)}
              onCancelJob={() => void handleCancelSync(selectedRepository)}
              onSwitchTab={setWorkspaceTab}
              onClose={() => setSelectedRepoId(null)}
            />
          )}

          {workspaceTab === "security" && (
            <GitHubRepositorySecurityPanel
              key={`sec-${selectedRepository.id}`}
              repository={selectedRepository}
              syncStatusDetail={syncStatusByRepoId[selectedRepository.id] ?? null}
              isScanTriggering={triggeringScanRepoIds.has(selectedRepository.id)}
              isDependencyTriggering={triggeringDepRepoIds.has(selectedRepository.id)}
              isSyncCancelling={cancellingSyncRepoIds.has(selectedRepository.id)}
              externalRefreshToken={explorerRefreshTokenByRepoId[selectedRepository.id] ?? 0}
              onTriggerScan={(opts) =>
                void handleTriggerVulnerabilityScan(selectedRepository, opts)
              }
              onTriggerDependencyAnalysis={() =>
                void handleTriggerDependencyAnalysis(selectedRepository, false)
              }
              onTriggerSync={() => void handleTriggerSync(selectedRepository)}
              onCancelJob={() => void handleCancelSync(selectedRepository)}
              onSwitchTab={setWorkspaceTab}
              onClose={() => setSelectedRepoId(null)}
            />
          )}
        </div>
      )}

      {/* Discovery & Selection Modal */}
      <GitHubRepositorySelector
        open={selectorOpen}
        appInstallUrl={connection?.app_install_url || null}
        onClose={() => setSelectorOpen(false)}
        onRepositorySelected={handleRepositorySelected}
        onErrorNotification={(title, message) =>
          addToast({ variant: "error", title, description: message })
        }
      />

      {/* Disconnect Confirmation Modal */}
      <GitHubDisconnectModal
        open={disconnectModalOpen}
        githubUsername={connection?.github_username || null}
        isDisconnecting={isDisconnecting}
        onClose={() => setDisconnectModalOpen(false)}
        onConfirm={handleConfirmDisconnect}
      />
    </div>
  );
}
