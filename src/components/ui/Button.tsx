import React from "react";

interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary" | "ghost" | "danger";
  size?: "sm" | "md" | "lg";
}

export function Button({
  variant = "secondary",
  size = "md",
  className = "",
  children,
  ...props
}: ButtonProps) {
  const base =
    "inline-flex items-center justify-center gap-2 font-medium transition-all duration-150 rounded-[10px] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--border-active)] focus-visible:ring-offset-1 focus-visible:ring-offset-[var(--bg-main)] disabled:opacity-45 disabled:pointer-events-none cursor-pointer whitespace-nowrap";

  const variants: Record<NonNullable<ButtonProps["variant"]>, string> = {
    primary:
      "bg-[var(--btn-primary-bg)] text-[var(--btn-primary-text)] border border-transparent hover:bg-[var(--btn-primary-hover)] hover:shadow-[var(--cosmic-btn-glow)] active:scale-[0.99]",
    secondary:
      "bg-[var(--cosmic-glass-bg)] text-[var(--text-primary)] border border-[var(--cosmic-rim-border)] backdrop-blur-sm hover:bg-[var(--bg-surface)] hover:border-[var(--cosmic-rim-hover)] active:scale-[0.99]",
    ghost:
      "bg-transparent text-[var(--text-body)] border border-transparent hover:bg-[var(--bg-surface)]/80 hover:text-[var(--text-primary)]",
    danger:
      "bg-[#EF4444]/14 text-[#EF4444] border border-[#EF4444]/35 hover:bg-[#EF4444]/24 hover:border-[#EF4444]/55",
  };

  const sizes: Record<NonNullable<ButtonProps["size"]>, string> = {
    sm: "h-8 px-3 text-xs",
    md: "h-10 px-4 text-[13px]",
    lg: "h-11 px-5 text-sm",
  };

  return (
    <button
      className={`${base} ${variants[variant]} ${sizes[size]} ${className}`}
      {...props}
    >
      {children}
    </button>
  );
}
