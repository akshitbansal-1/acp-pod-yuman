import { describe, expect, it } from "vitest";
import { KONAMI, konamiStep, LOADING, loadingLine } from "./eggs";

describe("eggs", () => {
  it("matches the Konami code and restarts on a wrong key", () => {
    let i = 0;
    for (const key of KONAMI) i = konamiStep(i, key);
    expect(i).toBe(KONAMI.length);
    expect(konamiStep(3, "x")).toBe(0);
    expect(konamiStep(2, "ArrowUp")).toBe(1);
  });

  it("rotates loading lines", () => {
    expect(loadingLine(0)).toBe(LOADING[0]);
    expect(loadingLine(LOADING.length)).toBe(LOADING[0]);
  });
});
