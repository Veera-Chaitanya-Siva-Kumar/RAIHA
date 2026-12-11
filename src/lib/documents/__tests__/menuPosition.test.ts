import assert from "node:assert/strict";
import test from "node:test";
import { calculateFloatingMenuPosition } from "../menuPosition";

test("opens downward when sufficient space exists below first or middle row", () => {
  const coords = calculateFloatingMenuPosition({
    triggerRect: { top: 220, bottom: 252, left: 1480, right: 1512 },
    menuWidth: 208,
    menuHeight: 184,
    viewportWidth: 1640,
    viewportHeight: 930,
  });

  assert.equal(coords.placement, "bottom");
  assert.equal(coords.top, 258);
  assert.equal(coords.left, 1512 - 208);
});

test("flips upward cleanly on bottom row when space below is insufficient", () => {
  const coords = calculateFloatingMenuPosition({
    triggerRect: { top: 820, bottom: 852, left: 1480, right: 1512 },
    menuWidth: 208,
    menuHeight: 184,
    viewportWidth: 1640,
    viewportHeight: 930,
  });

  assert.equal(coords.placement, "top");
  assert.equal(coords.top, 820 - 184 - 6);
  assert.equal(coords.left, 1512 - 208);
});

test("clamps within narrow mobile viewports without horizontal or vertical clipping", () => {
  const coords = calculateFloatingMenuPosition({
    triggerRect: { top: 540, bottom: 572, left: 140, right: 172 },
    menuWidth: 208,
    menuHeight: 184,
    viewportWidth: 390,
    viewportHeight: 640,
  });

  assert.equal(coords.placement, "top");
  assert.ok(coords.left >= 12);
  assert.ok(coords.left + 208 <= 390 - 12);
  assert.ok(coords.top >= 12);
});
