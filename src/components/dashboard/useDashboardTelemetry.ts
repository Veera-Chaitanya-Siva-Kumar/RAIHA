"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
import { fetchAgents, fetchAgentsDashboard } from "@/lib/api/agents";
import { ApiError } from "@/lib/api/client";
import {
  fetchGitHubConnection,
  fetchGitHubVulnerabilitySummary,
  fetchRegisteredGitHubRepositories,
} from "@/lib/api/github";
import { fetchKnowledgeBaseOverview } from "@/lib/api/knowledgeBase";
import { fetchReportsDashboard } from "@/lib/api/reports";
import type {
  ApiAgent,
  ApiAgentsDashboard,
  ApiGitHubConnection,
  ApiGitHubRepository,
  ApiGitHubVulnerabilitySummaryResponse,
  ApiKnowledgeBaseOverview,
  ApiReportsDashboard,
} from "@/lib/api/types";
import {
  buildDashboardActivities,
  buildDashboardGitHubSummary,
  buildDashboardSystemMetrics,
  mapLatestExecutionByAgent,
  sortDashboardAgents,
} from "@/lib/dashboard/dashboardMetrics";

export type DashboardSlice = "kb" | "agents" | "reports" | "github" | "all";

function toErrorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiError) return err.message;
  if (err instanceof Error && err.message) return err.message;
  return fallback;
}

export function useDashboardTelemetry() {
  const { isAuthenticated, isInitializing } = useAuth();
  const {
    documents,
    documentsTotal,
    projects,
    projectsTotal,
    isLoadingDocuments,
    isLoadingProjects,
    documentsError,
    projectsError,
    refreshDocuments,
    refreshProjects,
  } = useApp();

  const [kbOverview, setKbOverview] = useState<ApiKnowledgeBaseOverview | null>(null);
  const [kbLoading, setKbLoading] = useState(true);
  const [kbError, setKbError] = useState<string | null>(null);

  const [agentsDashboard, setAgentsDashboard] = useState<ApiAgentsDashboard | null>(null);
  const [agentsList, setAgentsList] = useState<ApiAgent[]>([]);
  const [agentsLoading, setAgentsLoading] = useState(true);
  const [agentsError, setAgentsError] = useState<string | null>(null);

  const [reportsDashboard, setReportsDashboard] = useState<ApiReportsDashboard | null>(null);
  const [reportsLoading, setReportsLoading] = useState(true);
  const [reportsError, setReportsError] = useState<string | null>(null);

  const [ghConnection, setGhConnection] = useState<ApiGitHubConnection | null>(null);
  const [ghRepos, setGhRepos] = useState<ApiGitHubRepository[]>([]);
  const [ghVulns, setGhVulns] = useState<ApiGitHubVulnerabilitySummaryResponse[]>([]);
  const [ghLoading, setGhLoading] = useState(true);
  const [ghError, setGhError] = useState<string | null>(null);

  const [isRefreshing, setIsRefreshing] = useState(false);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadKb = useCallback(async (markLoading = true) => {
    if (markLoading) {
      setKbLoading(true);
      setKbError(null);
    }
    try {
      const res = await fetchKnowledgeBaseOverview();
      if (mountedRef.current) {
        setKbOverview(res);
        setKbError(null);
      }
    } catch (err) {
      if (mountedRef.current) setKbError(toErrorMessage(err, "Unable to load Knowledge Base overview."));
    } finally {
      if (mountedRef.current) setKbLoading(false);
    }
  }, []);

  const loadAgents = useCallback(async (markLoading = true) => {
    if (markLoading) {
      setAgentsLoading(true);
      setAgentsError(null);
    }
    try {
      const [dash, listRes] = await Promise.all([
        fetchAgentsDashboard(),
        fetchAgents({ limit: 50, offset: 0 }),
      ]);
      if (mountedRef.current) {
        setAgentsDashboard(dash);
        setAgentsList(listRes.items);
        setAgentsError(null);
      }
    } catch (err) {
      if (mountedRef.current) setAgentsError(toErrorMessage(err, "Unable to load Agents telemetry."));
    } finally {
      if (mountedRef.current) setAgentsLoading(false);
    }
  }, []);

  const loadReports = useCallback(async (markLoading = true) => {
    if (markLoading) {
      setReportsLoading(true);
      setReportsError(null);
    }
    try {
      const res = await fetchReportsDashboard();
      if (mountedRef.current) {
        setReportsDashboard(res);
        setReportsError(null);
      }
    } catch (err) {
      if (mountedRef.current) setReportsError(toErrorMessage(err, "Unable to load Reports metrics."));
    } finally {
      if (mountedRef.current) setReportsLoading(false);
    }
  }, []);

  const loadGitHub = useCallback(async (markLoading = true) => {
    if (markLoading) {
      setGhLoading(true);
      setGhError(null);
    }
    try {
      const [conn, reposRes] = await Promise.all([
        fetchGitHubConnection(),
        fetchRegisteredGitHubRepositories(),
      ]);
      if (!mountedRef.current) return;
      setGhConnection(conn);
      setGhRepos(reposRes.items);
      setGhError(null);

      const syncedRepos = reposRes.items
        .filter((r) => Boolean(r.last_synced_at) || r.sync_status === "completed")
        .slice(0, 5);
      if (syncedRepos.length > 0) {
        const summaries = await Promise.allSettled(
          syncedRepos.map((repo) => fetchGitHubVulnerabilitySummary(repo.id))
        );
        if (!mountedRef.current) return;
        const fulfilled = summaries
          .filter(
            (r): r is PromiseFulfilledResult<ApiGitHubVulnerabilitySummaryResponse> =>
              r.status === "fulfilled"
          )
          .map((r) => r.value);
        setGhVulns(fulfilled);
      } else {
        setGhVulns([]);
      }
    } catch (err) {
      if (mountedRef.current) setGhError(toErrorMessage(err, "Unable to load GitHub Intelligence."));
    } finally {
      if (mountedRef.current) setGhLoading(false);
    }
  }, []);

  useEffect(() => {
    if (isInitializing || !isAuthenticated) return;
    let active = true;

    fetchKnowledgeBaseOverview()
      .then((res) => {
        if (active) {
          setKbOverview(res);
          setKbError(null);
        }
      })
      .catch((err) => {
        if (active) setKbError(toErrorMessage(err, "Unable to load Knowledge Base overview."));
      })
      .finally(() => {
        if (active) setKbLoading(false);
      });

    Promise.all([fetchAgentsDashboard(), fetchAgents({ limit: 50, offset: 0 })])
      .then(([dash, listRes]) => {
        if (active) {
          setAgentsDashboard(dash);
          setAgentsList(listRes.items);
          setAgentsError(null);
        }
      })
      .catch((err) => {
        if (active) setAgentsError(toErrorMessage(err, "Unable to load Agents telemetry."));
      })
      .finally(() => {
        if (active) setAgentsLoading(false);
      });

    fetchReportsDashboard()
      .then((res) => {
        if (active) {
          setReportsDashboard(res);
          setReportsError(null);
        }
      })
      .catch((err) => {
        if (active) setReportsError(toErrorMessage(err, "Unable to load Reports metrics."));
      })
      .finally(() => {
        if (active) setReportsLoading(false);
      });

    Promise.all([fetchGitHubConnection(), fetchRegisteredGitHubRepositories()])
      .then(async ([conn, reposRes]) => {
        if (!active) return;
        setGhConnection(conn);
        setGhRepos(reposRes.items);
        setGhError(null);

        const syncedRepos = reposRes.items
          .filter((r) => Boolean(r.last_synced_at) || r.sync_status === "completed")
          .slice(0, 5);
        if (syncedRepos.length > 0) {
          const summaries = await Promise.allSettled(
            syncedRepos.map((repo) => fetchGitHubVulnerabilitySummary(repo.id))
          );
          if (!active) return;
          setGhVulns(
            summaries
              .filter(
                (r): r is PromiseFulfilledResult<ApiGitHubVulnerabilitySummaryResponse> =>
                  r.status === "fulfilled"
              )
              .map((r) => r.value)
          );
        } else {
          setGhVulns([]);
        }
      })
      .catch((err) => {
        if (active) setGhError(toErrorMessage(err, "Unable to load GitHub Intelligence."));
      })
      .finally(() => {
        if (active) setGhLoading(false);
      });

    return () => {
      active = false;
    };
  }, [isInitializing, isAuthenticated]);

  const refresh = useCallback(
    async (slice: DashboardSlice = "all") => {
      setIsRefreshing(true);
      try {
        if (slice === "kb") await loadKb();
        else if (slice === "agents") await loadAgents();
        else if (slice === "reports") await loadReports();
        else if (slice === "github") await loadGitHub();
        else {
          await Promise.allSettled([
            refreshDocuments(),
            refreshProjects(),
            loadKb(),
            loadAgents(),
            loadReports(),
            loadGitHub(),
          ]);
        }
      } finally {
        if (mountedRef.current) setIsRefreshing(false);
      }
    },
    [loadAgents, loadGitHub, loadKb, loadReports, refreshDocuments, refreshProjects]
  );

  const metrics = useMemo(
    () =>
      buildDashboardSystemMetrics({
        documentsTotal: documentsError ? null : documentsTotal,
        projectsTotal: projectsError ? null : projectsTotal,
        kbOverview,
        agentsDashboard,
        reportsDashboard,
      }),
    [agentsDashboard, documentsError, documentsTotal, kbOverview, projectsError, projectsTotal, reportsDashboard]
  );

  const githubSummary = useMemo(
    () =>
      buildDashboardGitHubSummary({
        connection: ghConnection,
        repositories: ghRepos,
        vulnerabilitySummaries: ghVulns,
      }),
    [ghConnection, ghRepos, ghVulns]
  );

  const sortedAgents = useMemo(() => sortDashboardAgents(agentsList), [agentsList]);

  const latestExecutionByAgent = useMemo(
    () => mapLatestExecutionByAgent(agentsDashboard?.recent_executions ?? []),
    [agentsDashboard?.recent_executions]
  );

  const activities = useMemo(
    () =>
      buildDashboardActivities({
        documents,
        projects,
        executions: agentsDashboard?.recent_executions ?? [],
        reports: reportsDashboard?.recent_reports ?? [],
        repositories: ghRepos,
        maxItems: 8,
      }),
    [agentsDashboard?.recent_executions, documents, ghRepos, projects, reportsDashboard?.recent_reports]
  );

  return {
    metrics,
    kbOverview,
    kbLoading,
    kbError,
    agentsDashboard,
    agents: sortedAgents,
    latestExecutionByAgent,
    agentsLoading,
    agentsError,
    reportsDashboard,
    reportsLoading,
    reportsError,
    githubSummary,
    ghLoading,
    ghError,
    activities,
    isLoadingCore: isLoadingDocuments || isLoadingProjects,
    documentsError,
    projectsError,
    isRefreshing,
    refresh,
  };
}
