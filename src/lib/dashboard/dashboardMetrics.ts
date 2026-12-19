import type {
  ApiAgent,
  ApiAgentExecution,
  ApiAgentsDashboard,
  ApiGitHubConnection,
  ApiGitHubRepository,
  ApiGitHubVulnerabilitySummaryResponse,
  ApiKnowledgeBaseOverview,
  ApiReport,
  ApiReportsDashboard,
} from "@/lib/api/types";
import type { ActivityItem, DocumentItem, ProjectItem } from "@/types";
import { formatRelativeTime } from "@/utils/format";

export interface DashboardGitHubSummary {
  connection: ApiGitHubConnection | null;
  repositories: ApiGitHubRepository[];
  syncedRepositoriesCount: number;
  lastSyncedAt: string | null;
  scannedReposCount: number;
  totalVulnerabilityFindings: number | null;
  criticalHighFindings: number | null;
}

export interface DashboardSystemMetrics {
  totalDocuments: number | null;
  indexedDocuments: number | null;
  knowledgeChunks: number | null;
  embeddedChunks: number | null;
  activeAgents: number | null;
  totalAgents: number | null;
  runningExecutions: number | null;
  totalProjects: number | null;
  generatedReports: number | null;
  completedReports: number | null;
}

export function buildDashboardSystemMetrics(params: {
  documentsTotal: number | null;
  projectsTotal: number | null;
  kbOverview: ApiKnowledgeBaseOverview | null;
  agentsDashboard: ApiAgentsDashboard | null;
  reportsDashboard: ApiReportsDashboard | null;
}): DashboardSystemMetrics {
  const { documentsTotal, projectsTotal, kbOverview, agentsDashboard, reportsDashboard } =
    params;

  return {
    totalDocuments: kbOverview ? kbOverview.total_documents : documentsTotal,
    indexedDocuments: kbOverview ? kbOverview.indexed_documents : null,
    knowledgeChunks: kbOverview ? kbOverview.total_chunks : null,
    embeddedChunks: kbOverview ? kbOverview.embedded_chunks : null,
    activeAgents: agentsDashboard ? agentsDashboard.active_agents : null,
    totalAgents: agentsDashboard ? agentsDashboard.total_agents : null,
    runningExecutions: agentsDashboard ? agentsDashboard.running_executions : null,
    totalProjects: projectsTotal,
    generatedReports: reportsDashboard ? reportsDashboard.total_reports : null,
    completedReports: reportsDashboard ? reportsDashboard.completed_reports : null,
  };
}

export function buildDashboardGitHubSummary(params: {
  connection: ApiGitHubConnection | null;
  repositories: ApiGitHubRepository[];
  vulnerabilitySummaries: ApiGitHubVulnerabilitySummaryResponse[];
}): DashboardGitHubSummary {
  const { connection, repositories, vulnerabilitySummaries } = params;

  let syncedCount = 0;
  let latestSyncTs = 0;
  let lastSyncedAt: string | null = null;

  for (const repo of repositories) {
    if (repo.last_synced_at) {
      syncedCount += 1;
      const ts = Date.parse(repo.last_synced_at) || 0;
      if (ts > latestSyncTs) {
        latestSyncTs = ts;
        lastSyncedAt = repo.last_synced_at;
      }
    }
  }

  const scannedSummaries = vulnerabilitySummaries.filter((s) => s.scanned);
  const totalFindings =
    scannedSummaries.length > 0
      ? scannedSummaries.reduce((acc, s) => acc + (s.total_findings_count ?? 0), 0)
      : null;
  const criticalHigh =
    scannedSummaries.length > 0
      ? scannedSummaries.reduce(
          (acc, s) =>
            acc +
            (s.severity_counts?.critical ?? 0) +
            (s.severity_counts?.high ?? 0),
          0
        )
      : null;

  return {
    connection,
    repositories,
    syncedRepositoriesCount: syncedCount,
    lastSyncedAt,
    scannedReposCount: scannedSummaries.length,
    totalVulnerabilityFindings: totalFindings,
    criticalHighFindings: criticalHigh,
  };
}

export function mapLatestExecutionByAgent(
  executions: ApiAgentExecution[]
): Map<string, ApiAgentExecution> {
  const map = new Map<string, ApiAgentExecution>();
  for (const exec of executions) {
    if (!exec.agent_id) continue;
    const existing = map.get(exec.agent_id);
    if (!existing) {
      map.set(exec.agent_id, exec);
      continue;
    }
    const existingTs = Date.parse(existing.completed_at ?? existing.started_at) || 0;
    const candidateTs = Date.parse(exec.completed_at ?? exec.started_at) || 0;
    if (candidateTs > existingTs) {
      map.set(exec.agent_id, exec);
    }
  }
  return map;
}

export function sortDashboardAgents(agents: ApiAgent[]): ApiAgent[] {
  return [...agents].sort((a, b) => {
    if (a.is_enabled !== b.is_enabled) return a.is_enabled ? -1 : 1;
    const aExec = Date.parse(a.last_executed_at ?? a.updated_at) || 0;
    const bExec = Date.parse(b.last_executed_at ?? b.updated_at) || 0;
    return bExec - aExec;
  });
}

export function buildDashboardActivities(params: {
  documents: DocumentItem[];
  projects: ProjectItem[];
  executions: ApiAgentExecution[];
  reports: ApiReport[];
  repositories: ApiGitHubRepository[];
  maxItems?: number;
}): ActivityItem[] {
  const {
    documents,
    projects,
    executions,
    reports,
    repositories,
    maxItems = 8,
  } = params;

  const events: Array<{ sortTs: number; item: ActivityItem }> = [];

  for (const doc of documents) {
    const statusLabel = doc.embeddingStatus === "completed" ? "indexed" : doc.processingStatus;
    events.push({
      sortTs: doc.uploadedTimestamp || 0,
      item: {
        id: `doc-${doc.id}`,
        title: doc.name,
        description: `Document ${statusLabel} (${doc.type})`,
        timestamp: doc.uploadedAt,
        iconKey: "document",
      },
    });
  }

  for (const proj of projects) {
    const rawIso = proj.updatedAt || proj.createdAt;
    const ts = Date.parse(rawIso) || 0;
    events.push({
      sortTs: ts,
      item: {
        id: `proj-${proj.id}`,
        title: proj.name,
        description: `Project updated (${proj.documentCount} doc${proj.documentCount === 1 ? "" : "s"})`,
        timestamp: rawIso ? formatRelativeTime(rawIso) : "Just now",
        iconKey: "project",
      },
    });
  }

  for (const exec of executions) {
    const rawIso = exec.completed_at || exec.started_at;
    const ts = Date.parse(rawIso) || 0;
    const preview = exec.task_input?.trim()
      ? ` — ${exec.task_input.trim().slice(0, 44)}${exec.task_input.trim().length > 44 ? "..." : ""}`
      : "";
    events.push({
      sortTs: ts,
      item: {
        id: `exec-${exec.id}`,
        title: exec.agent_name,
        description: `Execution ${exec.status}${preview}`,
        timestamp: formatRelativeTime(rawIso),
        iconKey: "chat",
      },
    });
  }

  for (const rep of reports) {
    const rawIso = rep.updated_at || rep.created_at;
    const ts = Date.parse(rawIso) || 0;
    events.push({
      sortTs: ts,
      item: {
        id: `rep-${rep.id}`,
        title: rep.title,
        description: `Report ${rep.status}`,
        timestamp: formatRelativeTime(rawIso),
        iconKey: "report",
      },
    });
  }

  for (const repo of repositories) {
    if (!repo.last_synced_at) continue;
    const ts = Date.parse(repo.last_synced_at) || 0;
    events.push({
      sortTs: ts,
      item: {
        id: `repo-${repo.id}`,
        title: repo.full_name,
        description: `GitHub sync ${repo.sync_status ?? "updated"}`,
        timestamp: formatRelativeTime(repo.last_synced_at),
        iconKey: "github",
      },
    });
  }

  return events
    .filter((entry) => entry.sortTs > 0)
    .sort((a, b) => b.sortTs - a.sortTs)
    .slice(0, maxItems)
    .map((entry) => entry.item);
}
