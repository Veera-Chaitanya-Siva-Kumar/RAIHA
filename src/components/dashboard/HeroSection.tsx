"use client";

import React, { useSyncExternalStore } from "react";
import { useRouter } from "next/navigation";
import {
  ArrowRight,
  BarChart2,
  Calendar,
  MessageSquareText,
  Plus,
  RefreshCw,
  Upload,
} from "lucide-react";
import { CosmicPageHero } from "@/components/brand/CosmicPageHero";
import { RaihaWordmark } from "@/components/brand/RaihaWordmark";
import { Button } from "@/components/ui/Button";
import { GitHubMarkIcon } from "@/components/ui/GitHubMarkIcon";
import { useApp } from "@/context/AppContext";
import { useAuth } from "@/context/AuthContext";
import { formatCurrentHeaderDate } from "@/utils/format";

const emptySubscribe = () => () => {};

interface HeroSectionProps {
  onOpenUpload: () => void;
  onRefreshDashboard: () => void;
  isRefreshing: boolean;
}

export function HeroSection({
  onOpenUpload,
  onRefreshDashboard,
  isRefreshing,
}: HeroSectionProps) {
  const router = useRouter();
  const { user } = useAuth();
  const { setIsNewTaskModalOpen } = useApp();

  const isClient = useSyncExternalStore(
    emptySubscribe,
    () => true,
    () => false
  );
  const dateLabel = isClient ? formatCurrentHeaderDate(new Date()) : "";

  return (
    <CosmicPageHero
      title="The Arcane Intelligence Core"
      description={`Welcome back, ${
        user?.full_name ?? "Operator"
      }. Orchestrate grounded document intelligence, autonomous AI agents, repository analysis, and executive reports from a unified command layer.`}
      artwork="planetary-horizon"
      eyebrow={
        <>
          <RaihaWordmark size="sm" />
          <span className="text-[var(--border-hover)]">•</span>
          <span>Enterprise AI Operating System</span>
          {dateLabel ? (
            <>
              <span className="hidden sm:inline text-[var(--border-hover)]">•</span>
              <span className="hidden sm:inline-flex items-center gap-1.5 text-[var(--text-secondary)]">
                <Calendar className="h-3 w-3" />
                {dateLabel}
              </span>
            </>
          ) : null}
        </>
      }
      actions={
        <>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={onRefreshDashboard}
            disabled={isRefreshing}
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isRefreshing ? "animate-spin" : ""}`} />
            Refresh
          </Button>
          <Button
            type="button"
            variant="primary"
            size="sm"
            onClick={() => setIsNewTaskModalOpen(true)}
          >
            <Plus className="h-3.5 w-3.5" />
            New Project
          </Button>
        </>
      }
      footer={
        <div className="flex flex-wrap items-center gap-2.5">
          <Button
            type="button"
            variant="primary"
            size="sm"
            onClick={() => router.push("/ai-chat")}
          >
            <MessageSquareText className="h-3.5 w-3.5" />
            <span>Ask RAIHA</span>
            <ArrowRight className="h-3.5 w-3.5" />
          </Button>

          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={onOpenUpload}
          >
            <Upload className="h-3.5 w-3.5 text-[var(--text-secondary)]" />
            <span>Upload Document</span>
          </Button>

          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => router.push("/github-analysis")}
          >
            <GitHubMarkIcon className="h-3.5 w-3.5 text-[var(--text-secondary)]" />
            <span>Analyze Repository</span>
          </Button>

          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => router.push("/reports")}
          >
            <BarChart2 className="h-3.5 w-3.5 text-[var(--text-secondary)]" />
            <span>Generate Report</span>
          </Button>
        </div>
      }
    />
  );
}
