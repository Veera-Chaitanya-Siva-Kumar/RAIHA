import React from "react";

interface RaihaWordmarkProps {
  className?: string;
  size?: "sm" | "lg";
}

export function RaihaWordmark({ className = "", size = "sm" }: RaihaWordmarkProps) {
  const height = size === "lg" ? 42 : 20;
  const width = size === "lg" ? 210 : 104;

  return (
    <svg
      width={width}
      height={height}
      viewBox="0 0 210 42"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-label="RAIHA"
      className={className}
    >
      {/* R — geometric wide stencil R matching reference */}
      <path
        d="M6 36V20M6 6H23C29.5 6 33.5 9.6 33.5 14.5C33.5 19.4 29.5 22.8 23 22.8H11.5M23.5 22.8L34.5 36"
        stroke="var(--text-strong)"
        strokeWidth="4.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      {/* A — clean chevron without crossbar */}
      <path
        d="M50 36L66.5 6.5L83 36"
        stroke="var(--text-strong)"
        strokeWidth="4.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      {/* I — clean vertical stem */}
      <path
        d="M101 6.5V36"
        stroke="var(--text-strong)"
        strokeWidth="4.4"
        strokeLinecap="round"
      />
      {/* H — wide geometric H */}
      <path
        d="M121 6.5V36M151 6.5V36M121 21H151"
        stroke="var(--text-strong)"
        strokeWidth="4.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      {/* A — clean chevron without crossbar */}
      <path
        d="M169 36L185.5 6.5L202 36"
        stroke="var(--text-strong)"
        strokeWidth="4.4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function RaihaMiniMark({ className = "" }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 120 26"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-label="RAIHA"
    >
      <path
        d="M4 22V12M4 4H14.5C18.5 4 21 6.2 21 9.2C21 12.2 18.5 14.2 14.5 14.2H8M15 14.2L21.5 22"
        stroke="var(--text-primary)"
        strokeWidth="2.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M31 22L40.5 4.2L50 22"
        stroke="var(--text-primary)"
        strokeWidth="2.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path d="M60 4.2V22" stroke="var(--text-primary)" strokeWidth="2.6" strokeLinecap="round" />
      <path
        d="M71 4.2V22M88 4.2V22M71 13H88"
        stroke="var(--text-primary)"
        strokeWidth="2.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M98 22L107.5 4.2L117 22"
        stroke="var(--text-primary)"
        strokeWidth="2.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
