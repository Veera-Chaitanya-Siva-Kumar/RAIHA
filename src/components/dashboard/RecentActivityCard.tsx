"use client";

import React from "react";
import Link from "next/link";
import {
  BarChart2,
  Database,
  FileText,
  Folder,
  MessageSquareText,
} from "lucide-react";
import { Card } from "@/components/ui/Card";
import { GitHubMarkIcon } from "@/components/ui/GitHubMarkIcon";
import { Skeleton } from "@/components/ui/Skeleton";
import { useApp } from "@/context/AppContext";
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

export function RecentActivityCard() {
  const { activities, isLoadingDocuments, isLoadingProjects } = useApp();
  const isLoading =
    (isLoadingDocuments || isLoadingProjects) && activities.length === 0;

  return (
    <Card className="flex h-full flex-col p-5">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-[15px] font-semibold text-[var(--text-primary)]">
          Recent Activity
        </h2>
        <Link
          href="/documents"
          className="text-xs font-medium text-[var(--text-muted)] transition-colors hover:text-[var(--text-primary)]"
        >
          View All
        </Link>
      </div>

      {isLoading ? (
        <div className="space-y-3 flex-1">
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-10 w-full" />
        </div>
      ) : activities.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center rounded-lg border border-dashed border-[var(--border-divider)] p-6 text-center">
          <p className="text-xs font-medium text-[var(--text-secondary)]">
            No recent workspace activity
          </p>
          <p className="mt-1 text-[11px] text-[var(--text-muted)]">
            Create a project or upload a document to see live PostgreSQL events.
          </p>
        </div>
      ) : (
        <div className="flex-1 space-y-3">
          {activities.slice(0, 5).map((item) => (
            <div
              key={item.id}
              className="flex items-center justify-between gap-3 rounded-lg px-1 py-1 transition-colors hover:bg-[var(--bg-surface)]/60"
            >
              <div className="flex items-center gap-3 min-w-0">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-[var(--border-default)] bg-[var(--bg-surface)]">
                  <ActivityIcon iconKey={item.iconKey} />
                </div>
                <div className="min-w-0">
                  <p className="truncate text-[13px] font-medium text-[var(--text-primary)]">
                    {item.title}
                  </p>
                  <p className="truncate text-[11.5px] text-[var(--text-muted)]">
                    {item.description}
                  </p>
                </div>
              </div>

              <span className="shrink-0 text-[11px] text-[var(--text-muted)]">
                {item.timestamp}
              </span>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}
