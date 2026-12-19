import React from "react";
import { FileSearch } from "lucide-react";

interface EmptyStateProps {
  title: string;
  description: string;
  action?: React.ReactNode;
  icon?: React.ReactNode;
}

export function EmptyState({ title, description, action, icon }: EmptyStateProps) {
  return (
    <div className="cosmic-card relative flex flex-col items-center justify-center overflow-hidden rounded-xl border border-dashed border-[var(--cosmic-rim-border)] px-6 py-14 text-center">
      {/* Subtle orbital ring behind icon */}
      <svg
        aria-hidden="true"
        viewBox="0 0 180 90"
        className="pointer-events-none absolute top-3 h-20 w-40 opacity-35"
        fill="none"
      >
        <ellipse
          cx="90"
          cy="45"
          rx="72"
          ry="24"
          stroke="var(--text-muted)"
          strokeOpacity="0.4"
          strokeDasharray="3 4"
        />
        <circle cx="28" cy="36" r="1.4" fill="var(--cosmic-star-color)" fillOpacity="0.7" />
        <circle cx="152" cy="52" r="1.2" fill="var(--cosmic-star-color)" fillOpacity="0.6" />
        <circle cx="122" cy="20" r="1" fill="var(--cosmic-star-color)" fillOpacity="0.5" />
      </svg>

      <div className="relative z-10 mb-3 flex h-11 w-11 items-center justify-center rounded-full border border-[var(--cosmic-rim-hover)] bg-[var(--bg-surface)]/90 text-[var(--text-secondary)] shadow-[var(--cosmic-glow-soft)]">
        {icon ?? <FileSearch className="h-5 w-5" />}
      </div>
      <h3 className="relative z-10 text-sm font-semibold text-[var(--text-primary)]">{title}</h3>
      <p className="relative z-10 mt-1 max-w-sm text-xs text-[var(--text-muted)]">{description}</p>
      {action && <div className="relative z-10 mt-4">{action}</div>}
    </div>
  );
}
