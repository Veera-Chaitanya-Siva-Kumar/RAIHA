import React from "react";
import type { AgentStatus } from "@/types";

export function AgentStatusBadge({ status }: { status: AgentStatus }) {
  const isActive = status === "Active";
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium backdrop-blur-sm ${
        isActive
          ? "border-[#10B981]/40 bg-[#10B981]/12 text-[#10B981]"
          : "border-[#F59E0B]/40 bg-[#F59E0B]/12 text-[#F59E0B]"
      }`}
    >
      <span
        className={`h-1.5 w-1.5 rounded-full ${
          isActive
            ? "bg-[#10B981] shadow-[0_0_6px_rgba(16,185,129,0.75)]"
            : "bg-[#F59E0B]"
        }`}
      />
      {status}
    </span>
  );
}

export function TypeBadge({ label }: { label: string }) {
  return (
    <span className="inline-flex items-center rounded-md border border-[var(--cosmic-rim-border)] bg-[var(--bg-surface)]/85 px-2.5 py-0.5 text-[11px] font-medium tracking-wide text-[var(--text-secondary)]">
      {label}
    </span>
  );
}

export type StatusPillTone = "neutral" | "success" | "warning" | "danger" | "info";

const TONE_CLASSES: Record<StatusPillTone, string> = {
  neutral:
    "border-[var(--cosmic-rim-border)] bg-[var(--bg-surface)]/80 text-[var(--text-secondary)]",
  success: "border-[#10B981]/40 bg-[#10B981]/12 text-[#10B981]",
  warning: "border-[#F59E0B]/40 bg-[#F59E0B]/12 text-[#F59E0B]",
  danger: "border-[#EF4444]/40 bg-[#EF4444]/12 text-[#EF4444]",
  info: "border-[#3B82F6]/35 bg-[#3B82F6]/12 text-[var(--status-info-text)]",
};

const DOT_CLASSES: Record<StatusPillTone, string> = {
  neutral: "bg-[var(--text-muted)]",
  success: "bg-[#10B981] shadow-[0_0_6px_rgba(16,185,129,0.75)]",
  warning: "bg-[#F59E0B]",
  danger: "bg-[#EF4444]",
  info: "bg-[#3B82F6]",
};

export function StatusPill({
  label,
  tone = "neutral",
  dot = false,
  icon,
  className = "",
}: {
  label: string;
  tone?: StatusPillTone;
  dot?: boolean;
  icon?: React.ReactNode;
  className?: string;
}) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${TONE_CLASSES[tone]} ${className}`}
    >
      {dot && <span className={`h-1.5 w-1.5 rounded-full ${DOT_CLASSES[tone]}`} />}
      {icon}
      <span>{label}</span>
    </span>
  );
}
