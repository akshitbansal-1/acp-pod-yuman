import { describe, expect, it } from "vitest";
import fixture from "./test/run-fixture.json";
import type { RunDetail } from "./api/client";
import { ago, findings, linkEvidence, progress, runEvidence, signalSeries } from "./format";

const run = fixture as unknown as RunDetail;

describe("format", () => {
  it("builds per-signal pilot and master series with breaches", () => {
    expect(signalSeries(run.rounds)).toEqual({
      p99_latency: [
        { n: 1, pilot: 0.05, master: 0.048, breached: false },
        { n: 2, pilot: 0.144, master: 0.048, breached: true },
      ],
    });
  });

  it("collects evidence once with its round and check", () => {
    expect(runEvidence(run.rounds)).toMatchObject([{ id: "ev1", round: 2, check: "pilot_vs_master" }]);
  });

  it("summarises findings per round", () => {
    expect(findings(run.rounds[0])).toBe("all checks pass");
    expect(findings(run.rounds[1])).toContain("pilot_vs_master: p99_latency");
  });

  it("links only evidence ids the run has", () => {
    const out = linkEvidence(run.notes[0].markdown, new Set(["ev1"]));
    expect(out).toContain("[**ev1**](#ev-ev1)");
    expect(out).toContain("- **ev9** tool evidence");
  });

  it("formats age and progress", () => {
    const now = Date.parse("2026-12-02T10:10:00Z");
    expect(ago("2026-12-02T10:09:30Z", now)).toBe("30s ago");
    expect(ago("2026-12-02T08:10:00Z", now)).toBe("2h ago");
    expect(ago(null)).toBe("-");
    expect(progress({ data: { rounds: [1, 2, 3] }, profile_snapshot: { verify: { rounds: 10 } } })).toBe("round 3 of 10");
  });
});
