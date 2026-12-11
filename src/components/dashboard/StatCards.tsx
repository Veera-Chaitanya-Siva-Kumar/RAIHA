"use client";

import React, { useMemo, useSyncExternalStore } from "react";
import { Code2, Database, FileText, Users } from "lucide-react";
import { Card } from "@/components/ui/Card";
import { useApp } from "@/context/AppContext";

function Sparkline({ points }: { points: number[] }) {
  const max = Math.max(...points);
  const min = Math.min(...points);
  const range = Math.max(1, max - min);
  const width = 68;
  const height = 28;
  const coords = points.map((p, idx) => {
    const x = (idx / (points.length - 1)) * width;
    const y = height - ((p - min) / range) * (height - 6) - 3;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });

  return (
    <svg
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      fill="none"
      aria-hidden="true"
      className="shrink-0 opacity-90"
    >
      <polyline
        points={coords.join(" ")}
        stroke="var(--text-primary)"
        strokeWidth="1.75"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

const emptySubscribe = () => () => {};
let clientMountNow: number | null = null;
function getClientNowSnapshot(): number {
  clientMountNow ??= Date.now();
  return clientMountNow;
}
function getServerNowSnapshot(): number {
  return 0;
}

export function StatCards() {
  const { documents, documentsTotal, projects, projectsTotal } = useApp();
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
    if (projects.length === 0) return "No projects created yet";
    return projects
      .slice(0, 3)
      .map((p) => p.name)
      .join(", ");
  }, [projects]);

  const cards = [
    {
      id: "documents",
      value: String(documentsTotal),
      label: "Documents",
      subHighlight: docsThisWeek > 0 ? `+${docsThisWeek}` : undefined,
      subText: docsThisWeek > 0 ? "this week" : "Stored in PostgreSQL",
      icon: <FileText className="h-5 w-5 text-[var(--text-primary)]" strokeWidth={1.8} />,
      sparkline:
        documentsTotal > 0
          ? [0, 0, 0, Math.max(0, documentsTotal - docsThisWeek), documentsTotal]
          : [10, 10, 10, 10, 10],
    },
    {
      id: "chunks",
      value: "0",
      label: "Knowledge Chunks",
      subHighlight: undefined,
      subText: "Vector indexing pending (Phase 3)",
      icon: <Database className="h-5 w-5 text-[var(--text-primary)]" strokeWidth={1.8} />,
      sparkline: [10, 10, 10, 10, 10],
    },
    {
      id: "agents",
      value: "0",
      label: "Active Agents",
      subHighlight: undefined,
      subText: "Orchestration pending (Phase 3)",
      icon: <Users className="h-5 w-5 text-[var(--text-primary)]" strokeWidth={1.8} />,
      sparkline: [10, 10, 10, 10, 10],
    },
    {
      id: "projects",
      value: String(projectsTotal),
      label: "Projects",
      subHighlight: undefined,
      subText: projectSummary,
      icon: <Code2 className="h-5 w-5 text-[var(--text-primary)]" strokeWidth={1.8} />,
      sparkline:
        projectsTotal > 0
          ? [0, 0, Math.max(1, Math.floor(projectsTotal / 2)), projectsTotal, projectsTotal]
          : [10, 10, 10, 10, 10],
    },
  ];

  return (
    <section
      aria-label="Workspace key metrics"
      className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4"
    >
      {cards.map((stat) => (
        <Card
          key={stat.id}
          className="flex items-center justify-between gap-3 px-4 py-4 transition-colors hover:border-[var(--border-hover)]"
        >
          <div className="flex items-center gap-3.5 min-w-0">
            <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-[var(--border-default)] bg-[var(--bg-surface)]">
              {stat.icon}
            </div>

            <div className="min-w-0">
              <p className="text-[22px] font-semibold leading-tight tracking-tight text-[var(--text-primary)]">
                {stat.value}
              </p>
              <p className="text-[12.5px] font-medium text-[var(--text-secondary)] truncate">
                {stat.label}
              </p>
              <p className="mt-0.5 truncate text-[11px] text-[var(--text-muted)]">
                {stat.subHighlight ? (
                  <>
                    <span className="font-medium text-[#10B981]">
                      {stat.subHighlight}
                    </span>{" "}
                    <span>{stat.subText}</span>
                  </>
                ) : (
                  stat.subText
                )}
              </p>
            </div>
          </div>

          <Sparkline points={stat.sparkline} />
        </Card>
      ))}
    </section>
  );
}
