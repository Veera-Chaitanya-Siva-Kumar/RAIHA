import React from "react";

export function Skeleton({ className = "" }: { className?: string }) {
  return (
    <div
      className={`animate-pulse rounded-lg bg-[var(--bg-surface)] ${className}`}
      aria-hidden="true"
    />
  );
}
