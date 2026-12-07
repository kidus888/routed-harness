import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, test } from "vitest";
import type { Policy, PriceTable } from "../src/config.ts";
import { CacheTracker } from "../src/cost/cache-state.ts";
import type { DecisionEngine } from "../src/engines/engine.ts";
import { withTimeout } from "../src/engines/engine.ts";
import { Router } from "../src/router.ts";
import { TraceWriter } from "../src/trace.ts";
import { buildReceipt, formatReceipt } from "../src/ui/receipt.ts";
import type { TierSpec } from "../src/types.ts";
import { assistant, turn, user } from "./fixtures/build.ts";

const tiers: TierSpec[] = [
  { name: "small", provider: "openai", modelId: "mini", defaultEffort: "medium", contextWindow: 272_000 },
  { name: "large", provider: "anthropic", modelId: "big", defaultEffort: "medium", contextWindow: 1_000_000 },
];
const policy: Policy = {
  version: "t", tiers: ["small", "large"], defaultTier: "small", pinnedTier: "large", maxEffort: "high",
  costCeilingUsdPerTask: 2, latencyTargetMsPerCall: 60_000, floors: [],
  stepUp: { failedCommandsLast3: 2, sameFileEdits: 4, turnsWithoutProgress: 6 },
  stepDown: { calmTurns: 4, requireTestsPassing: true },
  noSwitch: { maxSwitchesPerTask: 4, expectedRemainingCalls: 6, stickyOnRetry: true },
  directRequestsTier: "small", engineTimeoutMs: 3000,
};
const price = (input: number) => ({
  input, output: input * 5, cacheRead: input * 0.1, cacheWrite: input * 1.25, cacheWrite1h: null,
  kind: "explicit-write" as const, ttlS: 300, effortBustsCache: false, aliases: [], source: "t",
});
const prices: PriceTable = {
  retrieved: "t", reference: { model: "anthropic/big", why: "" },
  models: { "openai/mini": { key: "openai/mini", ...price(0.1) }, "anthropic/big": { key: "anthropic/big", ...price(2) } },
  byAlias: new Map([["openai/mini", "openai/mini"], ["anthropic/big", "anthropic/big"]]),
};
const fixed = (tier: string): DecisionEngine => ({
  name: "fixed", advise: async () => ({ engine: "fixed", tier, effort: "medium", confidence: 1, rationale: "", latencyMs: 0 }),
});
const find = (provider: string, id: string) => ({ provider, id, api: "x" }) as any;
const usage = (o: Partial<Record<"input" | "output" | "cacheRead" | "cacheWrite", number>>) => ({
  input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 }, ...o,
});

function setup(engine: DecisionEngine = fixed("small")) {
  const dir = mkdtempSync(join(tmpdir(), "rh-trace-"));
  let t = 1_000_000;
  const trace = new TraceWriter(dir, { config: "D", taskId: "task-1", attempt: 1 });
  const r = new Router({ policy, tiers, prices, engine, tracker: new CacheTracker(), trace, now: () => (t += 100) });
  return { r, trace, dir };
}
const lines = (dir: string, f: string) => readFileSync(join(dir, f), "utf8").trim().split("\n").map((l) => JSON.parse(l));

describe("Router", () => {
  test("writes exactly one decision record per route() call with estimate and rulesFired", async () => {
    const { r, dir } = setup();
    await r.route({ reason: "user", messages: [user("fix typo")] }, find);
    await r.route({ reason: "continuation", messages: [user("fix typo"), ...turn("bash", { command: "ls" }, "a")] }, find);
    const ds = lines(dir, "decisions.jsonl");
    expect(ds).toHaveLength(2);
    for (const d of ds) {
      expect(d.schema).toBe("route-decision/1");
      expect(d.estimate).toHaveProperty("stayUsd");
      expect(Array.isArray(d.policy.rulesFired)).toBe(true);
      expect(d.runMeta).toEqual({ config: "D", taskId: "task-1", attempt: 1 });
    }
    expect(ds[0].policy.final.modelId).toBe("mini");
  });

  test("usage record links to the decision id that produced the call, and priced cost accrues", async () => {
    const { r, dir } = setup();
    const { record } = await r.route({ reason: "user", messages: [user("x")] }, find);
    r.onAssistantMessage({ provider: "openai", model: "mini", usage: usage({ input: 1_000_000 }), stopReason: "stop" });
    const u = lines(dir, "usage.jsonl");
    expect(u[0].decisionId).toBe(record.decisionId);
    expect(u[0].pricedUsd).toBeCloseTo(0.1, 9);
    expect(u[0].latencyMs).toBeGreaterThan(0);
    expect(r.state.spentUsd).toBeCloseTo(0.1, 9);
  });

  test("engine that throws → request still routed (cheapest tier on first call) and advice.error recorded", async () => {
    const { r } = setup(withTimeout({ name: "boom", advise: async () => { throw new Error("429"); } }, 50));
    const out = await r.route({ reason: "user", messages: [user("x")] }, find);
    expect(out.model.id).toBe("mini");
    expect(out.record.engine.output.error).toBe("429");
  });

  test("direct request goes to direct_requests_tier and does not change state", async () => {
    const { r } = setup(fixed("large"));
    await r.route({ reason: "user", messages: [user("x")] }, find);
    const before = structuredClone(r.state);
    const out = await r.route({ reason: "direct", messages: [user("summarize")] }, find);
    expect(out.model.id).toBe("mini");
    expect(r.state.lastChoice).toEqual(before.lastChoice);
    expect(r.state.switches).toBe(0);
  });

  test("cross-provider switch records crossProvider true and thinkingBlocksDropped", async () => {
    const { r } = setup(fixed("small"));
    await r.route({ reason: "user", messages: [user("x")] }, find);
    r.onAssistantMessage({ provider: "openai", model: "mini", usage: usage({ input: 100 }), stopReason: "toolUse" });
    const msgs = [
      user("x"),
      ...turn("bash", { command: "make" }, "err", true, { provider: "openai", model: "mini", thinking: true }),
      ...turn("bash", { command: "make" }, "err", true, { provider: "openai", model: "mini", thinking: true }),
    ];
    const out = await r.route({ reason: "continuation", messages: msgs }, find);
    expect(out.record.policy.rulesFired).toContain("step_up.failures");
    expect(out.record.policy.switched).toBe(true);
    expect(out.record.contextLoss).toMatchObject({ crossProvider: true, thinkingBlocksDropped: 2, cacheResetReason: "never" });
    expect(r.state.switches).toBe(1);
  });

  test("compaction makes the current cache cold and is logged as an event", async () => {
    const { r, dir } = setup(fixed("large"));
    await r.route({ reason: "user", messages: [user("x")] }, find);
    r.onAssistantMessage({ provider: "anthropic", model: "big", usage: usage({ cacheWrite: 5000 }), stopReason: "stop" });
    r.onCompaction("threshold");
    const out = await r.route({ reason: "continuation", messages: [user("x"), assistant([], { provider: "anthropic", model: "big", usage: { cacheWrite: 5000 } })] }, find);
    expect(out.record.estimate.cacheCurrent).toMatchObject({ warm: false, resetReason: "compaction" });
    expect(lines(dir, "events.jsonl")[0]).toMatchObject({ kind: "compaction", reason: "threshold" });
  });

  test("missing model falls back to the pinned tier and records the error", async () => {
    const { r } = setup(fixed("small"));
    const out = await r.route({ reason: "user", messages: [user("x")] }, (p, id) => (id === "mini" ? undefined : find(p, id)));
    expect(out.model.id).toBe("big");
    expect(out.record.error).toMatch(/not found/);
  });
});

describe("receipt", () => {
  test("cacheHitRate = cacheRead/(input+cacheRead+cacheWrite); pinned estimate reprices at A's prices", async () => {
    const { r, trace } = setup(fixed("small"));
    await r.route({ reason: "user", messages: [user("x")] }, find);
    r.onAssistantMessage({ provider: "openai", model: "mini", usage: usage({ input: 1000, cacheRead: 8000, cacheWrite: 1000, output: 100 }), stopReason: "stop" });
    const rc = buildReceipt(trace.usages, trace.decisions, prices, "anthropic/big");
    expect(rc.cacheHitRate).toBeCloseTo(0.8, 9);
    // mini: 1000*0.1 + 8000*0.01 + 1000*0.125 + 100*0.5 = 355 per M
    expect(rc.usd.total).toBeCloseTo(355e-6, 12);
    // pinned replay: first call is cold on big, so all 10,000 prompt tokens are written: 10000*2.5 + 100*10
    expect(rc.pinnedEstimateUsd).toBeCloseTo(26_000e-6, 12);
    expect(rc.pinnedEstimateLabel).toMatch(/^ESTIMATE/);
    expect(formatReceipt(rc)).toMatch(/Cache hit rate: 80.0%/);
  });

  test("routing off (no decisions) still gives model mix, cost and cache hit rate", () => {
    const { r, trace } = setup();
    r.onAssistantMessage({ provider: "anthropic", model: "big", usage: usage({ input: 10, cacheRead: 90 }), stopReason: "stop" });
    const rc = buildReceipt(trace.usages, trace.decisions, prices, "anthropic/big");
    expect(rc.decisions).toBe(0);
    expect(rc.modelMix).toEqual([{ model: "anthropic/big", calls: 1, usd: expect.any(Number) }]);
    expect(rc.cacheHitRate).toBeCloseTo(0.9, 9);
    expect(trace.usages[0].decisionId).toBeNull();
  });
});

describe("pinned estimate replays the calls with the pinned model's cache kept warm", () => {
  test("cache misses caused by switching are not charged to the pinned model", () => {
    const { r, trace } = setup();
    // call 1 on mini (cold), call 2 switched to big (cold again: a miss the pinned run would not have)
    r.onAssistantMessage({ provider: "openai", model: "mini", usage: usage({ input: 3000, output: 10 }), stopReason: "toolUse" });
    r.onAssistantMessage({ provider: "anthropic", model: "big", usage: usage({ cacheWrite: 3500, output: 10 }), stopReason: "stop" });
    const rc = buildReceipt(trace.usages, trace.decisions, prices, "anthropic/big");
    // pinned big: call 1 cold 3000 write; call 2 has 3000 cached (read) + 500 new (write)
    const expected = (3000 * 2.5 + 10 * 10 + 3000 * 0.2 + 500 * 2.5 + 10 * 10) * 1e-6;
    expect(rc.pinnedEstimateUsd).toBeCloseTo(expected, 12);
  });
});

describe("parseRunMeta", () => {
  test("keeps Harbor's text trial suffix as the attempt", async () => {
    const { parseRunMeta } = await import("../src/trace.ts");
    expect(parseRunMeta('{"config":"D","taskId":"t","attempt":"gjmn57i","trial":"t__gjmn57i"}')).toEqual({ config: "D", taskId: "t", attempt: "gjmn57i", trial: "t__gjmn57i" });
  });
});
