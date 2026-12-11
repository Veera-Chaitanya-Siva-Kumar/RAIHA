export type FloatingMenuPlacement = "bottom" | "top";

export interface TriggerRectLike {
  top: number;
  bottom: number;
  left: number;
  right: number;
}

export interface FloatingMenuCoords {
  top: number;
  left: number;
  maxHeight: number;
  placement: FloatingMenuPlacement;
}

/**
 * Computes fixed viewport coordinates for a trigger-aligned actions menu.
 * Automatically flips upward when space below the trigger cannot fit the menu
 * and more space is available above.
 */
export function calculateFloatingMenuPosition({
  triggerRect,
  menuWidth,
  menuHeight,
  viewportWidth,
  viewportHeight,
  gap = 6,
  margin = 12,
}: {
  triggerRect: TriggerRectLike;
  menuWidth: number;
  menuHeight: number;
  viewportWidth: number;
  viewportHeight: number;
  gap?: number;
  margin?: number;
}): FloatingMenuCoords {
  const spaceBelow = Math.max(0, viewportHeight - triggerRect.bottom - margin - gap);
  const spaceAbove = Math.max(0, triggerRect.top - margin - gap);

  const shouldFlipUp = spaceBelow < menuHeight && spaceAbove > spaceBelow;
  const placement: FloatingMenuPlacement = shouldFlipUp ? "top" : "bottom";

  const availableVertical = placement === "top" ? spaceAbove : spaceBelow;
  const maxHeight = Math.max(120, availableVertical);
  const effectiveHeight = Math.min(menuHeight, maxHeight);

  const rawTop =
    placement === "top"
      ? triggerRect.top - effectiveHeight - gap
      : triggerRect.bottom + gap;
  const clampedTop = Math.max(
    margin,
    Math.min(rawTop, viewportHeight - margin - effectiveHeight)
  );

  const rawLeft = triggerRect.right - menuWidth;
  const clampedLeft = Math.max(
    margin,
    Math.min(rawLeft, viewportWidth - margin - menuWidth)
  );

  return {
    top: clampedTop,
    left: clampedLeft,
    maxHeight,
    placement,
  };
}
