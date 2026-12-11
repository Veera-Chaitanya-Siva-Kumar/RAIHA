"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { ShieldCheck } from "lucide-react";
import { GitHubConnectionCard } from "@/components/github/GitHubConnectionCard";
import { GitHubDisconnectModal } from "@/components/github/GitHubDisconnectModal";
import { GitHubRepositorySelector } from "@/components/github/GitHubRepositorySelector";
import { GitHubRepositoryTable } from "@/components/github/GitHubRepositoryTable";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
import { ApiError } from "@/lib/api/client";
import {
  disconnectGitHub,
  fetchGitHubConnection,
  fetchRegisteredGitHubRepositories,
  removeRegisteredGitHubRepository,
  startGitHubOAuth,
} from "@/lib/api/github";
import type { ApiGitHubConnection, ApiGitHubRepository } from "@/lib/api/types";
import {
  filterRegisteredRepositories,
  parseGitHubOAuthCallbackParams,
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
  const [searchQuery, setSearchQuery] = useState("");
  const [visibilityFilter, setVisibilityFilter] = useState<
    "all" | "private" | "public"
  >("all");
  const handledCallbackRef = useRef<string | null>(null);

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

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-[22px] font-semibold tracking-tight text-[var(--text-primary)]">
            GitHub Intelligence
          </h1>
          <p className="mt-1 text-xs text-[var(--text-muted)]">
            Connect your GitHub App authorization and manage repositories registered
            with RAIHA.
          </p>
        </div>

        <div className="inline-flex items-center gap-1.5 self-start rounded-lg border border-[var(--border-divider)] bg-[var(--bg-card)] px-3 py-1.5 text-[11px] font-medium text-[var(--text-secondary)]">
          <ShieldCheck className="h-3.5 w-3.5 text-[#10B981]" />
          Least-Privilege Read-Only Scope
        </div>
      </div>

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
        onSearchChange={setSearchQuery}
        onVisibilityFilterChange={setVisibilityFilter}
        onOpenSelector={() => setSelectorOpen(true)}
        onConnect={() => void handleConnectGitHub()}
        onRemoveRepository={(repo) => void handleRemoveRepository(repo)}
      />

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
