export const SEARCH_PULL_DISTANCE = 630;
export const SEARCH_PULL_THRESHOLD = SEARCH_PULL_DISTANCE * 2 / 3;

/** Downward momentum contributes less; reversal stays direct and predictable. */
export function searchPullDelta(delta: number, elapsedMs: number): number {
  const distance = Math.min(100, Math.abs(delta));
  if (delta < 0) return -distance;
  const speed = Math.abs(delta) / Math.max(8, elapsedMs);
  // Normal gestures stay nearly linear. Only high-speed flicks are damped,
  // using a gentle square-root curve rather than a heavy linear resistance.
  return distance / Math.sqrt(1 + Math.max(0, speed - 1.8) * 0.45);
}
