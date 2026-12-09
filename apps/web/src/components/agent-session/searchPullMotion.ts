export const SEARCH_PULL_DISTANCE = 900;
export const SEARCH_PULL_THRESHOLD = SEARCH_PULL_DISTANCE * 2 / 3;

/** Downward momentum contributes less; reversal stays direct and predictable. */
export function searchPullDelta(delta: number, elapsedMs: number): number {
  const distance = Math.min(80, Math.abs(delta));
  if (delta < 0) return -distance;
  const speed = Math.abs(delta) / Math.max(8, elapsedMs);
  return distance / (1 + Math.max(0, speed - 0.6) * 1.4);
}
