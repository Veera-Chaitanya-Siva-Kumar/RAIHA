import React from "react";
import { Loader2 } from "lucide-react";
import type {
  DocumentLifecycleLabel,
  DocumentLifecycleTone,
} from "@/lib/documents/processingStatus";

const TONE_CLASSES: Record<
  DocumentLifecycleTone,
  { container: string; dot: string }
> = {
  neutral: {
    container: "border-[var(--border-default)] bg-[var(--bg-surface)] text-[var(--text-body)]",
    dot: "bg-[var(--text-muted)]",
  },
  info: {
    container: "border-[#3B82F6]/35 bg-[#3B82F6]/10 text-[var(--status-info-text)]",
    dot: "bg-[#3B82F6]",
  },
  success: {
    container: "border-[#10B981]/35 bg-[#10B981]/10 text-[#10B981]",
    dot: "bg-[#10B981]",
  },
  warning: {
    container: "border-[#F59E0B]/35 bg-[#F59E0B]/10 text-[#F59E0B]",
    dot: "bg-[#F59E0B]",
  },
  error: {
    container: "border-[#EF4444]/35 bg-[#EF4444]/10 text-[#EF4444]",
    dot: "bg-[#EF4444]",
  },
};

export function DocumentStatusBadge({
  label,
  tone,
  isActive,
}: {
  label: DocumentLifecycleLabel;
  tone: DocumentLifecycleTone;
  isActive?: boolean;
}) {
  const styles = TONE_CLASSES[tone];
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium whitespace-nowrap ${styles.container}`}
    >
      {isActive ? (
        <Loader2 className="h-3 w-3 animate-spin" />
      ) : (
        <span className={`h-1.5 w-1.5 rounded-full ${styles.dot}`} />
      )}
      <span>{label}</span>
    </span>
  );
}
