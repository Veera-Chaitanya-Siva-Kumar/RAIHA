"use client";

import React, { useState } from "react";
import { ActiveAgentsCard } from "@/components/dashboard/ActiveAgentsCard";
import { DocumentInsightsChart } from "@/components/dashboard/DocumentInsightsChart";
import { GitHubOverviewCard } from "@/components/dashboard/GitHubOverviewCard";
import { HeroSection } from "@/components/dashboard/HeroSection";
import { KnowledgeGrowthChart } from "@/components/dashboard/KnowledgeGrowthChart";
import { RecentActivityCard } from "@/components/dashboard/RecentActivityCard";
import { StatCards } from "@/components/dashboard/StatCards";
import { useDashboardTelemetry } from "@/components/dashboard/useDashboardTelemetry";
import { UploadModal } from "@/components/documents/UploadModal";

export default function DashboardPage() {
  const [uploadOpen, setUploadOpen] = useState(false);
  const telemetry = useDashboardTelemetry();

  return (
    <div className="space-y-5 pb-4">
      {/* A. Cosmic Control Center Hero + Shortcuts */}
      <HeroSection
        onOpenUpload={() => setUploadOpen(true)}
        onRefreshDashboard={() => void telemetry.refresh("all")}
        isRefreshing={telemetry.isRefreshing}
      />

      {/* B. Live System Metrics (6 real backend KPIs) */}
      <StatCards
        metrics={telemetry.metrics}
        kbLoading={telemetry.kbLoading}
        kbError={telemetry.kbError}
        agentsLoading={telemetry.agentsLoading}
        agentsError={telemetry.agentsError}
        reportsLoading={telemetry.reportsLoading}
        reportsError={telemetry.reportsError}
      />

      {/* C. Knowledge Overview & Corpus Growth */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div className="xl:col-span-5">
          <DocumentInsightsChart
            kbOverview={telemetry.kbOverview}
            loading={telemetry.kbLoading}
            error={telemetry.kbError}
            onRetry={() => void telemetry.refresh("kb")}
          />
        </div>
        <div className="xl:col-span-7">
          <KnowledgeGrowthChart />
        </div>
      </div>

      {/* D, E, F. Workspace Agents, Recent Activity & GitHub Intelligence */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <ActiveAgentsCard
          agents={telemetry.agents}
          dashboard={telemetry.agentsDashboard}
          latestExecutionByAgent={telemetry.latestExecutionByAgent}
          loading={telemetry.agentsLoading}
          error={telemetry.agentsError}
          onRetry={() => void telemetry.refresh("agents")}
        />
        <RecentActivityCard
          activities={telemetry.activities}
          loading={telemetry.isLoadingCore || telemetry.agentsLoading || telemetry.reportsLoading}
        />
        <GitHubOverviewCard
          summary={telemetry.githubSummary}
          loading={telemetry.ghLoading}
          error={telemetry.ghError}
          onRetry={() => void telemetry.refresh("github")}
        />
      </div>

      <UploadModal open={uploadOpen} onClose={() => setUploadOpen(false)} />
    </div>
  );
}
