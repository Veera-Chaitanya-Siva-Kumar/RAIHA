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
    <Card className="flex h-full flex-col p-5">
      <div className="mb-3 flex items-center justify-between gap-3">
        <h2 className="text-[15px] font-semibold text-[#F5F5F5]">
          Document Corpus Growth
        </h2>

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

      <div className="relative h-[185px] w-full flex-1">
        <div className="pointer-events-none absolute right-2 top-1 z-10 rounded-md border border-[#252A30] bg-[#15191D]/95 px-2.5 py-1 text-center shadow-md">
          <p className="text-[12px] font-semibold leading-tight text-[#F5F5F5]">
            {documentsTotal}
          </p>
          <p className="text-[9.5px] leading-tight text-[#858D96]">Docs</p>
        </div>

        {mounted ? (
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart
              data={series}
              margin={{ top: 14, right: 12, left: -24, bottom: 0 }}
            >
              <defs>
                <linearGradient id="kb-area-fill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#FFFFFF" stopOpacity={0.22} />
                  <stop offset="100%" stopColor="#FFFFFF" stopOpacity={0.0} />
                </linearGradient>
              </defs>

              <CartesianGrid
                stroke="#1D2227"
                strokeDasharray="0"
                vertical={false}
              />

              <XAxis
                dataKey="date"
                stroke="#858D96"
                tick={{ fill: "#858D96", fontSize: 11 }}
                axisLine={false}
                tickLine={false}
              />

              <YAxis
                stroke="#858D96"
                tick={{ fill: "#858D96", fontSize: 11 }}
                axisLine={false}
                tickLine={false}
                allowDecimals={false}
                domain={[0, yMax]}
              />

              <Tooltip
                contentStyle={{
                  backgroundColor: "#101316",
                  borderColor: "#252A30",
                  borderRadius: "8px",
                  fontSize: "12px",
                  color: "#F5F5F5",
                }}
                formatter={(value) => {
                  const num =
                    typeof value === "number" ? value : Number(value ?? 0);
                  return [`${num} Documents`, "Corpus"];
                }}
                labelStyle={{ color: "#858D96" }}
              />

              <Area
                type="monotone"
                dataKey="count"
                stroke="#FFFFFF"
                strokeWidth={2}
                fill="url(#kb-area-fill)"
                dot={{ r: 3.5, fill: "#FFFFFF", strokeWidth: 0 }}
                activeDot={{
                  r: 5,
                  fill: "#FFFFFF",
                  stroke: "#080A0C",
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
