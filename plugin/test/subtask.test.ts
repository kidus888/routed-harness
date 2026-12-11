import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, test } from "vitest";
import type { Policy, PriceTable } from "../src/config.ts";
import { CacheTracker } from "../src/cost/cache-state.ts";
import type { DecisionEngine } from "../src/engines/engine.ts";
import { Router } from "../src/router.ts";
import { buildSpec } from "../src/subtask/spec.ts";
import { childInvocation, readChildEvents } from "../src/subtask/delegate.ts";
import { TraceWriter } from "../src/trace.ts";
import { buildReceipt } from "../src/ui/receipt.ts";
import type { TierSpec } from "../src/types.ts";
import { user } from "./fixtures/build.ts";

const tiers: TierSpec[] = [
  { name: "small", provider: "nvidia", modelId: "poolside/laguna-xs-2.1", defaultEffort: "medium", contextWindow: 262_144 },
  { name: "large", provider: "nvidia", modelId: "nvidia/nemotron-3-ultra-550b-a55b", defaultEffort: "medium", contextWindow: 1_000_000 },
];
const policy: Policy = {
  version: "t", tiers: ["small", "large"], defaultTier: "small", pinnedTier: "large", maxEffort: "high",
  costCeilingUsdPerTask: 2, latencyTargetMsPerCall: 60_000,
  floors: [{ name: "payments", paths: ["**/payments/**"], textPatterns: ["payments/"], minTier: "large", minEffort: "medium" }],
  stepUp: { failedCommandsLast3: 2, sameFileEdits: 4, turnsWithoutProgress: 6 },
  stepDown: { calmTurns: 4, requireTestsPassing: true },
  noSwitch: { maxSwitchesPerTask: 4, expectedRemainingCalls: 6, stickyOnRetry: true },
  directRequestsTier: "small", engineTimeoutMs: 3000,
};
const price = (input: number) => ({
  input, output: input * 5, cacheRead: input * 0.1, cacheWrite: input, cacheWrite1h: null,
  kind: "automatic" as const, ttlS: 300, effortBustsCache: false, aliases: [], source: "t",
});
const prices: PriceTable = {
  retrieved: "t", reference: { model: "nvidia/nvidia/nemotron-3-ultra-550b-a55b", why: "" },
  models: {
    "nvidia/poolside/laguna-xs-2.1": { key: "nvidia/poolside/laguna-xs-2.1", ...price(0.06) },
    "nvidia/nvidia/nemotron-3-ultra-550b-a55b": { key: "nvidia/nvidia/nemotron-3-ultra-550b-a55b", ...price(0.3) },
  },
  byAlias: new Map([["nvidia/poolside/laguna-xs-2.1", "nvidia/poolside/laguna-xs-2.1"], ["nvidia/nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nvidia/nemotron-3-ultra-550b-a55b"]]),
};
const fixed = (tier: string): DecisionEngine => ({
  name: "fixed", advise: async (input) => ({ engine: "fixed", tier, effort: "medium", confidence: 1, rationale: `saw ${input.reason}`, latencyMs: 0 }),
});
const find = (provider: string, id: string) => ({ provider, id, api: "x" }) as any;

function setup(engine: DecisionEngine = fixed("small")) {
  const dir = mkdtempSync(join(tmpdir(), "rh-sub-"));
  let t = 1_000_000;
  const trace = new TraceWriter(dir, { config: "D", taskId: "task-1", attempt: 1 });
  const r = new Router({ policy, tiers, prices, engine, tracker: new CacheTracker(), trace, now: () => (t += 100) });
  return { r, trace, dir };
}
const lines = (dir: string, f: string) => readFileSync(join(dir, f), "utf8").trim().split("\n").map((l) => JSON.parse(l));

describe("sub-task spec", () => {
  test("contains the goal, the acceptance check, the files and the truncated last error, and no conversation", () => {
    const spec = buildSpec({ goal: "Write a failing test for empty input", acceptance: "pytest tests/test_parse.py fails on the bug",
      files: ["src/parse.py", "tests/test_parse.py"], lastError: "E".repeat(5000) }, ["payments: large/medium"]);
    expect(spec).toContain("## Goal\nWrite a failing test for empty input");
    expect(spec).toContain("## Acceptance check\npytest tests/test_parse.py fails on the bug");
    expect(spec).toContain("- src/parse.py\n- tests/test_parse.py");
    expect(spec.match(/E/g)!.length).toBeLessThanOrEqual(2000 + 10);
    expect(spec).toContain("payments: large/medium");
    expect(spec).not.toMatch(/assistant:|user:/i);
  });
});

describe("Router.routeSubtask", () => {
  test("records a sub-task decision with spec metadata and a cold cache, and leaves the parent's model alone", async () => {
    const { r, dir } = setup(fixed("small"));
    await r.route({ reason: "user", messages: [user("Fix the parser crash on empty input")] }, find);
    const before = structuredClone(r.state);
    const spec = buildSpec({ goal: "Run the parser tests", acceptance: "summary of failures", files: [] }, []);
    const out = await r.routeSubtask("Run the parser tests", spec, find);
    expect(out.choice).toMatchObject({ tier: "small", provider: "nvidia" });
    expect(r.state.lastChoice).toEqual(before.lastChoice);
    expect(r.state.switches).toBe(before.switches);
    const d = lines(dir, "decisions.jsonl").at(-1);
    expect(d).toMatchObject({ level: "subtask", reason: "subtask", subtask: { specChars: spec.length, contextReceived: "spec only" } });
    expect(d.subtask.specSha256).toMatch(/^[0-9a-f]{64}$/);
    expect(d.engine.output.rationale).toBe("saw subtask");
    expect(d.estimate.cacheNext.warm).toBe(false);
  });

  test("policy floors apply to sub-tasks too (a payments goal never runs on the small tier)", async () => {
    const { r } = setup(fixed("small"));
    const spec = buildSpec({ goal: "Fix the rounding", acceptance: "tests pass", files: ["src/payments/invoice.py"] }, []);
    const out = await r.routeSubtask("Fix the rounding", spec, find);
    expect(out.choice.tier).toBe("large");
  });
});

describe("floors carry over from the parent", () => {
  test("a neutral sub-task of a task that names payments/ still runs on the large tier", async () => {
    const { r } = setup(fixed("small"));
    await r.route({ reason: "user", messages: [user("Rounding is off in payments/invoice.py")] }, find);
    const spec = buildSpec({ goal: "Run the test suite and list failures", acceptance: "a list of failing tests", files: [] }, []);
    const out = await r.routeSubtask("Run the test suite and list failures", spec, find);
    expect(out.choice.tier).toBe("large");
    expect(out.record.policy.floorsApplied).toEqual(["floor:payments"]);
  });

  test("without a floor the same sub-task follows the engine's advice (small)", async () => {
    const { r } = setup(fixed("small"));
    await r.route({ reason: "user", messages: [user("Rounding is off in report.py")] }, find);
    const spec = buildSpec({ goal: "Run the test suite and list failures", acceptance: "a list of failing tests", files: [] }, []);
    expect((await r.routeSubtask("Run the test suite", spec, find)).choice.tier).toBe("small");
  });
});

describe("receipt with sub-tasks and advisor calls", () => {
  test("splits cost by kind, counts the child's usage, and leaves advisor calls out of the pinned replay", async () => {
    const { r, trace } = setup(fixed("small"));
    const u = (input: number, output = 10) => ({ input, output, cacheRead: 0, cacheWrite: 0, totalTokens: input + output, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } });
    await r.route({ reason: "user", messages: [user("Fix report.py")] }, find);
    r.onAssistantMessage({ provider: "nvidia", model: "poolside/laguna-xs-2.1", usage: u(1000) });
    const sub = await r.routeSubtask("Run tests", buildSpec({ goal: "Run tests", acceptance: "list", files: [] }, []), find);
    r.onSubtaskUsage(sub.record.decisionId, { provider: "nvidia", model: "poolside/laguna-xs-2.1", usage: u(500) });
    const withoutAdvisor = buildReceipt(trace.usages, trace.decisions, prices, "nvidia/nvidia/nemotron-3-ultra-550b-a55b");
    trace.usage({ schema: "route-usage/1", ts: "t", decisionId: null, kind: "advisor", provider: "nvidia", model: "poolside/laguna-xs-2.1", usage: u(1600, 80), pricedUsd: 0.0001, latencyMs: 900 });
    const rec = buildReceipt(trace.usages, trace.decisions, prices, "nvidia/nvidia/nemotron-3-ultra-550b-a55b");
    expect(rec.byKind.call.calls).toBe(1);
    expect(rec.byKind.subtask.calls).toBe(1);
    expect(rec.byKind.advisor).toEqual({ calls: 1, usd: 0.0001 });
    expect(rec.subtasks).toBe(1);
    expect(rec.pinnedEstimateUsd).toBeCloseTo(withoutAdvisor.pinnedEstimateUsd!, 12);
    expect(r.state.spentUsd).toBeGreaterThan(0);
  });
});

describe("child process", () => {
  test("runs Pi once, on the chosen model and effort, with routing off and no further delegation", () => {
    const inv = childInvocation({ tier: "small", provider: "nvidia", modelId: "poolside/laguna-xs-2.1", effort: "high" }, "SPEC", { PATH: "/bin", NVIDIA_API_KEY: "k" });
    expect(inv.args).toEqual(expect.arrayContaining(["--mode", "json", "-p", "--no-session", "--provider", "nvidia", "--model", "poolside/laguna-xs-2.1", "--thinking", "high"]));
    expect(inv.args.at(-1)).toBe("SPEC");
    expect(inv.env).toMatchObject({ ROUTER_CHILD: "1", ROUTER_MODE: "off", NVIDIA_API_KEY: "k" });
  });

  test("reads the child's final answer and every assistant message's usage from its JSON events", () => {
    const u = (input: number) => ({ input, output: 5, cacheRead: 0, cacheWrite: 0, totalTokens: input + 5, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } });
    const events = [
      { type: "message_end", message: { role: "user", content: "SPEC" } },
      { type: "message_end", message: { role: "assistant", provider: "nvidia", model: "poolside/laguna-xs-2.1", usage: u(100), stopReason: "toolUse", content: [{ type: "toolCall", name: "bash" }] } },
      { type: "message_end", message: { role: "assistant", provider: "nvidia", model: "poolside/laguna-xs-2.1", usage: u(200), stopReason: "stop", content: [{ type: "text", text: "3 tests fail in test_parse.py" }] } },
    ].map((e) => JSON.stringify(e)).join("\n") + "\nnot json\n";
    const r = readChildEvents(events);
    expect(r.finalText).toBe("3 tests fail in test_parse.py");
    expect(r.usages.map((x) => x.usage.input)).toEqual([100, 200]);
    expect(r.stopReason).toBe("stop");
  });
});
