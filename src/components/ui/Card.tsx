import React from "react";

interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
  children: React.ReactNode;
  ref?: React.Ref<HTMLDivElement>;
}

export function Card({ className = "", children, ref, ...props }: CardProps) {
  return (
    <div
      ref={ref}
      className={`rounded-xl border border-[#1D2227] bg-[#101316] ${className}`}
      {...props}
    >
      {children}
    </div>
  );
}
