"use client";

import React, { useMemo, useSyncExternalStore } from "react";
import {
  BarChart2,
  CheckCircle2,
  Database,
  FileText,
  Folder,
  Waypoints,
} from "lucide-react";
import { Card } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";
import { useApp } from "@/context/AppContext";
import type { DashboardSystemMetrics } from "@/lib/dashboard/dashboardMetrics";

const emptySubscribe = () => () => {};
let clientMountNow: number | null = null;
function getClientNowSnapshot(): number {
  clientMountNow ??= Date.now();
  return clientMountNow;
}
function getServerNowSnapshot(): number {
  return 0;
}

interface StatCardsProps {
  metrics: DashboardSystemMetrics;
  kbLoading: boolean;
  kbError: string | null;
  agentsLoading: boolean;
  agentsError: string | null;
  reportsLoading: boolean;
  reportsError: string | null;
}

export function StatCards({
  metrics,
  kbLoading,
  kbError,
  agentsLoading,
  agentsError,
  reportsLoading,
  reportsError,
}: StatCardsProps) {
  const {
    documents,
    projects,
    isLoadingDocuments,
    isLoadingProjects,
    documentsError,
    projectsError,
  } = useApp();

  const mountNow = useSyncExternalStore(
    emptySubscribe,
    getClientNowSnapshot,
    getServerNowSnapshot
  );

  const docsThisWeek = useMemo(() => {
    if (mountNow === 0) return 0;
    const weekAgo = mountNow - 7 * 24 * 60 * 60 * 1000;
    return documents.filter((d) => d.uploadedTimestamp >= weekAgo).length;
  }, [documents, mountNow]);

  const projectSummary = useMemo(() => {
    if (projectsError) return "Unavailable";
    if (projects.length === 0) return "No projects created";
    return projects
      .slice(0, 2)
      .map((p) => p.name)
      .join(", ");
  }, [projects, projectsError]);

  const cards = [
    {
      id: "total-documents",
      label: "Total Documents",
      value: metrics.totalDocuments,
      loading: kbLoading && isLoadingDocuments && metrics.totalDocuments === null,
      error: kbError && documentsError,
      highlight: docsThisWeek > 0 ? `+${docsThisWeek}` : undefined,
      subText:
        kbError && documentsError
          ? "Metrics unavailable"
          : docsThisWeek > 0
            ? "uploaded this week"
            : "Workspace library",
      icon: <FileText className="h-4 w-4 text-[var(--text-primary)]" strokeWidth={1.8} />,
    },
    {
      id: "indexed-documents",
      label: "Indexed Documents",
      value: metrics.indexedDocuments,
      loading: kbLoading && metrics.indexedDocuments === null,
      error: Boolean(kbError),
      subText: kbError
        ? "Knowledge index unavailable"
        : metrics.totalDocuments !== null && metrics.indexedDocuments !== null
          ? `${metrics.totalDocuments > 0 ? Math.round((metrics.indexedDocuments / metrics.totalDocuments) * 100) : 0}% RAG-ready`
          : "Vectorized corpus",
      icon: <CheckCircle2 className="h-4 w-4 text-[var(--text-primary)]" strokeWidth={1.8} />,
    },
    {
      id: "knowledge-chunks",
      label: "Knowledge Chunks",
      value: metrics.knowledgeChunks,
      loading: kbLoading && metrics.knowledgeChunks === null,
      error: Boolean(kbError),
      subText: kbError
        ? "Chunk store unavailable"
        : metrics.embeddedChunks !== null
          ? `${metrics.embeddedChunks.toLocaleString()} embedded vectors`
          : "Extracted segments",
      icon: <Database className="h-4 w-4 text-[var(--text-primary)]" strokeWidth={1.8} />,
    },
    {
      id: "active-agents",
      label: "Active Agents",
      value: metrics.activeAgents,
      loading: agentsLoading && metrics.activeAgents === null,
      error: Boolean(agentsError),
      subText: agentsError
        ? "Agents API unavailable"
        : metrics.totalAgents !== null
          ? `${metrics.totalAgents} configured • ${metrics.runningExecutions ?? 0} running`
          : "Enabled assistants",
      icon: <Waypoints className="h-4 w-4 text-[var(--text-primary)]" strokeWidth={1.8} />,
    },
    {
      id: "total-projects",
      label: "Total Projects",
      value: metrics.totalProjects,
      loading: isLoadingProjects && metrics.totalProjects === null,
      error: Boolean(projectsError),
      subText: projectSummary,
      icon: <Folder className="h-4 w-4 text-[var(--text-primary)]" strokeWidth={1.8} />,
    },
    {
      id: "generated-reports",
      label: "Generated Reports",
      value: metrics.generatedReports,
      loading: reportsLoading && metrics.generatedReports === null,
      error: Boolean(reportsError),
      subText: reportsError
        ? "Reports API unavailable"
        : metrics.completedReports !== null
          ? `${metrics.completedReports} completed`
          : "Deliverables",
      icon: <BarChart2 className="h-4 w-4 text-[var(--text-primary)]" strokeWidth={1.8} />,
    },
  ];

  return (
    <section
      aria-label="Workspace key metrics"
      className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6"
    >
      {cards.map((stat) => (
        <Card
          key={stat.id}
          variant="interactive"
          className="flex flex-col justify-between gap-2.5 p-4"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)] truncate">
              {stat.label}
            </span>
            <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--bg-surface)]">
              {stat.icon}
            </div>
          </div>

          {stat.loading ? (
            <div className="space-y-1.5 pt-1">
              <Skeleton className="h-7 w-16" />
              <Skeleton className="h-3.5 w-24" />
            </div>
          ) : (
            <div>
              <p
                className={`text-[24px] font-semibold leading-tight tracking-tight tabular-nums ${
                  stat.error ? "text-[var(--text-muted)]" : "text-[var(--text-strong)]"
                }`}
              >
                {stat.value !== null ? stat.value.toLocaleString() : "—"}
              </p>
              <p className="mt-1 truncate text-[11px] text-[var(--text-muted)]">
                {stat.highlight ? (
                  <>
                    <span className="font-medium text-[#10B981]">
                      {stat.highlight}
                    </span>{" "}
                    <span>{stat.subText}</span>
                  </>
                ) : (
                  stat.subText
                )}
              </p>
            </div>
          )}
        </Card>
      ))}
    </section>
  );
}
