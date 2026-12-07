import { describe, expect, test } from "vitest";
import { CacheTracker, cacheKey } from "../src/cost/cache-state.ts";
import { estimateCall, estimateStayVsSwitch } from "../src/cost/switch-cost.ts";
import type { ModelPrice, PriceTable } from "../src/config.ts";
import type { RouteChoice } from "../src/types.ts";

// Brief's worked example: base input 1.0/M, cheap = 1/5 of that, read 0.05x, write 1.25x.
function mp(key: string, input: number, kind: ModelPrice["kind"] = "explicit-write", bust = false): ModelPrice {
  return {
    key, input, output: input * 5, cacheRead: input * 0.05, cacheWrite: input * 1.25, cacheWrite1h: null,
    kind, ttlS: 300, effortBustsCache: bust, aliases: [], source: "test",
  };
}
function table(...ms: ModelPrice[]): PriceTable {
  const models = Object.fromEntries(ms.map((m) => [m.key, m]));
  return { retrieved: "x", reference: { model: ms[0].key, why: "" }, models, byAlias: new Map(ms.map((m) => [m.key, m.key])) };
}
const big: RouteChoice = { tier: "large", provider: "a", modelId: "big", effort: "medium" };
const cheap: RouteChoice = { tier: "small", provider: "a", modelId: "cheap", effort: "medium" };
const prices = table(mp("a/big", 1.0), mp("a/cheap", 0.2));
const M = 1e-6;
const base = { prefixTokens: 60_000, newTokens: 0, expectedOutputTokens: 0 };

describe("estimateStayVsSwitch", () => {
  test("warm 60k prefix: stay 3,000 token-equivalents, switch to 1/5 price 15,000", () => {
    const tracker = new CacheTracker();
    tracker.touch(cacheKey(big, prices), 0);
    const e = estimateStayVsSwitch({ ...base, current: big, next: cheap, prices, tracker, nowMs: 10_000 });
    expect(e.cacheCurrent.warm).toBe(true);
    expect(e.cacheNext).toMatchObject({ warm: false, resetReason: "never" });
    expect(e.stayUsd).toBeCloseTo(3_000 * M, 12);
    expect(e.switchUsd).toBeCloseTo(15_000 * M, 12);
    // per-call saving warm vs warm: 60k*(0.05 - 0.01) = 2,400; payback (15,000-3,000)/2,400 = 5
    expect(e.perCallSavingUsd).toBeCloseTo(2_400 * M, 12);
    expect(e.paybackCalls).toBeCloseTo(5, 6);
  });

  test("cold current cache (age > ttl): stay costs a full write, switch is cheaper", () => {
    const tracker = new CacheTracker();
    tracker.touch(cacheKey(big, prices), 0);
    const e = estimateStayVsSwitch({ ...base, current: big, next: cheap, prices, tracker, nowMs: 301_000 });
    expect(e.cacheCurrent).toMatchObject({ warm: false, resetReason: "idle" });
    expect(e.stayUsd).toBeCloseTo(0.075, 9);
    expect(e.switchUsd).toBeCloseTo(0.015, 9);
    expect(e.paybackCalls).toBe(0);
  });

  test("automatic-cache provider has no write premium on a cold call", () => {
    const p = table(mp("o/big", 1.0, "automatic"), mp("o/cheap", 0.2, "automatic"));
    const c1 = { ...big, provider: "o" }, c2 = { ...cheap, provider: "o" };
    const tracker = new CacheTracker();
    tracker.touch(cacheKey(c1, p), 0);
    const e = estimateStayVsSwitch({ ...base, current: c1, next: c2, prices: p, tracker, nowMs: 1_000 });
    expect(e.switchUsd).toBeCloseTo(60_000 * 0.2 * M, 12);
  });

  test("paybackCalls is null when the next model is not cheaper per call", () => {
    const tracker = new CacheTracker();
    tracker.touch(cacheKey(cheap, prices), 0);
    const e = estimateStayVsSwitch({ ...base, current: cheap, next: big, prices, tracker, nowMs: 1_000 });
    expect(e.paybackCalls).toBeNull();
  });

  test("unpriced model gives null estimates, not 0", () => {
    const tracker = new CacheTracker();
    const unknown = { ...cheap, modelId: "mystery" };
    const e = estimateStayVsSwitch({ ...base, current: big, next: unknown, prices, tracker, nowMs: 0 });
    expect(e.stayUsd).toBeNull();
    expect(e.switchUsd).toBeNull();
    expect(e.paybackCalls).toBeNull();
  });

  test("effort change is a cold switch when effortBustsCache, a warm stay when not", () => {
    const high = { ...big, effort: "high" as const };
    for (const [bust, warm] of [[true, false], [false, true]] as const) {
      const p = table(mp("a/big", 1.0, "explicit-write", bust));
      const tracker = new CacheTracker();
      tracker.touch(cacheKey(big, p), 0);
      const e = estimateStayVsSwitch({ ...base, current: big, next: high, prices: p, tracker, nowMs: 1_000 });
      expect(e.cacheNext.warm).toBe(warm);
    }
  });
});

describe("long-context price tiers", () => {
  // haiku-like: 0.1/M input, x5 above 100k prompt tokens (Pi 1.8.0 catalog shape)
  const tiered: ModelPrice = {
    ...mp("a/tiered", 0.1),
    tiers: [{ inputTokensAbove: 100_000, input: 0.5, output: 2.5, cacheRead: 0.05, cacheWrite: 0.625 }],
  };
  const t = table(tiered);
  const warm = { warm: true, ageS: 1, ttlS: 300 } as const;

  test("below the threshold uses base prices", () => {
    expect(estimateCall(tiered, warm, 90_000, 1_000, 0)).toBeCloseTo((90_000 * 0.005 + 1_000 * 0.125) * M, 12);
  });

  test("above the threshold (prefix + new) every token is priced at the tier", () => {
    expect(estimateCall(tiered, warm, 100_000, 1_000, 100)).toBeCloseTo((100_000 * 0.05 + 1_000 * 0.625 + 100 * 2.5) * M, 12);
  });

  test("price table carries tiers", () => {
    expect(t.models["a/tiered"].tiers?.[0].inputTokensAbove).toBe(100_000);
  });
});

describe("partial prefix cached on the next model", () => {
  test("switching back to a model warm on an older, shorter prompt: only that part is cached", () => {
    // Seen in experiments/fake (call 7): mini last ran at a 3,416-token prompt;
    // switching back at 3,900 tokens read 3,416 from cache and paid input on the rest.
    const p = table(mp("o/mini", 0.1, "automatic"), mp("a/big", 2.0));
    const mini = { ...cheap, provider: "o", modelId: "mini" }, bigc = { ...big, modelId: "big" };
    const tracker = new CacheTracker();
    tracker.touch(cacheKey(mini, p), 0, 3_416);
    tracker.touch(cacheKey(bigc, p), 10_000, 3_900);
    const e = estimateStayVsSwitch({ prefixTokens: 3_900, newTokens: 100, expectedOutputTokens: 0, current: bigc, next: mini, prices: p, tracker, nowMs: 20_000 });
    // mini: 3,416 cached at 0.005 + (484 + 100) uncached at 0.1
    expect(e.switchUsd).toBeCloseTo((3_416 * 0.005 + 584 * 0.1) * M, 12);
    // big (current) holds the whole prefix: 3,900 at read 0.1 + 100 new at write 2.5
    expect(e.stayUsd).toBeCloseTo((3_900 * 0.1 + 100 * 2.5) * M, 12);
  });
});
