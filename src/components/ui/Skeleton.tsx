import React from "react";

export function Skeleton({ className = "" }: { className?: string }) {
  return (
    <div
      className={`animate-pulse rounded-lg bg-[#15191D] ${className}`}
      aria-hidden="true"
    />
  );
}
