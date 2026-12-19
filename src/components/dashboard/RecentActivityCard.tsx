"use client";

import React from "react";
import Link from "next/link";
import {
  Activity,
  BarChart2,
  Database,
  FileText,
  Folder,
  MessageSquareText,
} from "lucide-react";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { GitHubMarkIcon } from "@/components/ui/GitHubMarkIcon";
import { Skeleton } from "@/components/ui/Skeleton";
import type { ActivityItem } from "@/types";

function ActivityIcon({ iconKey }: { iconKey: ActivityItem["iconKey"] }) {
  const cls = "h-4 w-4 text-[var(--text-secondary)]";
  switch (iconKey) {
    case "document":
      return <FileText className={cls} />;
    case "project":
      return <Folder className={cls} />;
    case "github":
      return <GitHubMarkIcon className={cls} />;
    case "report":
      return <BarChart2 className={cls} />;
    case "database":
      return <Database className={cls} />;
    case "chat":
      return <MessageSquareText className={cls} />;
  }
}

interface RecentActivityCardProps {
  activities: ActivityItem[];
  loading: boolean;
}

export function RecentActivityCard({ activities, loading }: RecentActivityCardProps) {
  return (
    <Card variant="glass" className="flex h-full flex-col p-5">
      <div className="mb-3.5 flex items-center justify-between gap-2">
        <div>
          <h2 className="text-[15px] font-semibold text-[var(--text-strong)]">
            Recent Activity
          </h2>
          <p className="text-[11px] text-[var(--text-muted)]">
            Live documents, projects, agents, reports &amp; repo syncs
          </p>
        </div>
        <Link
          href="/documents"
          className="text-xs font-medium text-[var(--text-muted)] transition-colors hover:text-[var(--text-primary)]"
        >
          View Docs
        </Link>
      </div>

      {loading && activities.length === 0 ? (
        <div className="space-y-3 flex-1">
          <Skeleton className="h-11 w-full" />
          <Skeleton className="h-11 w-full" />
          <Skeleton className="h-11 w-full" />
          <Skeleton className="h-11 w-full" />
        </div>
      ) : activities.length === 0 ? (
        <div className="flex-1 flex flex-col justify-center">
          <EmptyState
            title="No recorded workspace activity"
            description="Upload a document, run an agent, generate a report, or sync a GitHub repository to view live activity."
            icon={<Activity className="h-5 w-5" />}
          />
        </div>
      ) : (
        <div className="flex-1 space-y-2">
          {activities.slice(0, 6).map((item) => (
            <div
              key={item.id}
              className="flex items-center justify-between gap-3 rounded-xl border border-transparent px-2.5 py-2 transition-colors hover:border-[var(--cosmic-rim-border)] hover:bg-[var(--bg-surface)]/55"
            >
              <div className="flex items-center gap-3 min-w-0">
                <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--bg-surface)]">
                  <ActivityIcon iconKey={item.iconKey} />
                </div>
                <div className="min-w-0">
                  <p className="truncate text-[13px] font-medium text-[var(--text-primary)]">
                    {item.title}
                  </p>
                  <p className="truncate text-[11px] text-[var(--text-muted)]">
                    {item.description}
                  </p>
                </div>
              </div>

              <span className="shrink-0 text-[11px] text-[var(--text-muted)] tabular-nums">
                {item.timestamp}
              </span>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}
