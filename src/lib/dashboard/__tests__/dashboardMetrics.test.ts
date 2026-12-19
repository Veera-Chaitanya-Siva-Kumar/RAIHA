import test from "node:test";
import assert from "node:assert/strict";

import {
  buildDashboardActivities,
  buildDashboardGitHubSummary,
  buildDashboardSystemMetrics,
  mapLatestExecutionByAgent,
} from "../dashboardMetrics";

test("buildDashboardSystemMetrics uses actual backend counters and avoids placeholder fallbacks", () => {
  const metrics = buildDashboardSystemMetrics({
    documentsTotal: 3,
    projectsTotal: 2,
    kbOverview: {
      total_documents: 3,
      indexed_documents: 3,
      extracted_documents: 3,
      processing_documents: 0,
      failed_documents: 0,
      total_chunks: 25,
      embedded_chunks: 25,
      total_jobs: 6,
      queued_jobs: 0,
      processing_jobs: 0,
      completed_jobs: 6,
      failed_jobs: 0,
      last_indexed_at: "2026-12-13T10:00:00Z",
      last_extracted_at: "2026-12-13T09:59:00Z",
      embedding_enabled: true,
      embedding_provider: "gemini",
      embedding_model: "gemini-embedding-001",
      embedding_dimensions: 1536,
      embedding_batch_size: 32,
      embedding_provider_configured: true,
      qdrant_status: "healthy",
      qdrant_detail: "OK",
      collections_count: 1,
      collection_name: "raiha_chunks_1536",
      collection_exists: true,
      collection_compatible: true,
      collection_points_count: 25,
      collection_indexed_vectors_count: 25,
      user_vectors_count: 25,
    },
    agentsDashboard: {
      total_agents: 4,
      active_agents: 3,
      disabled_agents: 1,
      total_executions: 12,
      successful_executions: 11,
      failed_executions: 1,
      cancelled_executions: 0,
      running_executions: 1,
      available_providers: 4,
      configured_providers: 1,
      recent_executions: [],
    },
    reportsDashboard: {
      total_reports: 5,
      completed_reports: 4,
      failed_reports: 1,
      generating_reports: 0,
      last_generated_at: "2026-12-13T11:00:00Z",
      by_category: [],
      categories: [],
      recent_reports: [],
    },
  });

  assert.equal(metrics.totalDocuments, 3);
  assert.equal(metrics.indexedDocuments, 3);
  assert.equal(metrics.knowledgeChunks, 25);
  assert.equal(metrics.embeddedChunks, 25);
  assert.equal(metrics.activeAgents, 3);
  assert.equal(metrics.totalAgents, 4);
  assert.equal(metrics.runningExecutions, 1);
  assert.equal(metrics.totalProjects, 2);
  assert.equal(metrics.generatedReports, 5);
  assert.equal(metrics.completedReports, 4);

  const partial = buildDashboardSystemMetrics({
    documentsTotal: null,
    projectsTotal: 2,
    kbOverview: null,
    agentsDashboard: null,
    reportsDashboard: null,
  });
  assert.equal(partial.knowledgeChunks, null);
  assert.equal(partial.activeAgents, null);
  assert.equal(partial.totalProjects, 2);
});

test("buildDashboardGitHubSummary omits security numbers when no repo is scanned yet", () => {
  const summary = buildDashboardGitHubSummary({
    connection: {
      connected: true,
      github_username: "octocat",
      github_user_id: 1,
      avatar_url: null,
      auth_provider: "github_app",
      installation_id: 99,
      permissions: {},
      connected_at: "2026-12-10T10:00:00Z",
      token_expires_at: null,
      reconnect_required: false,
      app_install_url: null,
    },
    repositories: [
      {
        id: "r1",
        github_repo_id: 10,
        full_name: "org/repo",
        owner_login: "org",
        name: "repo",
        description: null,
        html_url: "https://github.com/org/repo",
        default_branch: "main",
        is_private: true,
        primary_language: "TypeScript",
        visibility: "private",
        is_accessible: true,
        sync_status: "completed",
        last_synced_at: "2026-12-12T10:00:00Z",
        created_at: "2026-12-10T10:00:00Z",
        updated_at: "2026-12-12T10:00:00Z",
      },
    ],
    vulnerabilitySummaries: [],
  });

  assert.equal(summary.syncedRepositoriesCount, 1);
  assert.equal(summary.lastSyncedAt, "2026-12-12T10:00:00Z");
  assert.equal(summary.totalVulnerabilityFindings, null);
  assert.equal(summary.scannedReposCount, 0);
});

test("buildDashboardActivities merges and sorts real backend events newest-first", () => {
  const activities = buildDashboardActivities({
    documents: [
      {
        id: "d1",
        name: "spec.pdf",
        serverFilename: "spec.pdf",
        type: "PDF",
        mimeType: "application/pdf",
        project: "Core",
        projectId: "p1",
        sizeBytes: 1000,
        sizeLabel: "1 KB",
        uploadedAt: "2h ago",
        uploadedTimestamp: Date.parse("2026-12-12T08:00:00Z"),
        processingStatus: "completed",
        embeddingStatus: "completed",
        embeddedModel: "gemini-embedding-001",
        embeddedDimensions: 1536,
        embeddedAt: "2026-12-12T08:01:00Z",
        embeddingErrorCode: null,
      },
    ],
    projects: [],
    executions: [
      {
        id: "e1",
        agent_id: "a1",
        owner_id: "u1",
        project_id: null,
        document_id: null,
        agent_name: "RAG Agent",
        agent_type: "rag",
        task_input: "Check status",
        status: "completed",
        provider: "gemini",
        model: "gemini-3.5-flash-lite",
        logical_model: "gemini-3.5-flash-lite",
        used_rag: true,
        grounding_status: "grounded",
        tools_used: [],
        output_text: "Done",
        citations: [],
        tool_trace: [],
        token_usage: {},
        latency_ms: 900,
        error_code: null,
        error_message: null,
        started_at: "2026-12-12T10:00:00Z",
        completed_at: "2026-12-12T10:00:02Z",
        created_at: "2026-12-12T10:00:00Z",
      },
    ],
    reports: [
      {
        id: "rep1",
        owner_id: "u1",
        project_id: null,
        project_name: null,
        document_id: null,
        document_name: null,
        document_ids: [],
        document_names: [],
        title: "Security Audit",
        category: "technical_report",
        status: "completed",
        instructions: "Summarize",
        content_markdown: "# Audit",
        citations: [],
        used_rag: true,
        grounding_status: "grounded",
        provider: "gemini",
        model: "gemini-3.5-flash-lite",
        logical_model: "gemini-3.5-flash-lite",
        token_usage: {},
        latency_ms: 2100,
        error_code: null,
        error_message: null,
        generated_at: "2026-12-12T11:00:00Z",
        created_at: "2026-12-12T11:00:00Z",
        updated_at: "2026-12-12T11:00:00Z",
      },
    ],
    repositories: [],
  });

  assert.equal(activities.length, 3);
  assert.equal(activities[0].id, "rep-rep1");
  assert.equal(activities[1].id, "exec-e1");
  assert.equal(activities[2].id, "doc-d1");

  const latestMap = mapLatestExecutionByAgent([
    {
      id: "old",
      agent_id: "a1",
      owner_id: "u1",
      project_id: null,
      document_id: null,
      agent_name: "RAG",
      agent_type: "rag",
      task_input: "t",
      status: "failed",
      provider: null,
      model: null,
      logical_model: null,
      used_rag: false,
      grounding_status: null,
      tools_used: [],
      output_text: null,
      citations: [],
      tool_trace: [],
      token_usage: {},
      latency_ms: null,
      error_code: null,
      error_message: null,
      started_at: "2026-12-12T08:00:00Z",
      completed_at: "2026-12-12T08:01:00Z",
      created_at: "2026-12-12T08:00:00Z",
    },
    {
      id: "new",
      agent_id: "a1",
      owner_id: "u1",
      project_id: null,
      document_id: null,
      agent_name: "RAG",
      agent_type: "rag",
      task_input: "t",
      status: "completed",
      provider: null,
      model: null,
      logical_model: null,
      used_rag: false,
      grounding_status: null,
      tools_used: [],
      output_text: null,
      citations: [],
      tool_trace: [],
      token_usage: {},
      latency_ms: null,
      error_code: null,
      error_message: null,
      started_at: "2026-12-12T10:00:00Z",
      completed_at: "2026-12-12T10:01:00Z",
      created_at: "2026-12-12T10:00:00Z",
    },
  ]);
  assert.equal(latestMap.get("a1")?.status, "completed");
});
