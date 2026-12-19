import React from "react";

export type CardVariant = "default" | "glass" | "interactive" | "elevated";

interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
  children: React.ReactNode;
  variant?: CardVariant;
  specular?: boolean;
  ref?: React.Ref<HTMLDivElement>;
}

const VARIANT_CLASSES: Record<CardVariant, string> = {
  default:
    "border border-[var(--cosmic-rim-border)] bg-[var(--bg-card)] shadow-[var(--cosmic-shadow)]",
  glass:
    "cosmic-card border backdrop-blur-md",
  interactive:
    "cosmic-card-interactive border backdrop-blur-md",
  elevated:
    "border border-[var(--cosmic-rim-hover)] shadow-[var(--cosmic-shadow)]",
};

export function Card({
  className = "",
  variant = "glass",
  specular = true,
  children,
  style,
  ref,
  ...props
}: CardProps) {
  const mergedStyle =
    variant === "elevated" && !style?.background
      ? { background: "var(--cosmic-card-elevated-bg)", ...style }
      : style;

  return (
    <div
      ref={ref}
      style={mergedStyle}
      className={`relative rounded-xl ${VARIANT_CLASSES[variant]} ${className}`}
      {...props}
    >
      {specular && (
        <span
          aria-hidden="true"
          className="cosmic-specular-edge pointer-events-none absolute inset-x-6 top-0 h-px opacity-75"
        />
      )}
      {children}
    </div>
  );
}
