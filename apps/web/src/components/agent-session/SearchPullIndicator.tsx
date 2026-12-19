import { useEffect, useState } from 'react';
import { SEARCH_PULL_DISTANCE, SEARCH_PULL_THRESHOLD } from './searchPullMotion';

function arcPath(start: number, length: number): string {
  return Array.from({ length: 49 }, (_, index) => {
    const angle = (start + length * index / 48) * Math.PI / 180;
    return `${index ? 'L' : 'M'}${16 + 12 * Math.cos(angle)},${16 + 12 * Math.sin(angle)}`;
  }).join(' ');
}

/** One continuous orbit: remaining arc -> travelling particles -> collected arc. */
export function SearchPullIndicator({ progress, loading }: { progress: number; loading: boolean }) {
  const [phase, setPhase] = useState(0);
  useEffect(() => {
    if (!loading || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    let frame = 0;
    const start = performance.now();
    const tick = (now: number) => {
      setPhase(((now - start) % 1800) / 1800);
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [loading]);
  const erased = Math.min(2 / 3, progress);
  const separation = Math.max(0, Math.min(1, (erased - 0.5) * 6));
  const elastic = 7 * (1 - Math.exp(-Math.max(0, progress * SEARCH_PULL_DISTANCE - SEARCH_PULL_THRESHOLD) / 80));
  return <svg className="search-pull-ring" width="28" height="28" viewBox="0 0 32 32" aria-hidden="true" style={{ transform: `translateY(${loading ? 0 : elastic}px)` }}>
    {loading ? <g className="search-orbit-particles">{Array.from({ length: 8 }, (_, index) => {
      // Diverge across the orbit, then close every gap at the next cycle
      // boundary. Velocity remains nonzero through collection (no dwell).
      const travel = phase + (index - 3.5) * 0.055 * Math.sin(phase * Math.PI * 2);
      const angle = 270 + index * (120 / 8) + travel * 360;
      const length = 0.15 + 14.85 * Math.pow(Math.abs(Math.cos(phase * Math.PI)), 18);
      return <path key={index} d={arcPath(angle, Math.max(0.15, length))}/>;
    })}</g> : <g className="search-pull-arc" data-progress={progress} data-ready={erased >= 2 / 3 ? 'true' : 'false'}>
      <path d={arcPath(-90 + erased * 540, 360 * (1 - erased) - separation * 24)}/>
      <circle cx={16 + 12 * Math.cos((-90 + erased * 540 + 360 * (1 - erased)) * Math.PI / 180)} cy={16 + 12 * Math.sin((-90 + erased * 540 + 360 * (1 - erased)) * Math.PI / 180)} r="1.6" fill="currentColor" stroke="none" style={{ opacity: separation }}/>
    </g>}
  </svg>;
}
