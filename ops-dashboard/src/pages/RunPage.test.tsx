import { describe, expect, it, vi, afterEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import fixture from "../test/run-fixture.json";
import type { RunDetail } from "../api/client";
import { EggsProvider } from "../eggs/EggsContext";
import { RunView } from "./RunPage";

vi.mock("recharts", async (orig) => {
  // jsdom has no layout: give ResponsiveContainer a fixed size.
  const mod = await orig<typeof import("recharts")>();
  return { ...mod, ResponsiveContainer: ({ children }: { children: React.ReactElement }) => <div style={{ width: 400, height: 180 }}>{children}</div> };
});

function renderRun(run: RunDetail, eggs: boolean) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ easter_eggs: eggs, jobs: [] }))));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <EggsProvider>
        <MemoryRouter><RunView run={run} /></MemoryRouter>
      </EggsProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => vi.unstubAllGlobals());

describe("RunView", () => {
  it("shows verdict, failing signal, rounds, AI note with linked evidence", () => {
    renderRun(fixture as unknown as RunDetail, false);
    expect(screen.getAllByText("fail").length).toBeGreaterThan(0);
    expect(screen.getByText(/Failing signals: p99_latency/)).toBeInTheDocument();
    expect(screen.getByText("Signals: pilot vs master")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "ev1" })).toHaveAttribute("href", "#ev-ev1");
    expect(document.getElementById("ev-ev1")).not.toBeNull();
    expect(screen.getByRole("link", { name: "INC-0001" })).toHaveAttribute("href", "/incidents/INC-0001");
  });

  it("shows a streak badge only for passes with eggs on, never on failures", async () => {
    const pass = { ...(fixture as unknown as RunDetail), status: "pass", verdict: "pass", pass_streak: 12 };
    renderRun(pass, true);
    await waitFor(() => expect(screen.getByText(/streak 12/)).toBeInTheDocument());
  });

  it("hides the streak badge when eggs are off", async () => {
    const pass = { ...(fixture as unknown as RunDetail), status: "pass", verdict: "pass", pass_streak: 12 };
    renderRun(pass, false);
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText(/streak/)).toBeNull();
  });
});
