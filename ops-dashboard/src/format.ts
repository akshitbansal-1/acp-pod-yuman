// Pure helpers: data shaping for pages and charts (unit tested in format.test.ts).
import type { Round } from "./api/client";

export interface Evidence {
  id: string;
  kind: string;
  summary: string;
  link?: string | null;
  command?: string | null;
  round: number;
  check: string;
}

export interface SignalPoint {
  n: number;
  pilot: number | null;
  master: number | null;
  breached: boolean;
}

type CheckResult = {
  check: string;
  status: string;
  summary: string;
  evidence?: Omit<Evidence, "round" | "check">[];
  data?: { signals?: Record<string, { pilot?: number; master?: number; breached?: boolean }> };
};

const results = (round: Round) => round.results as unknown as CheckResult[];

/** Per signal, the canary (pilot) and baseline (master) value of each round. */
export function signalSeries(rounds: Round[]): Record<string, SignalPoint[]> {
  const out: Record<string, SignalPoint[]> = {};
  for (const round of rounds) {
    for (const r of results(round)) {
      if (r.check !== "pilot_vs_master") continue;
      for (const [name, s] of Object.entries(r.data?.signals ?? {})) {
        (out[name] ??= []).push({
          n: round.n,
          pilot: typeof s.pilot === "number" ? s.pilot : null,
          master: typeof s.master === "number" ? s.master : null,
          breached: Boolean(s.breached),
        });
      }
    }
  }
  return out;
}

/** Every evidence item of a run, once, in round order. */
export function runEvidence(rounds: Round[]): Evidence[] {
  const seen = new Map<string, Evidence>();
  for (const round of rounds)
    for (const r of results(round))
      for (const e of r.evidence ?? [])
        if (!seen.has(e.id)) seen.set(e.id, { ...e, round: round.n, check: r.check });
  return [...seen.values()];
}

/** Checks that said something in a round (everything except pass). */
export function findings(round: Round): string {
  const bad = results(round).filter((r) => r.status !== "pass");
  return bad.map((r) => `${r.check}: ${r.summary}`).join("; ") || "all checks pass";
}

/** Turn `**ev3**` in a note into a link to the evidence list, only for ids the run has. */
export function linkEvidence(markdown: string, known: Set<string>): string {
  return markdown.replace(/\*\*(ev\d+)\*\*/g, (whole, id: string) =>
    known.has(id) ? `[**${id}**](#ev-${id})` : whole,
  );
}

export function ago(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "-";
  const s = Math.round((now - new Date(iso).getTime()) / 1000);
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

export function shortTime(iso: string | null | undefined): string {
  return iso ? new Date(iso).toISOString().slice(0, 19).replace("T", " ") + "Z" : "-";
}

/** "round 3 of 10" for a deploy_verify run in progress. */
export function progress(run: { data: Record<string, unknown>; profile_snapshot?: Record<string, unknown> | null }): string {
  const done = Array.isArray(run.data.rounds) ? run.data.rounds.length : 0;
  const verify = (run.profile_snapshot?.verify ?? {}) as { rounds?: number };
  return verify.rounds ? `round ${done} of ${verify.rounds}` : `round ${done}`;
}
