"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertCircle,
  Bot,
  CheckCircle2,
  Cpu,
  Eye,
  FolderKanban,
  History,
  MessageSquare,
  Pencil,
  Plus,
  Power,
  RefreshCw,
  Search,
  Sparkles,
  Trash2,
  Wrench,
  XCircle,
} from "lucide-react";
import { CosmicBackdrop } from "@/components/brand/CosmicBackdrop";
import { CosmicPageHero } from "@/components/brand/CosmicPageHero";
import { AgentConfigModal } from "@/components/agents/AgentConfigModal";
import { AgentConversationWorkspace } from "@/components/agents/AgentConversationWorkspace";
import {
  AgentExecutionModal,
  ExecutionStatusBadge,
} from "@/components/agents/AgentExecutionModal";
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
import {
  cancelAgentExecutionApi,
  createAgentApi,
  deleteAgentApi,
  fetchAgentExecutions,
  fetchAgents,
  fetchAgentsDashboard,
  fetchAgentTemplates,
  fetchAiModels,
  fetchAiProviders,
  updateAgentApi,
} from "@/lib/api/agents";
import { ApiError } from "@/lib/api/client";
import type {
  ApiAgent,
  ApiAgentCreatePayload,
  ApiAgentExecution,
  ApiAgentsDashboard,
  ApiAgentTemplate,
  ApiAgentToolDefinition,
  ApiAgentUpdatePayload,
  ApiAiModelSummary,
  ApiAiProviderSummary,
} from "@/lib/api/types";
import { formatRelativeTime } from "@/utils/format";

type WorkspaceTab = "workspace" | "history" | "providers";

const TYPE_FILTER_OPTIONS: DropdownOption[] = [
  { label: "All Types", value: "all" },
  { label: "General", value: "general" },
  { label: "Researcher", value: "researcher" },
  { label: "Code Assistant", value: "coder" },
  { label: "Summarizer", value: "summarizer" },
  { label: "Analysis", value: "analysis" },
  { label: "Triage", value: "triage" },
  { label: "Report", value: "report" },
];

const STATUS_FILTER_OPTIONS: DropdownOption[] = [
  { label: "All Agents", value: "all" },
  { label: "Enabled Only", value: "enabled" },
  { label: "Disabled Only", value: "disabled" },
];

const EXEC_STATUS_OPTIONS: DropdownOption[] = [
  { label: "All Statuses", value: "all" },
  { label: "Completed", value: "completed" },
  { label: "Failed", value: "failed" },
  { label: "Cancelled", value: "cancelled" },
  { label: "Running", value: "running" },
];

function syncAgentUrlParams(agentId: string | null, convId: string | null) {
  if (typeof window === "undefined") return;
  const url = new URL(window.location.href);
  if (agentId) {
    url.searchParams.set("agent", agentId);
    if (convId) {
      url.searchParams.set("conversation", convId);
    } else {
      url.searchParams.delete("conversation");
    }
  } else {
    url.searchParams.delete("agent");
    url.searchParams.delete("conversation");
  }
  window.history.replaceState({}, "", url.toString());
}

export function AgentsView() {
  const { isAuthenticated, isInitializing } = useAuth();
  const { projects, documents, addToast, notifyEvent } = useApp();

  const [tab, setTab] = useState<WorkspaceTab>("workspace");
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [dashboard, setDashboard] = useState<ApiAgentsDashboard | null>(null);
  const [agents, setAgents] = useState<ApiAgent[]>([]);
  const [executions, setExecutions] = useState<ApiAgentExecution[]>([]);
  const [templates, setTemplates] = useState<ApiAgentTemplate[]>([]);
  const [tools, setTools] = useState<ApiAgentToolDefinition[]>([]);
  const [providers, setProviders] = useState<ApiAiProviderSummary[]>([]);
  const [models, setModels] = useState<ApiAiModelSummary[]>([]);

  // Filters
  const [searchQuery, setSearchQuery] = useState("");
  const [typeFilter, setTypeFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState("all");
  const [execStatusFilter, setExecStatusFilter] = useState("all");
  const [execAgentFilter, setExecAgentFilter] = useState("all");

  // Selection & Modals
  const [selectedAgentId, setSelectedAgentId] = useState<string | null>(null);
  const [initialConvId, setInitialConvId] = useState<string | null>(null);
  const [templatesOpen, setTemplatesOpen] = useState(false);
  const [configOpen, setConfigOpen] = useState(false);
  const [editingAgent, setEditingAgent] = useState<ApiAgent | null>(null);
  const [initialTemplate, setInitialTemplate] = useState<ApiAgentTemplate | null>(null);
  const [deletingAgent, setDeletingAgent] = useState<ApiAgent | null>(null);
  const [inspectingExecution, setInspectingExecution] =
    useState<ApiAgentExecution | null>(null);

  const loadWorkspaceData = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    setLoadError(null);
    try {
      const [
        dashRes,
        agentsRes,
        execRes,
        tplRes,
        provRes,
        modelRes,
      ] = await Promise.all([
        fetchAgentsDashboard(),
        fetchAgents({ limit: 100 }),
        fetchAgentExecutions({ limit: 50 }),
        fetchAgentTemplates(),
        fetchAiProviders(),
        fetchAiModels(),
      ]);
      setDashboard(dashRes);
      setAgents(agentsRes.items);
      setExecutions(execRes.items);
      setTemplates(tplRes.items);
      setTools(tplRes.tools);
      setProviders(provRes.items);
      setModels(modelRes.items);
      setSelectedAgentId((prev) => {
        if (prev && agentsRes.items.some((a) => a.id === prev)) return prev;
        return null;
      });
    } catch (err) {
      const message =
        err instanceof ApiError
          ? err.message
          : "Unable to load Agents workspace from backend.";
      setLoadError(message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (isInitializing || !isAuthenticated) return;
    let active = true;
    Promise.all([
      fetchAgentsDashboard(),
      fetchAgents({ limit: 100 }),
      fetchAgentExecutions({ limit: 50 }),
      fetchAgentTemplates(),
      fetchAiProviders(),
      fetchAiModels(),
    ])
      .then(([dashRes, agentsRes, execRes, tplRes, provRes, modelRes]) => {
        if (!active) return;
        setDashboard(dashRes);
        setAgents(agentsRes.items);
        setExecutions(execRes.items);
        setTemplates(tplRes.items);
        setTools(tplRes.tools);
        setProviders(provRes.items);
        setModels(modelRes.items);

        // Restore open agent & conversation cleanly on page refresh
        const urlParams =
          typeof window !== "undefined"
            ? new URLSearchParams(window.location.search)
            : null;
        const urlAgentId = urlParams?.get("agent");
        const urlConvId = urlParams?.get("conversation");
        if (urlAgentId && agentsRes.items.some((a) => a.id === urlAgentId)) {
          setSelectedAgentId(urlAgentId);
          setInitialConvId(urlConvId || null);
        } else {
          setSelectedAgentId((prev) =>
            prev && agentsRes.items.some((a) => a.id === prev) ? prev : null
          );
        }
        setLoadError(null);
      })
      .catch((err) => {
        if (!active) return;
        setLoadError(
          err instanceof ApiError
            ? err.message
            : "Unable to load Agents workspace from backend."
        );
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [isInitializing, isAuthenticated]);

  const filteredAgents = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return agents.filter((agent) => {
      if (typeFilter !== "all" && agent.agent_type !== typeFilter) return false;
      if (statusFilter === "enabled" && !agent.is_enabled) return false;
      if (statusFilter === "disabled" && agent.is_enabled) return false;
      if (q) {
        const hay = `${agent.name} ${agent.description ?? ""} ${agent.agent_type} ${agent.project_name ?? ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [agents, searchQuery, typeFilter, statusFilter]);

  const selectedAgent = useMemo(
    () => agents.find((a) => a.id === selectedAgentId) ?? null,
    [agents, selectedAgentId]
  );

  const filteredExecutions = useMemo(() => {
    return executions.filter((ex) => {
      if (execStatusFilter !== "all" && ex.status !== execStatusFilter) {
        return false;
      }
      if (execAgentFilter !== "all" && ex.agent_id !== execAgentFilter) {
        return false;
      }
      return true;
    });
  }, [executions, execStatusFilter, execAgentFilter]);

  function openCreateModal(template: ApiAgentTemplate | null = null) {
    setEditingAgent(null);
    setInitialTemplate(template);
    setConfigOpen(true);
  }

  function openEditModal(agent: ApiAgent) {
    setInitialTemplate(null);
    setEditingAgent(agent);
    setConfigOpen(true);
  }

  function handleSelectAgent(agentId: string) {
    setSelectedAgentId(agentId);
    setInitialConvId(null);
    syncAgentUrlParams(agentId, null);
  }

  function handleBackToAgents() {
    setSelectedAgentId(null);
    setInitialConvId(null);
    syncAgentUrlParams(null, null);
  }

  const handleConversationChange = useCallback(
    (convId: string | null) => {
      if (selectedAgentId) {
        syncAgentUrlParams(selectedAgentId, convId);
      }
    },
    [selectedAgentId]
  );

  async function handleCreateAgent(payload: ApiAgentCreatePayload) {
    const created = await createAgentApi(payload);
    setSelectedAgentId(created.id);
    setInitialConvId(null);
    syncAgentUrlParams(created.id, null);
    addToast({
      title: `Created agent "${created.name}"`,
      variant: "success",
    });
    await loadWorkspaceData(true);
  }

  async function handleUpdateAgent(agentId: string, payload: ApiAgentUpdatePayload) {
    const updated = await updateAgentApi(agentId, payload);
    addToast({
      title: `Updated "${updated.name}"`,
      variant: "success",
    });
    await loadWorkspaceData(true);
  }

  async function handleToggleEnabled(agent: ApiAgent) {
    try {
      const updated = await updateAgentApi(agent.id, {
        is_enabled: !agent.is_enabled,
      });
      addToast({
        title: `${updated.name} ${updated.is_enabled ? "enabled" : "disabled"}`,
        variant: "default",
      });
      await loadWorkspaceData(true);
    } catch (err) {
      addToast({
        title: err instanceof Error ? err.message : "Failed to toggle agent status.",
        variant: "error",
      });
    }
  }

  async function handleConfirmDelete() {
    if (!deletingAgent) return;
    const target = deletingAgent;
    try {
      await deleteAgentApi(target.id);
      setDeletingAgent(null);
      if (selectedAgentId === target.id) {
        handleBackToAgents();
      }
      addToast({
        title: `Deleted agent "${target.name}"`,
        variant: "default",
      });
      await loadWorkspaceData(true);
    } catch (err) {
      addToast({
        title: err instanceof Error ? err.message : "Failed to delete agent.",
        variant: "error",
      });
    }
  }

  async function handleCancelFromHistory(executionId: string) {
    try {
      const updated = await cancelAgentExecutionApi(executionId);
      setInspectingExecution(updated);
      addToast({ title: "Execution cancelled", variant: "default" });
      await loadWorkspaceData(true);
    } catch (err) {
      addToast({
        title: err instanceof Error ? err.message : "Failed to cancel execution.",
        variant: "error",
      });
    }
  }

  const execAgentFilterOptions: DropdownOption[] = useMemo(
    () => [
      { label: "All Agents", value: "all" },
      ...agents.map((a) => ({ label: a.name, value: a.id })),
    ],
    [agents]
  );

  const completedExecs = dashboard?.successful_executions ?? 0;
  const failedExecs = dashboard?.failed_executions ?? 0;
  const terminalExecTotal = completedExecs + failedExecs;
  const successRatePct =
    terminalExecTotal > 0 ? Math.round((completedExecs / terminalExecTotal) * 1000) / 10 : null;
  const ringCircumference = 2 * Math.PI * 16;
  const ringOffset =
    successRatePct !== null
      ? ringCircumference - (successRatePct / 100) * ringCircumference
      : ringCircumference;

  return (
    <div className="space-y-6 pb-4">
      {selectedAgent ? (
        <AgentConversationWorkspace
          agent={selectedAgent}
          initialConversationId={initialConvId}
          projects={projects}
          documents={documents}
          onBack={handleBackToAgents}
          onEditAgent={openEditModal}
          onConversationChange={handleConversationChange}
          onTurnCompleted={() => {
            notifyEvent({
              title: `${selectedAgent.name} responded`,
              description: "Agent conversation turn completed.",
              category: "agent_report_completion",
              variant: "success",
              toast: false,
            });
            void loadWorkspaceData(true);
          }}
          onToast={addToast}
        />
      ) : (
        <>
          {/* Cosmic Saturn Hero */}
          <CosmicPageHero
            title="Agents"
            description="Create, manage, and converse with specialized AI agents backed by workspace RAG, persistent multi-turn history, and safe built-in tools."
            artwork="saturn-rings"
            eyebrow={
              <>
                <span>Multi-Agent Core</span>
                <span>•</span>
                <span>{dashboard?.configured_providers ?? 0} Active Provider{(dashboard?.configured_providers ?? 0) === 1 ? "" : "s"}</span>
              </>
            }
            actions={
              <>
                {templates.length > 0 && (
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    onClick={() => setTemplatesOpen((prev) => !prev)}
                  >
                    <Sparkles className="h-3.5 w-3.5" />
                    Templates ({templates.length})
                  </Button>
                )}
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
                  onClick={() => openCreateModal(null)}
                >
                  <Plus className="h-3.5 w-3.5" />
                  New Agent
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
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
            {loading ? (
              Array.from({ length: 5 }).map((_, idx) => (
                <Skeleton key={idx} className="h-24 rounded-xl" />
              ))
            ) : (
              <>
                <Card variant="interactive" className="p-4">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                      Total Agents
                    </span>
                    <Bot className="h-4 w-4 text-[var(--text-muted)]" />
                  </div>
                  <p className="mt-2 text-2xl font-semibold tabular-nums text-[var(--text-strong)]">
                    {dashboard?.total_agents ?? agents.length}
                  </p>
                  <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                    + {templates.length} starter template{templates.length === 1 ? "" : "s"}
                  </p>
                </Card>

                <Card variant="interactive" className="p-4">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                      Enabled
                    </span>
                    <Power className="h-4 w-4 text-[#10B981]" />
                  </div>
                  <p className="mt-2 text-2xl font-semibold tabular-nums text-[var(--text-strong)]">
                    {dashboard?.active_agents ?? 0}
                  </p>
                  <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                    {dashboard?.disabled_agents ?? 0} disabled
                  </p>
                </Card>

                <Card variant="interactive" className="p-4">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                      Executions
                    </span>
                    <Activity className="h-4 w-4 text-[var(--text-muted)]" />
                  </div>
                  <p className="mt-2 text-2xl font-semibold tabular-nums text-[var(--text-strong)]">
                    {dashboard?.total_executions ?? executions.length}
                  </p>
                  <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                    {dashboard?.running_executions ?? 0} running • {dashboard?.cancelled_executions ?? 0} cancelled
                  </p>
                </Card>

                <Card variant="interactive" className="p-4 flex items-center justify-between gap-3">
                  <div className="min-w-0">
                    <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                      Success Rate
                    </span>
                    <p className="mt-2 text-2xl font-semibold tabular-nums text-[var(--text-strong)]">
                      {successRatePct !== null ? `${successRatePct}%` : "—"}
                    </p>
                    <p className="mt-1 text-[11px] text-[var(--text-muted)] truncate">
                      {completedExecs} ok / {failedExecs} failed
                    </p>
                  </div>
                  <svg width="44" height="44" viewBox="0 0 44 44" aria-hidden="true" className="shrink-0 -rotate-90">
                    <circle
                      cx="22"
                      cy="22"
                      r="16"
                      fill="none"
                      stroke="var(--chart-grid)"
                      strokeWidth="4"
                    />
                    <circle
                      cx="22"
                      cy="22"
                      r="16"
                      fill="none"
                      stroke="var(--chart-stroke)"
                      strokeWidth="4"
                      strokeLinecap="round"
                      strokeDasharray={ringCircumference}
                      strokeDashoffset={ringOffset}
                    />
                  </svg>
                </Card>

                <Card variant="interactive" className="p-4">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">
                      AI Providers
                    </span>
                    <Cpu className="h-4 w-4 text-[var(--text-muted)]" />
                  </div>
                  <p className="mt-2 text-2xl font-semibold tabular-nums text-[var(--text-strong)]">
                    {dashboard?.configured_providers ?? 0}
                    <span className="text-sm font-normal text-[var(--text-muted)]">
                      /{dashboard?.available_providers ?? providers.length}
                    </span>
                  </p>
                  <p className="mt-1 text-[11px] text-[var(--text-muted)] truncate">
                    {providers
                      .filter((p) => p.configured)
                      .map((p) => p.display_name)
                      .join(", ") || "None configured"}
                  </p>
                </Card>
              </>
            )}
          </div>

          {/* Built-in Templates Bar (expanded on click or when user has 0 custom agents) */}
          {templates.length > 0 && (templatesOpen || (!loading && agents.length === 0)) && (
            <Card variant="glass" className="p-4">
              <div className="mb-3 flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Sparkles className="h-4 w-4 text-[var(--text-secondary)]" />
                  <h2 className="text-sm font-semibold text-[var(--text-strong)]">
                    Starter Agent Templates
                  </h2>
                </div>
                <span className="text-[11px] text-[var(--text-muted)]">
                  Preconfigured starting blueprints — customize tools, prompt &amp; provider
                </span>
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
                {templates.map((tpl) => (
                  <div
                    key={tpl.template_key}
                    className="cosmic-card-interactive flex flex-col justify-between rounded-xl border p-3.5"
                  >
                    <div>
                      <div className="flex items-center justify-between gap-2">
                        <p className="text-xs font-semibold text-[var(--text-strong)]">
                          {tpl.name}
                        </p>
                        <TypeBadge label={tpl.agent_type} />
                      </div>
                      <p className="mt-1.5 text-[11px] leading-relaxed text-[var(--text-muted)]">
                        {tpl.description}
                      </p>
                    </div>
                    <div className="mt-3 flex items-center justify-between gap-2 pt-2.5 border-t border-[var(--border-divider)]">
                      <span className="text-[10px] text-[var(--text-muted)] truncate">
                        {tpl.enabled_tools.length > 0
                          ? tpl.enabled_tools.join(" • ")
                          : "Standard AI Core"}
                      </span>
                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        onClick={() => openCreateModal(tpl)}
                      >
                        Use
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            </Card>
          )}

          {/* Cosmic Workspace Tabs */}
          <CosmicTabs
            ariaLabel="Agents Workspace Tabs"
            value={tab}
            onChange={setTab}
            items={[
              {
                id: "workspace",
                label: "My Agents",
                icon: <Bot className="h-3.5 w-3.5" />,
                badge: agents.length,
              },
              {
                id: "history",
                label: "Execution History",
                icon: <History className="h-3.5 w-3.5" />,
                badge: executions.length,
              },
              {
                id: "providers",
                label: "Providers & Tools",
                icon: <Wrench className="h-3.5 w-3.5" />,
                badge: providers.filter((p) => p.configured).length,
              },
            ]}
          />

          {/* Tab 1: Full-Width Agents Directory */}
          {tab === "workspace" && (
            <div className="space-y-4">
              <Card className="p-3">
                <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
                  <div className="relative flex-1">
                    <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
                    <input
                      type="text"
                      value={searchQuery}
                      onChange={(e) => setSearchQuery(e.target.value)}
                      placeholder="Search agents by name, type, or project..."
                      aria-label="Search agents"
                      className="w-full rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] py-1.5 pl-8 pr-3 text-xs text-[var(--text-primary)] placeholder-[var(--text-muted)] focus:border-[var(--text-primary)] focus:outline-none"
                    />
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Dropdown
                      size="sm"
                      value={typeFilter}
                      onChange={setTypeFilter}
                      options={TYPE_FILTER_OPTIONS}
                    />
                    <Dropdown
                      size="sm"
                      value={statusFilter}
                      onChange={setStatusFilter}
                      options={STATUS_FILTER_OPTIONS}
                    />
                  </div>
                </div>
              </Card>

              {loading ? (
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
                  <Skeleton className="h-36 rounded-xl" />
                  <Skeleton className="h-36 rounded-xl" />
                  <Skeleton className="h-36 rounded-xl" />
                </div>
              ) : filteredAgents.length === 0 ? (
                <EmptyState
                  icon={<Bot className="h-5 w-5" />}
                  title={agents.length === 0 ? "No Agents Created Yet" : "No Matching Agents"}
                  description={
                    agents.length === 0
                      ? "Create a custom AI agent or start from one of RAIHA's built-in templates above."
                      : "Adjust your search query or filters to view other agents."
                  }
                  action={
                    agents.length === 0 ? (
                      <Button
                        type="button"
                        size="sm"
                        variant="primary"
                        onClick={() => openCreateModal(null)}
                      >
                        <Plus className="h-3.5 w-3.5" />
                        Create First Agent
                      </Button>
                    ) : undefined
                  }
                />
              ) : (
                <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2 xl:grid-cols-3">
                  {filteredAgents.map((agent) => (
                    <Card
                      key={agent.id}
                      variant="interactive"
                      className="relative flex flex-col justify-between overflow-hidden p-4.5"
                    >
                      <CosmicBackdrop variant="saturn-rings" placement="corner" withFlares={false} />
                      <div className="relative z-10">
                        <div className="flex items-start justify-between gap-2">
                          <button
                            type="button"
                            onClick={() => handleSelectAgent(agent.id)}
                            className="min-w-0 flex-1 text-left cursor-pointer focus:outline-none"
                          >
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="truncate text-[14px] font-semibold text-[var(--text-strong)]">
                                {agent.name}
                              </span>
                              <TypeBadge label={agent.agent_type} />
                              <StatusPill
                                dot
                                tone={agent.is_enabled ? "success" : "warning"}
                                label={agent.is_enabled ? "Enabled" : "Disabled"}
                              />
                            </div>
                            {agent.description && (
                              <p className="mt-1.5 text-xs text-[var(--text-muted)] line-clamp-2">
                                {agent.description}
                              </p>
                            )}
                          </button>

                          <div className="flex shrink-0 items-center gap-1">
                            <button
                              type="button"
                              onClick={() => void handleToggleEnabled(agent)}
                              title={agent.is_enabled ? "Disable agent" : "Enable agent"}
                              aria-label={
                                agent.is_enabled
                                  ? `Disable ${agent.name}`
                                  : `Enable ${agent.name}`
                              }
                              className="rounded-lg p-1.5 text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-surface)] hover:text-[var(--text-primary)] cursor-pointer"
                            >
                              <Power className="h-3.5 w-3.5" />
                            </button>
                            <button
                              type="button"
                              onClick={() => openEditModal(agent)}
                              title="Configure agent"
                              aria-label={`Edit ${agent.name}`}
                              className="rounded-lg p-1.5 text-[var(--text-muted)] transition-colors hover:bg-[var(--bg-surface)] hover:text-[var(--text-primary)] cursor-pointer"
                            >
                              <Pencil className="h-3.5 w-3.5" />
                            </button>
                            <button
                              type="button"
                              onClick={() => setDeletingAgent(agent)}
                              title="Delete agent"
                              aria-label={`Delete ${agent.name}`}
                              className="rounded-lg p-1.5 text-[var(--text-muted)] transition-colors hover:bg-red-500/10 hover:text-red-400 cursor-pointer"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </div>

                        {agent.enabled_tools.length > 0 && (
                          <div className="mt-3 flex flex-wrap gap-1.5">
                            {agent.enabled_tools.map((tKey) => (
                              <span
                                key={tKey}
                                className="rounded-md border border-[var(--cosmic-rim-border)] bg-[var(--bg-surface)]/80 px-2 py-0.5 text-[10px] font-medium text-[var(--text-secondary)]"
                              >
                                {tKey}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>

                      <div className="relative z-10 mt-3.5 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-divider)] pt-3 text-[11px] text-[var(--text-muted)]">
                        <div className="flex flex-wrap items-center gap-2 min-w-0 tabular-nums">
                          <span className="font-medium text-[var(--text-secondary)]">
                            {agent.execution_count} run{agent.execution_count === 1 ? "" : "s"}
                          </span>
                          <span>•</span>
                          <span className="truncate">
                            {agent.provider ?? "Auto"} / {agent.model ?? "Default"}
                          </span>
                          {agent.project_name && (
                            <span className="inline-flex items-center gap-1 text-[var(--text-secondary)] truncate">
                              <FolderKanban className="h-3 w-3 shrink-0" />
                              <span className="truncate">{agent.project_name}</span>
                            </span>
                          )}
                        </div>
                        <Button
                          type="button"
                          size="sm"
                          variant="primary"
                          onClick={() => handleSelectAgent(agent.id)}
                        >
                          <MessageSquare className="h-3 w-3" />
                          Open Chat
                        </Button>
                      </div>
                    </Card>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Tab 2: Execution History */}
          {tab === "history" && (
            <Card variant="glass" className="p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                    Execution History
                  </h2>
                  <p className="text-[11px] text-[var(--text-muted)]">
                    Inspect task inputs, provider routing, tool traces, outputs, and sanitized error details.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Dropdown
                    size="sm"
                    value={execAgentFilter}
                    onChange={setExecAgentFilter}
                    options={execAgentFilterOptions}
                  />
                  <Dropdown
                    size="sm"
                    value={execStatusFilter}
                    onChange={setExecStatusFilter}
                    options={EXEC_STATUS_OPTIONS}
                  />
                </div>
              </div>

              {filteredExecutions.length === 0 ? (
                <EmptyState
                  icon={<History className="h-5 w-5" />}
                  title="No Executions Found"
                  description="Start a conversation with an agent to record outputs, tool traces, token usage, and latency here."
                />
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-[var(--border-divider)] text-[11px] text-[var(--text-muted)]">
                        <th className="py-2 pr-3 font-medium">Agent</th>
                        <th className="py-2 pr-3 font-medium">Task Input</th>
                        <th className="py-2 pr-3 font-medium">Provider / Model</th>
                        <th className="py-2 pr-3 font-medium">Status</th>
                        <th className="py-2 pr-3 font-medium">Started</th>
                        <th className="py-2 pr-3 font-medium">Duration</th>
                        <th className="py-2 text-right font-medium">Actions</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--border-divider)]">
                      {filteredExecutions.map((ex) => (
                        <tr key={ex.id} className="hover:bg-[var(--bg-recessed)]/50">
                          <td className="py-2.5 pr-3">
                            <span className="font-medium text-[var(--text-primary)]">
                              {ex.agent_name}
                            </span>
                            <span className="block text-[10px] text-[var(--text-muted)]">
                              {ex.agent_type}
                            </span>
                          </td>
                          <td className="py-2.5 pr-3 max-w-xs">
                            <p className="truncate text-[var(--text-secondary)]">
                              {ex.task_input}
                            </p>
                            {ex.error_message && (
                              <p className="truncate text-[10px] text-red-400">
                                {ex.error_message}
                              </p>
                            )}
                          </td>
                          <td className="py-2.5 pr-3 text-[var(--text-muted)]">
                            {ex.provider ?? "Default"} /{" "}
                            {ex.logical_model ?? ex.model ?? "Default"}
                          </td>
                          <td className="py-2.5 pr-3">
                            <ExecutionStatusBadge status={ex.status} />
                          </td>
                          <td className="py-2.5 pr-3 text-[var(--text-muted)] whitespace-nowrap">
                            {formatRelativeTime(ex.started_at)}
                          </td>
                          <td className="py-2.5 pr-3 text-[var(--text-muted)] whitespace-nowrap">
                            {ex.latency_ms != null ? `${Math.round(ex.latency_ms)} ms` : "—"}
                          </td>
                          <td className="py-2.5 text-right whitespace-nowrap">
                            <div className="inline-flex items-center gap-1">
                              {ex.status === "running" && (
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="danger"
                                  onClick={() => void handleCancelFromHistory(ex.id)}
                                >
                                  Cancel
                                </Button>
                              )}
                              <Button
                                type="button"
                                size="sm"
                                variant="secondary"
                                onClick={() => setInspectingExecution(ex)}
                              >
                                <Eye className="h-3 w-3" />
                                Inspect
                              </Button>
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
          )}

          {/* Tab 3: Providers & Safe Tools */}
          {tab === "providers" && (
            <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
              <Card variant="glass" className="p-5 space-y-3">
                <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                  Registered AI Providers
                </h2>
                <div className="space-y-2.5">
                  {providers.map((p) => (
                    <div
                      key={p.id}
                      className="rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/70 p-3"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-[var(--text-primary)]">
                          {p.display_name}
                        </span>
                        <span
                          className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium ${
                            p.configured
                              ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-400"
                              : "border-zinc-500/40 bg-zinc-500/10 text-[var(--text-muted)]"
                          }`}
                        >
                          {p.configured ? (
                            <CheckCircle2 className="h-3 w-3" />
                          ) : (
                            <XCircle className="h-3 w-3" />
                          )}
                          {p.configured ? "Configured" : "Not Configured"}
                        </span>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {p.supported_capabilities.map((cap) => (
                          <TypeBadge key={cap} label={cap} />
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              </Card>

              <Card variant="glass" className="p-5 space-y-3">
                <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                  Safe Built-In Agent Tools
                </h2>
                <p className="text-[11px] text-[var(--text-muted)]">
                  All tools run inside strictly allow-listed, timeout-enforced, ownership-scoped RAIHA services without shell or arbitrary execution.
                </p>
                <div className="space-y-2.5">
                  {tools.map((tool) => (
                    <div
                      key={tool.key}
                      className="rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--bg-recessed)]/70 p-3"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold text-[var(--text-primary)]">
                          {tool.name}
                        </span>
                        <TypeBadge label={tool.key} />
                      </div>
                      <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                        {tool.description}
                      </p>
                    </div>
                  ))}
                </div>
              </Card>
            </div>
          )}
        </>
      )}

      {/* Create / Configure Modal */}
      <AgentConfigModal
        open={configOpen}
        onClose={() => setConfigOpen(false)}
        editingAgent={editingAgent}
        initialTemplate={initialTemplate}
        templates={templates}
        tools={tools}
        providers={providers}
        models={models}
        projects={projects}
        onSaveCreate={handleCreateAgent}
        onSaveUpdate={handleUpdateAgent}
      />

      {/* Execution Detail Inspector Modal */}
      <AgentExecutionModal
        execution={inspectingExecution}
        onClose={() => setInspectingExecution(null)}
        onCancelExecution={handleCancelFromHistory}
      />

      {/* Delete Confirmation Modal */}
      <Modal
        open={Boolean(deletingAgent)}
        onClose={() => setDeletingAgent(null)}
        title="Delete Agent"
        subtitle="Remove agent configuration and conversations while preserving historical execution audit records."
        maxWidthClass="max-w-md"
      >
        {deletingAgent && (
          <div className="space-y-4">
            <p className="text-xs text-[var(--text-secondary)]">
              Are you sure you want to delete{" "}
              <span className="font-semibold text-[var(--text-primary)]">
                {deletingAgent.name}
              </span>
              ? Existing execution history logs will remain available in Execution History.
            </p>
            <div className="flex items-center justify-end gap-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => setDeletingAgent(null)}
              >
                Cancel
              </Button>
              <Button
                type="button"
                variant="danger"
                size="sm"
                onClick={() => void handleConfirmDelete()}
              >
                Delete Agent
              </Button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
