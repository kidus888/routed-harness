import { describe, expect, test } from "vitest";
import { createEngine, withTimeout, type DecisionEngine } from "../src/engines/engine.ts";
import type { EngineInput, SessionFeatures, TierSpec } from "../src/types.ts";

const tiers: TierSpec[] = [
  { name: "small", provider: "openai", modelId: "mini", defaultEffort: "medium", contextWindow: 400_000 },
  { name: "large", provider: "anthropic", modelId: "big", defaultEffort: "medium", contextWindow: 200_000 },
];
const features = (taskText: string): SessionFeatures => ({
  turnIndex: 0, prefixTokens: 0, newTokens: 100, failedCommandsLast3: 0, failingTestsSeen: false, testsNowPassing: false,
  maxEditsSameFile: 0, turnsWithoutProgress: 0, calmTurns: 0, touchedPaths: [], taskText, thinkingBlocksFromOtherModels: 0,
});
const input = (taskText: string, current?: EngineInput["current"]): EngineInput => ({ features: features(taskText), reason: "user", tiers, current });

describe("rules engine", () => {
  const rules = createEngine("rules", {});

  test("short typo issue → small/medium", async () => {
    const a = await rules.advise(input("Fix typo in README: 'recieve' should be 'receive'."));
    expect(a).toMatchObject({ engine: "rules", tier: "small", effort: "medium" });
    expect(a.error).toBeUndefined();
  });

  test("race-condition issue → large/high", async () => {
    const a = await rules.advise(input("Intermittent race condition when two workers flush the queue."));
    expect(a).toMatchObject({ tier: "large", effort: "high" });
  });

  test("long issue naming 3+ files → large with higher confidence when cues agree", async () => {
    const t = "Deadlock between src/a.py, src/b.py and lib/c.py. " + "x".repeat(4100);
    const a = await rules.advise(input(t));
    expect(a.tier).toBe("large");
    expect(a.confidence).toBe(0.8);
  });

  test("advice is the same on every call of a task (reads only the task text)", async () => {
    const t = "Fix typo";
    const a1 = await rules.advise(input(t));
    const a2 = await rules.advise({ ...input(t), features: { ...features(t), failedCommandsLast3: 5, turnIndex: 30 } });
    expect([a2.tier, a2.effort]).toEqual([a1.tier, a1.effort]);
  });
});

describe("withTimeout", () => {
  const slow: DecisionEngine = { name: "slow", advise: () => new Promise((r) => setTimeout(() => r({} as any), 1000)) };
  const boom: DecisionEngine = { name: "boom", advise: async () => { throw new Error("rate limited"); } };
  const current = { tier: "large", provider: "anthropic", modelId: "big", effort: "medium" as const };

  test("returns fallback advice with error 'timeout' after ms", async () => {
    const a = await withTimeout(slow, 20).advise(input("x", current));
    expect(a).toMatchObject({ engine: "slow", tier: "large", error: "timeout", confidence: 0 });
  });

  test("converts a thrown error into advice.error; falls back to the cheapest tier with no current", async () => {
    const a = await withTimeout(boom, 50).advise(input("x"));
    expect(a).toMatchObject({ engine: "boom", tier: "small", error: "rate limited", confidence: 0 });
  });

  test("garbage advice (unknown tier) becomes an error", async () => {
    const junk: DecisionEngine = { name: "junk", advise: async () => ({ engine: "junk", tier: "huge", effort: "medium", confidence: 1, rationale: "", latencyMs: 0 }) };
    const a = await withTimeout(junk, 50).advise(input("x"));
    expect(a.error).toMatch(/unknown tier/);
    expect(a.tier).toBe("small");
  });
});
