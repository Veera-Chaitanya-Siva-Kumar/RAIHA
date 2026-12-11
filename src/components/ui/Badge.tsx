import React from "react";
import type { AgentStatus } from "@/types";

export function AgentStatusBadge({ status }: { status: AgentStatus }) {
  const isActive = status === "Active";
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
        isActive
          ? "border-[#10B981]/40 bg-[#10B981]/10 text-[#10B981]"
          : "border-[#F59E0B]/40 bg-[#F59E0B]/10 text-[#F59E0B]"
      }`}
    >
      <span
        className={`h-1.5 w-1.5 rounded-full ${
          isActive ? "bg-[#10B981]" : "bg-[#F59E0B]"
        }`}
      />
      {status}
    </span>
  );
}

export function TypeBadge({ label }: { label: string }) {
  return (
    <span className="inline-flex items-center rounded-md border border-[var(--border-default)] bg-[var(--bg-surface)] px-2.5 py-0.5 text-[11px] font-medium tracking-wide text-[var(--text-secondary)]">
      {label}
    </span>
  );
}
