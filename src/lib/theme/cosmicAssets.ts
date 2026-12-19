export type CosmicArtworkVariant =
  | "planetary-horizon"
  | "saturn-rings"
  | "spiral-galaxy"
  | "lunar-surface"
  | "starfield";

export type CosmicBackdropPlacement = "hero" | "corner" | "ambient";

export const COSMIC_ARTWORK_PATHS: Record<
  Exclude<CosmicArtworkVariant, "starfield">,
  string
> = {
  "planetary-horizon": "/cosmic/planetary-horizon.webp",
  "saturn-rings": "/cosmic/saturn-rings.webp",
  "spiral-galaxy": "/cosmic/spiral-galaxy.webp",
  "lunar-surface": "/cosmic/lunar-surface.webp",
};
