import React from "react";
import {
  CosmicBackdrop,
  CosmicStarFlare,
  type CosmicArtworkVariant,
} from "@/components/brand/CosmicBackdrop";
import { Card } from "@/components/ui/Card";

interface CosmicPageHeroProps {
  title: string;
  description: string;
  artwork?: CosmicArtworkVariant;
  eyebrow?: React.ReactNode;
  actions?: React.ReactNode;
  footer?: React.ReactNode;
  compact?: boolean;
  className?: string;
}

export function CosmicPageHero({
  title,
  description,
  artwork = "planetary-horizon",
  eyebrow,
  actions,
  footer,
  compact = false,
  className = "",
}: CosmicPageHeroProps) {
  return (
    <Card
      variant="glass"
      className={`overflow-hidden border-[var(--cosmic-rim-border)] ${
        compact ? "px-5 py-4 sm:px-6 sm:py-5" : "px-5 py-5 sm:px-7 sm:py-6"
      } ${className}`}
      style={{ background: "var(--cosmic-hero-bg)" }}
    >
      <CosmicBackdrop variant={artwork} placement="hero" />

      <div className="relative z-10 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0 max-w-2xl">
          {eyebrow ? (
            <div className="mb-1.5 flex flex-wrap items-center gap-2 text-[11px] font-medium uppercase tracking-[0.12em] text-[var(--text-muted)]">
              {eyebrow}
            </div>
          ) : null}

          <div className="flex items-center gap-2.5">
            <CosmicStarFlare className="h-3.5 w-3.5 shrink-0 text-[var(--text-primary)] opacity-85" />
            <h1 className="text-[22px] sm:text-[25px] font-semibold tracking-tight text-[var(--text-strong)]">
              {title}
            </h1>
          </div>

          <p className="mt-1.5 text-[13px] leading-relaxed text-[var(--text-body)]">
            {description}
          </p>
        </div>

        {actions ? (
          <div className="relative z-10 flex shrink-0 flex-wrap items-center gap-2.5">
            {actions}
          </div>
        ) : null}
      </div>

      {footer ? <div className="relative z-10 mt-4 pt-3 border-t border-[var(--border-divider)]/80">{footer}</div> : null}
    </Card>
  );
}
