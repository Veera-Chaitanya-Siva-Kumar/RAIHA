"use client";

import React, { useMemo, useSyncExternalStore } from "react";
import Link from "next/link";
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from "recharts";
import { Card } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";
import { useApp } from "@/context/AppContext";

const emptySubscribe = () => () => {};

const CATEGORY_COLORS = {
  PDF: "#EC4899",
  DOCX: "#3B82F6",
  TXT: "#2DD4BF",
  Code: "#818CF8",
  Others: "#F59E0B",
};

export function DocumentInsightsChart() {
  const { documents, documentsTotal } = useApp();
  const mounted = useSyncExternalStore(
    emptySubscribe,
    () => true,
    () => false
  );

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

  const hasData = documentsTotal > 0;
  const chartData = hasData
    ? slices.filter((s) => s.value > 0)
    : [{ name: "Empty", value: 1, color: "var(--chart-empty)" }];

  return (
    <Card className="flex h-full flex-col p-5">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-[15px] font-semibold text-[var(--text-primary)]">
          Document Insights
        </h2>
        <Link
          href="/documents"
          className="text-xs font-medium text-[var(--text-muted)] transition-colors hover:text-[var(--text-primary)]"
        >
          View All
        </Link>
      </div>

      <div className="flex flex-1 flex-col items-center justify-between gap-4 sm:flex-row">
        <div className="relative h-[168px] w-[168px] shrink-0">
          {mounted ? (
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie
                  data={chartData}
                  dataKey="value"
                  nameKey="name"
                  cx="50%"
                  cy="50%"
                  innerRadius={52}
                  outerRadius={74}
                  startAngle={90}
                  endAngle={-270}
                  stroke="none"
                  paddingAngle={hasData ? 1 : 0}
                >
                  {chartData.map((entry) => (
                    <Cell key={entry.name} fill={entry.color} />
                  ))}
                </Pie>
                {hasData && (
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "var(--bg-card)",
                      borderColor: "var(--border-default)",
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

          <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
            <span className="text-[22px] font-semibold leading-none text-[var(--text-primary)]">
              {documentsTotal}
            </span>
            <span className="mt-1 text-[10px] font-medium text-[var(--text-muted)]">
              Total Documents
            </span>
          </div>
        </div>

        <div className="w-full flex-1 space-y-2.5 pl-0 sm:pl-2">
          {slices.map((slice) => (
            <div
              key={slice.name}
              className="flex items-center justify-between text-xs"
            >
              <span className="flex items-center gap-2 text-[var(--text-secondary)]">
                <span
                  className="h-2.5 w-2.5 rounded-full shrink-0"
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
    </Card>
  );
}
