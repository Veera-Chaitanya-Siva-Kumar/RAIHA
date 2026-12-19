import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

import { COSMIC_ARTWORK_PATHS } from "../cosmicAssets";

test("COSMIC_ARTWORK_PATHS map to optimized WebP assets in public/cosmic", () => {
  const expected = [
    "planetary-horizon",
    "saturn-rings",
    "spiral-galaxy",
    "lunar-surface",
  ] as const;

  for (const key of expected) {
    const assetPath = COSMIC_ARTWORK_PATHS[key];
    assert.ok(assetPath.startsWith("/cosmic/"), `Unexpected path for ${key}: ${assetPath}`);
    assert.ok(assetPath.endsWith(".webp"), `Expected optimized WebP for ${key}`);
    const fullPath = path.join(process.cwd(), "public", assetPath.slice(1));
    assert.ok(fs.existsSync(fullPath), `Missing cosmic asset on disk: ${fullPath}`);
    const sizeBytes = fs.statSync(fullPath).size;
    assert.ok(sizeBytes > 1024 && sizeBytes < 150_000, `Unexpected file size for ${key}: ${sizeBytes}`);
  }
});

test("globals.css defines cosmic monochrome tokens for both dark and light themes plus reduced-motion rules", () => {
  const cssPath = path.join(process.cwd(), "src", "app", "globals.css");
  const css = fs.readFileSync(cssPath, "utf-8");

  const requiredTokens = [
    "--cosmic-card-bg",
    "--cosmic-rim-border",
    "--cosmic-specular-line",
    "--cosmic-hero-bg",
    "--cosmic-hero-scrim",
    "--cosmic-art-filter",
    "--cosmic-art-blend",
    "--cosmic-art-opacity",
  ];
  for (const token of requiredTokens) {
    const occurrences = css.split(token).length - 1;
    assert.ok(occurrences >= 2, `Expected dark + light definitions for ${token}, found ${occurrences}`);
  }
  assert.ok(css.includes("@media (prefers-reduced-motion: reduce)"), "Expected reduced-motion rules");
});
