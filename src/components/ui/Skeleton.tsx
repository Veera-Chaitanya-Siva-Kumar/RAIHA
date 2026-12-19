import React from "react";

export function Skeleton({ className = "" }: { className?: string }) {
  return (
    <div
      className={`cosmic-skeleton rounded-lg border border-[var(--cosmic-rim-border)]/40 ${className}`}
      aria-hidden="true"
    />
  );
}
