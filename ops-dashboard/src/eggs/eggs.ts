// Dashboard easter eggs (docs/ARCHITECTURE-V2.md section 8). The only place with dashboard egg
// text. Shown only when /api/system says easter_eggs=true, and never on bad news.
export const EMPTY_INCIDENTS = "No open incidents. Suspiciously quiet.";
export const EMPTY_RUNS = "Nothing deployed yet. The calm before the rollout.";
export const LOADING = ["Asking Prometheus nicely", "Comparing pilot with master", "Counting 5xx so you don't have to"];
export const NOT_FOUND = "This page failed verification: 0 of 1 rounds passed.";
export const CAPTURE_ALIVE = "All capture plugins alive. Listening. Always listening.";
export const CAPTAIN = "Captain mode";
export const STREAK_MIN = 10;

export const KONAMI = ["ArrowUp", "ArrowUp", "ArrowDown", "ArrowDown", "ArrowLeft", "ArrowRight", "ArrowLeft", "ArrowRight", "b", "a"];

/** Feed keys one at a time; returns the new progress index (KONAMI.length = matched). */
export function konamiStep(index: number, key: string): number {
  if (key === KONAMI[index]) return index + 1;
  return key === KONAMI[0] ? 1 : 0;
}

export function loadingLine(tick: number): string {
  return LOADING[tick % LOADING.length];
}
