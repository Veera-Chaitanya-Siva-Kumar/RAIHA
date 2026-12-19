"use client";

import React from "react";
import Link from "next/link";
import {
  AlertCircle,
  ArrowUpRight,
  BarChart2,
  Bot,
  Database,
  MessageSquareText,
  Plus,
  RefreshCw,
  Waypoints,
} from "lucide-react";
import { CosmicBackdrop } from "@/components/brand/CosmicBackdrop";
import { StatusPill, TypeBadge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import type { ApiAgent, ApiAgentExecution, ApiAgentsDashboard } from "@/lib/api/types";

function AgentTypeIcon({ agentType }: { agentType: string }) {
  const cls = "h-4 w-4 text-[var(--text-secondary)]";
  const key = agentType.toLowerCase();
  if (key.includes("rag") || key.includes("research")) {
    return <MessageSquareText className={cls} />;
  }
  if (key.includes("analysis") || key.includes("code")) {
    return <Database className={cls} />;
  }
  if (key.includes("report") || key.includes("summar")) {
    return <BarChart2 className={cls} />;
  }
  if (key.includes("triage")) {
    return <Waypoints className={cls} />;
  }
  return <Bot className={cls} />;
}

function executionTone(status: string): "success" | "warning" | "danger" | "info" | "neutral" {
  switch (status) {
    case "completed":
      return "success";
    case "running":
      return "info";
    case "failed":
      return "danger";
    case "cancelled":
      return "warning";
    default:
      return "neutral";
  }
}

interface ActiveAgentsCardProps {
  agents: ApiAgent[];
  dashboard: ApiAgentsDashboard | null;
  latestExecutionByAgent: Map<string, ApiAgentExecution>;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
}

export function ActiveAgentsCard({
  agents,
  dashboard,
  latestExecutionByAgent,
  loading,
  error,
  onRetry,
}: ActiveAgentsCardProps) {
  return (
    <Card variant="glass" className="relative flex h-full flex-col overflow-hidden p-5">
      <CosmicBackdrop variant="saturn-rings" placement="corner" withFlares={false} />

      <div className="relative z-10 mb-3.5 flex items-center justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-[15px] font-semibold text-[var(--text-strong)]">
              Workspace Agents
            </h2>
            {dashboard && (
              <TypeBadge
                label={`${dashboard.active_agents}/${dashboard.total_agents} Enabled`}
              />
            )}
          </div>
          <p className="text-[11px] text-[var(--text-muted)]">
            {dashboard
              ? `${dashboard.running_executions} running • ${dashboard.total_executions} total executions`
              : "Configured conversational & RAG agents"}
          </p>
        </div>

        <Link
          href="/agents"
          className="text-xs font-medium text-[var(--text-muted)] transition-colors hover:text-[var(--text-primary)]"
        >
          Manage
        </Link>
      </div>

      <div className="relative z-10 flex-1">
        {loading && agents.length === 0 ? (
          <div className="space-y-3">
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-14 w-full" />
          </div>
        ) : error && agents.length === 0 ? (
          <div className="flex flex-col items-center justify-center rounded-xl border border-[#EF4444]/35 bg-[#EF4444]/8 p-5 text-center">
            <AlertCircle className="h-5 w-5 text-[#EF4444]" />
            <p className="mt-2 text-xs font-medium text-[var(--text-primary)]">
              Unable to load agents
            </p>
            <p className="mt-1 text-[11px] text-[var(--text-muted)]">{error}</p>
            <Button variant="secondary" size="sm" className="mt-3" onClick={onRetry}>
              <RefreshCw className="h-3.5 w-3.5" />
              Retry
            </Button>
          </div>
        ) : agents.length === 0 ? (
          <EmptyState
            title="No custom agents yet"
            description="Create a workspace agent or customize a template in the Agents workspace."
            icon={<Bot className="h-5 w-5" />}
            action={
              <Link href="/agents">
                <Button variant="primary" size="sm">
                  <Plus className="h-3.5 w-3.5" />
                  Create Agent
                </Button>
              </Link>
            }
          />
        ) : (
          <div className="space-y-2.5">
            {agents.slice(0, 4).map((agent) => {
              const latestExec = latestExecutionByAgent.get(agent.id);
              return (
                <Link
                  key={agent.id}
                  href={`/agents?agent=${encodeURIComponent(agent.id)}`}
                  className="group flex items-center justify-between gap-3 rounded-xl border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-3 py-2.5 backdrop-blur-sm transition-all duration-150 hover:border-[var(--cosmic-rim-hover)] hover:bg-[var(--bg-surface)]/80"
                >
                  <div className="flex items-center gap-3 min-w-0">
                    <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--bg-surface)]">
                      <AgentTypeIcon agentType={agent.agent_type} />
                    </div>
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <p className="truncate text-[13px] font-medium text-[var(--text-strong)]">
                          {agent.name}
                        </p>
                        <ArrowUpRight className="h-3 w-3 shrink-0 text-[var(--text-muted)] opacity-0 transition-opacity group-hover:opacity-100" />
                      </div>
                      <p className="mt-0.5 truncate text-[11px] text-[var(--text-muted)] tabular-nums">
                        {agent.agent_type} • {agent.execution_count} run
                        {agent.execution_count === 1 ? "" : "s"}
                      </p>
                    </div>
                  </div>

                  <div className="flex shrink-0 flex-col items-end gap-1">
                    <StatusPill
                      dot
                      tone={agent.is_enabled ? "success" : "warning"}
                      label={agent.is_enabled ? "Enabled" : "Disabled"}
                    />
                    {latestExec ? (
                      <StatusPill
                        tone={executionTone(latestExec.status)}
                        label={`Last: ${latestExec.status}`}
                        className="text-[10px] py-0"
                      />
                    ) : null}
                  </div>
                </Link>
              );
            })}
          </div>
        )}
      </div>
    </Card>
  );
}
