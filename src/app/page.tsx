"use client";

import React, { useState, useSyncExternalStore } from "react";
import { Calendar, Plus } from "lucide-react";
import { ActiveAgentsCard } from "@/components/dashboard/ActiveAgentsCard";
import { DocumentInsightsChart } from "@/components/dashboard/DocumentInsightsChart";
import { HeroSection } from "@/components/dashboard/HeroSection";
import { KnowledgeGrowthChart } from "@/components/dashboard/KnowledgeGrowthChart";
import { RecentActivityCard } from "@/components/dashboard/RecentActivityCard";
import { StatCards } from "@/components/dashboard/StatCards";
import { UploadModal } from "@/components/documents/UploadModal";
import { Button } from "@/components/ui/Button";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
import { formatCurrentHeaderDate } from "@/utils/format";

const emptySubscribe = () => () => {};

export default function DashboardPage() {
  const { user } = useAuth();
  const { setIsNewTaskModalOpen } = useApp();
  const [uploadOpen, setUploadOpen] = useState(false);
  const isClient = useSyncExternalStore(
    emptySubscribe,
    () => true,
    () => false
  );
  const dateLabel = isClient
    ? formatCurrentHeaderDate(new Date())
    : "Thu, 10 Dec 2026";

  return (
    <div className="space-y-5">
      {/* Page Header Row */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-[24px] sm:text-[26px] font-semibold tracking-tight text-[var(--text-primary)]">
            Welcome back, {user?.full_name ?? "Developer"}
          </h1>
          <p className="mt-0.5 text-[13.5px] text-[var(--text-muted)]">
            Let&apos;s build, analyze and automate with RAIHA.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="inline-flex h-10 items-center gap-2.5 rounded-[10px] border border-[var(--border-default)] bg-[var(--bg-card)] px-4 text-[13px] font-medium text-[var(--text-secondary)]">
            <Calendar className="h-4 w-4 text-[var(--text-body)]" />
            <span>{dateLabel}</span>
          </div>

          <Button
            variant="primary"
            onClick={() => setIsNewTaskModalOpen(true)}
          >
            <Plus className="h-4 w-4" />
            <span>New Project</span>
          </Button>
        </div>
      </div>

      {/* 4 KPI Stat Cards */}
      <StatCards />

      {/* Hero Section + Recent Activity */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div className="xl:col-span-8">
          <HeroSection onOpenUpload={() => setUploadOpen(true)} />
        </div>
        <div className="xl:col-span-4">
          <RecentActivityCard />
        </div>
      </div>

      {/* Bottom 3 Analytics & Agents Cards */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[1fr_1.45fr_1.05fr]">
        <DocumentInsightsChart />
        <KnowledgeGrowthChart />
        <ActiveAgentsCard />
      </div>

      <UploadModal open={uploadOpen} onClose={() => setUploadOpen(false)} />
    </div>
  );
}
