import React from "react";

interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
  children: React.ReactNode;
  ref?: React.Ref<HTMLDivElement>;
}

export function Card({ className = "", children, ref, ...props }: CardProps) {
  return (
    <div
      ref={ref}
      className={`rounded-xl border border-[var(--border-divider)] bg-[var(--bg-card)] ${className}`}
      {...props}
    >
      {children}
    </div>
  );
}
