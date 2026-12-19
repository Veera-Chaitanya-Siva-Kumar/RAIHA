"use client";

import React, { useMemo, useState, useSyncExternalStore } from "react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Card } from "@/components/ui/Card";
import { Dropdown } from "@/components/ui/Dropdown";
import { Skeleton } from "@/components/ui/Skeleton";
import { useApp } from "@/context/AppContext";

const emptySubscribe = () => () => {};
let clientMountNow: number | null = null;
function getClientNowSnapshot(): number {
  clientMountNow ??= Date.now();
  return clientMountNow;
}
function getServerNowSnapshot(): number {
  return 0;
}

export function KnowledgeGrowthChart() {
  const { documents, documentsTotal } = useApp();
  const [range, setRange] = useState<string>("Last 7 Days");
  const todayMs = useSyncExternalStore(
    emptySubscribe,
    getClientNowSnapshot,
    getServerNowSnapshot
  );
  const mounted = todayMs > 0;

  const series = useMemo(() => {
    if (todayMs === 0) {
      return [];
    }
    const daysCount =
      range === "Last 30 Days" ? 30 : range === "Last 14 Days" ? 14 : 7;
    const stepDays = range === "Last 30 Days" ? 5 : range === "Last 14 Days" ? 2 : 1;

    const today = new Date(todayMs);
    today.setHours(23, 59, 59, 999);

    const points: Array<{ date: string; count: number }> = [];
    for (let offset = daysCount - 1; offset >= 0; offset -= stepDays) {
      const bucketEnd = new Date(today);
      bucketEnd.setDate(today.getDate() - offset);
      const endMs = bucketEnd.getTime();

      const cumulativeCount = documents.filter(
        (d) => d.uploadedTimestamp <= endMs
      ).length;

      points.push({
        date: bucketEnd.toLocaleDateString("en-US", {
          month: "short",
          day: "numeric",
        }),
        count: cumulativeCount,
      });
    }

    if (points.length === 0) {
      points.push({ date: "Today", count: documentsTotal });
    }
    return points;
  }, [documents, documentsTotal, range, todayMs]);

  const yMax = Math.max(4, documentsTotal + 1);

  return (
    <Card variant="glass" className="flex h-full flex-col p-5">
      <div className="mb-3 flex items-center justify-between gap-3">
        <div>
          <h2 className="text-[15px] font-semibold text-[var(--text-strong)]">
            Document Corpus Growth
          </h2>
          <p className="text-[11px] text-[var(--text-muted)]">
            Cumulative PostgreSQL workspace ingestion
          </p>
        </div>

        <Dropdown
          size="sm"
          value={range}
          onChange={setRange}
          options={[
            { label: "Last 7 Days", value: "Last 7 Days" },
            { label: "Last 14 Days", value: "Last 14 Days" },
            { label: "Last 30 Days", value: "Last 30 Days" },
          ]}
        />
      </div>

      <div className="relative h-[190px] w-full flex-1">
        <div className="pointer-events-none absolute right-2 top-1 z-10 rounded-lg border border-[var(--cosmic-rim-border)] bg-[var(--cosmic-glass-bg)] px-2.5 py-1 text-center backdrop-blur-sm">
          <p className="text-[12px] font-semibold leading-tight tabular-nums text-[var(--text-strong)]">
            {documentsTotal}
          </p>
          <p className="text-[9.5px] leading-tight text-[var(--text-muted)]">Docs</p>
        </div>

        {mounted ? (
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart
              data={series}
              margin={{ top: 14, right: 12, left: -24, bottom: 0 }}
            >
              <defs>
                <linearGradient id="kb-area-fill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="var(--chart-stroke)" stopOpacity={0.2} />
                  <stop offset="100%" stopColor="var(--chart-stroke)" stopOpacity={0.0} />
                </linearGradient>
              </defs>

              <CartesianGrid
                stroke="var(--chart-grid)"
                strokeDasharray="0"
                vertical={false}
              />

              <XAxis
                dataKey="date"
                stroke="var(--text-muted)"
                tick={{ fill: "var(--text-muted)", fontSize: 11 }}
                axisLine={false}
                tickLine={false}
              />

              <YAxis
                stroke="var(--text-muted)"
                tick={{ fill: "var(--text-muted)", fontSize: 11 }}
                axisLine={false}
                tickLine={false}
                allowDecimals={false}
                domain={[0, yMax]}
              />

              <Tooltip
                contentStyle={{
                  backgroundColor: "var(--bg-card)",
                  borderColor: "var(--border-default)",
                  borderRadius: "8px",
                  fontSize: "12px",
                  color: "var(--text-primary)",
                }}
                formatter={(value) => {
                  const num =
                    typeof value === "number" ? value : Number(value ?? 0);
                  return [`${num} Documents`, "Corpus"];
                }}
                labelStyle={{ color: "var(--text-muted)" }}
              />

              <Area
                type="monotone"
                dataKey="count"
                stroke="var(--chart-stroke)"
                strokeWidth={2}
                fill="url(#kb-area-fill)"
                dot={{ r: 3.5, fill: "var(--chart-stroke)", strokeWidth: 0 }}
                activeDot={{
                  r: 5,
                  fill: "var(--chart-stroke)",
                  stroke: "var(--chart-dot-stroke)",
                  strokeWidth: 2,
                }}
              />
            </AreaChart>
          </ResponsiveContainer>
        ) : (
          <Skeleton className="h-full w-full" />
        )}
      </div>
    </Card>
  );
}
