"use client";

import React, { useMemo, useSyncExternalStore } from "react";
import Link from "next/link";
import { AlertCircle, Database, RefreshCw } from "lucide-react";
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from "recharts";
import { StatusPill } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Skeleton } from "@/components/ui/Skeleton";
import { useApp } from "@/context/AppContext";
import type { ApiKnowledgeBaseOverview } from "@/lib/api/types";

const emptySubscribe = () => () => {};

const CATEGORY_COLORS = {
  PDF: "var(--chart-stroke)",
  DOCX: "#9CA3AF",
  TXT: "#64748B",
  Code: "#3B82F6",
  Others: "#475569",
};

interface DocumentInsightsChartProps {
  kbOverview: ApiKnowledgeBaseOverview | null;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
}

export function DocumentInsightsChart({
  kbOverview,
  loading,
  error,
  onRetry,
}: DocumentInsightsChartProps) {
  const { documents, documentsTotal } = useApp();
  const mounted = useSyncExternalStore(
    emptySubscribe,
    () => true,
    () => false
  );

  const totalDocs = kbOverview ? kbOverview.total_documents : documentsTotal;
  const indexedDocs = kbOverview ? kbOverview.indexed_documents : null;
  const processingJobs = kbOverview
    ? kbOverview.queued_jobs + kbOverview.processing_jobs
    : null;
  const failedJobs = kbOverview ? kbOverview.failed_jobs : null;

  const slices = useMemo(() => {
    const counts = { PDF: 0, DOCX: 0, TXT: 0, Code: 0, Others: 0 };
    for (const doc of documents) {
      if (doc.type === "PDF") counts.PDF++;
      else if (doc.type === "DOCX") counts.DOCX++;
      else if (doc.type === "TXT") counts.TXT++;
      else if (doc.type === "CODE") counts.Code++;
      else counts.Others++;
    }
    return [
      { name: "PDF", value: counts.PDF, color: CATEGORY_COLORS.PDF },
      { name: "DOCX", value: counts.DOCX, color: CATEGORY_COLORS.DOCX },
      { name: "TXT", value: counts.TXT, color: CATEGORY_COLORS.TXT },
      { name: "Code", value: counts.Code, color: CATEGORY_COLORS.Code },
      { name: "Others", value: counts.Others, color: CATEGORY_COLORS.Others },
    ];
  }, [documents]);

  const hasData = totalDocs > 0 && slices.some((s) => s.value > 0);
  const chartData = hasData
    ? slices.filter((s) => s.value > 0)
    : [{ name: "Empty", value: 1, color: "var(--chart-empty)" }];

  return (
    <Card variant="glass" className="flex h-full flex-col p-5">
      <div className="mb-3 flex items-center justify-between gap-2">
        <div>
          <h2 className="text-[15px] font-semibold text-[var(--text-strong)]">
            Knowledge Overview
          </h2>
          <p className="text-[11px] text-[var(--text-muted)]">
            Corpus distribution, jobs &amp; vector index health
          </p>
        </div>
        <Link
          href="/knowledge-base"
          className="text-xs font-medium text-[var(--text-muted)] transition-colors hover:text-[var(--text-primary)]"
        >
          Open KB
        </Link>
      </div>

      {loading && !kbOverview && documents.length === 0 ? (
        <div className="flex flex-1 flex-col justify-center space-y-3 py-2">
          <Skeleton className="h-36 w-full" />
          <Skeleton className="h-10 w-full" />
        </div>
      ) : error && !kbOverview && documents.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center rounded-xl border border-[#EF4444]/35 bg-[#EF4444]/8 p-5 text-center">
          <AlertCircle className="h-5 w-5 text-[#EF4444]" />
          <p className="mt-2 text-xs font-medium text-[var(--text-primary)]">
            Knowledge metrics unavailable
          </p>
          <p className="mt-1 text-[11px] text-[var(--text-muted)]">{error}</p>
          <Button variant="secondary" size="sm" className="mt-3" onClick={onRetry}>
            <RefreshCw className="h-3.5 w-3.5" />
            Retry
          </Button>
        </div>
      ) : totalDocs === 0 && !error ? (
        <div className="flex-1 flex flex-col justify-center">
          <EmptyState
            title="No indexed knowledge yet"
            description="Upload PDF, DOCX, TXT, or code documents to build your vector index."
            icon={<Database className="h-5 w-5" />}
            action={
              <Link href="/knowledge-base">
                <Button variant="secondary" size="sm">
                  Explore Knowledge Base
                </Button>
              </Link>
            }
          />
        </div>
      ) : (
        <>
          <div className="flex flex-1 flex-col items-center justify-between gap-4 sm:flex-row">
            <div className="relative h-[154px] w-[154px] shrink-0">
              {mounted ? (
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={chartData}
                      dataKey="value"
                      nameKey="name"
                      cx="50%"
                      cy="50%"
                      innerRadius={48}
                      outerRadius={68}
                      startAngle={90}
                      endAngle={-270}
                      stroke="none"
                      paddingAngle={hasData ? 2 : 0}
                      isAnimationActive={false}
                    >
                      {chartData.map((entry) => (
                        <Cell key={entry.name} fill={entry.color} />
                      ))}
                    </Pie>
                    {hasData && (
                      <Tooltip
                        contentStyle={{
                          backgroundColor: "var(--bg-card)",
                          borderColor: "var(--cosmic-rim-hover)",
                          borderRadius: "8px",
                          fontSize: "12px",
                          color: "var(--text-primary)",
                        }}
                        itemStyle={{ color: "var(--text-primary)" }}
                      />
                    )}
                  </PieChart>
                </ResponsiveContainer>
              ) : (
                <Skeleton className="h-full w-full rounded-full" />
              )}

              {/* Monochrome orbital centerpiece */}
              <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
                <span className="text-[21px] font-semibold leading-none tabular-nums text-[var(--text-strong)]">
                  {totalDocs}
                </span>
                <span className="mt-1 text-[10px] font-medium text-[var(--text-muted)]">
                  {indexedDocs !== null ? `${indexedDocs} Indexed` : "Documents"}
                </span>
              </div>
            </div>

            <div className="w-full flex-1 space-y-2 pl-0 sm:pl-2">
              {slices.map((slice) => (
                <div
                  key={slice.name}
                  className="flex items-center justify-between text-xs"
                >
                  <span className="flex items-center gap-2 text-[var(--text-secondary)]">
                    <span
                      className="h-2.5 w-2.5 rounded-full shrink-0 border border-[var(--cosmic-rim-border)]"
                      style={{ backgroundColor: slice.color }}
                    />
                    <span>{slice.name}</span>
                  </span>
                  <span className="font-medium tabular-nums text-[var(--text-primary)]">
                    {slice.value}
                  </span>
                </div>
              ))}
            </div>
          </div>

          {/* Vector & Job Telemetry Footer */}
          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border-divider)] pt-3 text-[11px]">
            <div className="flex flex-wrap items-center gap-2">
              {kbOverview ? (
                <StatusPill
                  dot
                  tone={kbOverview.qdrant_status.toLowerCase() === "healthy" ? "success" : "danger"}
                  label={
                    kbOverview.qdrant_status.toLowerCase() === "healthy"
                      ? `Qdrant Healthy (${kbOverview.embedding_dimensions}d)`
                      : `Qdrant ${kbOverview.qdrant_status}`
                  }
                />
              ) : (
                <StatusPill tone="warning" label="Index status unavailable" />
              )}
              {processingJobs !== null && processingJobs > 0 && (
                <StatusPill tone="info" dot label={`${processingJobs} processing`} />
              )}
              {failedJobs !== null && failedJobs > 0 && (
                <StatusPill tone="danger" dot label={`${failedJobs} failed`} />
              )}
            </div>

            {kbOverview && (
              <span className="text-[var(--text-muted)] tabular-nums">
                {kbOverview.total_jobs} jobs • {kbOverview.completed_jobs} done
              </span>
            )}
          </div>
        </>
      )}
    </Card>
  );
}
