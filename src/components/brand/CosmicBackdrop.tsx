import React from "react";
import Image from "next/image";
import {
  COSMIC_ARTWORK_PATHS,
  type CosmicArtworkVariant,
  type CosmicBackdropPlacement,
} from "@/lib/theme/cosmicAssets";

export type { CosmicArtworkVariant, CosmicBackdropPlacement };
export { COSMIC_ARTWORK_PATHS };

interface CosmicBackdropProps {
  variant?: CosmicArtworkVariant;
  placement?: CosmicBackdropPlacement;
  withFlares?: boolean;
  className?: string;
}

export function CosmicStarFlare({ className = "h-3.5 w-3.5" }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
      className={className}
    >
      <path
        d="M12 1.5L14.1 9.9L22.5 12L14.1 14.1L12 22.5L9.9 14.1L1.5 12L9.9 9.9L12 1.5Z"
        fill="currentColor"
      />
    </svg>
  );
}

export function CosmicBackdrop({
  variant = "planetary-horizon",
  placement = "hero",
  withFlares = true,
  className = "",
}: CosmicBackdropProps) {
  const assetSrc =
    variant !== "starfield" ? COSMIC_ARTWORK_PATHS[variant] : null;

  const wrapperPositionClass =
    placement === "corner"
      ? "inset-y-0 right-0 w-[68%]"
      : placement === "ambient"
        ? "inset-0 w-full h-full"
        : "inset-y-0 right-0 w-full sm:w-[76%] md:w-[68%]";

  const imageFitClass =
    placement === "corner"
      ? "object-cover object-right-bottom opacity-45"
      : placement === "ambient"
        ? "object-cover object-center opacity-35"
        : "object-cover object-right";

  return (
    <div
      aria-hidden="true"
      className={`pointer-events-none absolute inset-0 overflow-hidden select-none ${className}`}
    >
      {/* Subtle pinpoint starfield + orbital arc overlay */}
      <svg
        viewBox="0 0 800 220"
        preserveAspectRatio="xMidYMid slice"
        className="absolute inset-0 h-full w-full opacity-45"
        fill="none"
      >
        <circle cx="96" cy="44" r="1" fill="var(--cosmic-star-color)" fillOpacity="0.45" />
        <circle cx="212" cy="172" r="1.1" fill="var(--cosmic-star-color)" fillOpacity="0.3" />
        <circle cx="318" cy="34" r="1.2" fill="var(--cosmic-star-color)" fillOpacity="0.4" />
        <circle cx="468" cy="56" r="1.3" fill="var(--cosmic-star-color)" fillOpacity="0.55" />
        <circle cx="590" cy="28" r="1" fill="var(--cosmic-star-color)" fillOpacity="0.45" />
        <circle cx="688" cy="176" r="1.1" fill="var(--cosmic-star-color)" fillOpacity="0.4" />
        <circle cx="754" cy="42" r="1.3" fill="var(--cosmic-star-color)" fillOpacity="0.6" />
        <path
          d="M 430 -15 Q 615 80 820 190"
          stroke="var(--cosmic-star-color)"
          strokeOpacity="0.08"
          strokeWidth="1"
        />
      </svg>

      {/* Monochrome cosmic artwork blended natively for dark and light themes */}
      {assetSrc && (
        <div className={`absolute h-full ${wrapperPositionClass}`}>
          <Image
            src={assetSrc}
            alt=""
            fill
            sizes={placement === "hero" ? "(max-width: 640px) 100vw, 76vw" : "50vw"}
            priority={placement === "hero"}
            className={`transition-opacity duration-300 ${imageFitClass}`}
            style={{
              filter: "var(--cosmic-art-filter)",
              mixBlendMode: "var(--cosmic-art-blend)" as React.CSSProperties["mixBlendMode"],
              opacity:
                placement === "hero"
                  ? ("var(--cosmic-art-opacity)" as unknown as number)
                  : undefined,
              maskImage:
                placement === "corner"
                  ? "radial-gradient(circle at 85% 75%, black 25%, transparent 78%)"
                  : "linear-gradient(90deg, transparent 0%, rgba(0,0,0,0.45) 28%, black 65%)",
              WebkitMaskImage:
                placement === "corner"
                  ? "radial-gradient(circle at 85% 75%, black 25%, transparent 78%)"
                  : "linear-gradient(90deg, transparent 0%, rgba(0,0,0,0.45) 28%, black 65%)",
            }}
          />
        </div>
      )}

      {/* Protective scrim ensuring legible foreground typography */}
      {placement === "hero" && (
        <div
          className="absolute inset-0"
          style={{ background: "var(--cosmic-hero-scrim)" }}
        />
      )}

      {/* Signature 4-pointed star flares */}
      {withFlares && placement === "hero" && (
        <>
          <CosmicStarFlare className="absolute right-[26%] top-4 h-3 w-3 text-[var(--cosmic-star-color)] opacity-65" />
          <CosmicStarFlare className="hidden sm:block absolute right-[12%] bottom-5 h-2.5 w-2.5 text-[var(--cosmic-star-color)] opacity-45" />
        </>
      )}
    </div>
  );
}
