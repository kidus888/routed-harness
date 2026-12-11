// The body of route(): signals → engine advice → policy (floors last) → one
// decision record. Testable without Pi: the model lookup is passed in.
import { createHash } from "node:crypto";
import type { Api, Message, Model, Usage } from "@earendil-works/pi-ai";
import type { Policy, PriceTable } from "./config.ts";
import { priceFor } from "./config.ts";
import { CacheTracker, cacheKey } from "./cost/cache-state.ts";
import { estimateStayVsSwitch, priceUsage } from "./cost/switch-cost.ts";
import type { DecisionEngine } from "./engines/engine.ts";
import { applyPolicy } from "./policy.ts";
import { extractFeatures, thinkingBlocksNotFrom } from "./signals.ts";
import type { DecisionRecord, TraceWriter } from "./trace.ts";
import type { Advice, Effort, Reason, RouteChoice, TierSpec } from "./types.ts";

export interface RouterState {
  switches: number;
  spentUsd: number;
  lastChoice?: RouteChoice;
  lastAdvice?: Advice;
  latencyMsByTier: Record<string, number[]>;
  outputTokens: number[];
}

export interface RouterDeps {
  policy: Policy;
  tiers: TierSpec[];
  prices: PriceTable;
  engine: DecisionEngine;
  tracker: CacheTracker;
  trace: TraceWriter;
  now: () => number;
}

export interface RouteRequestLike {
  reason: Reason;
  messages: readonly Message[];
  signal?: AbortSignal;
}

export type FindModel = (provider: string, id: string) => Model<Api> | undefined;

/** How many recent calls of a tier feed the latency median. */
const LATENCY_WINDOW = 5;
const DEFAULT_OUTPUT_TOKENS = 500;

const median = (xs: number[]): number | null => {
  if (!xs.length) return null;
  const s = [...xs].sort((a, b) => a - b);
  const m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
};

export class Router {
  state: RouterState = { switches: 0, spentUsd: 0, latencyMsByTier: {}, outputTokens: [] };
  private pending?: { decisionId: string; at: number; tier: string };
  private seq = 0;
  /** What the parent has touched and its task text, so policy floors carry over to its sub-tasks. */
  private parentFloorText = "";
  private parentTouched: string[] = [];

  constructor(readonly deps: RouterDeps) {}

  /** Restore counters stored on the session branch (resume, fork). */
  hydrate(s: RouterState | undefined): void {
    if (s && this.seq === 0) this.state = { ...this.state, ...s };
  }

  async route(req: RouteRequestLike, find: FindModel): Promise<{ model: Model<Api>; thinkingLevel: Effort; record: DecisionRecord }> {
    const { policy, tiers, prices, tracker, trace } = this.deps;
    const t0 = this.deps.now();
    const current = this.state.lastChoice;
    const currentKey = current ? `${current.provider}/${current.modelId}` : undefined;
    const features = extractFeatures(req.messages, { currentModelKey: currentKey });
    if (req.reason !== "direct") {
      this.parentFloorText = features.taskText;
      this.parentTouched = features.touchedPaths;
    }
    const advice = await this.deps.engine.advise({ features, current, reason: req.reason, tiers }, req.signal);

    const outs = this.state.outputTokens.slice(-10);
    const expectedOutputTokens = outs.length ? Math.round(outs.reduce((a, b) => a + b, 0) / outs.length) : DEFAULT_OUTPUT_TOKENS;
    const estimateFor = (next: RouteChoice) =>
      estimateStayVsSwitch({
        current: current ?? next, next, prices, tracker, nowMs: t0,
        prefixTokens: features.prefixTokens, newTokens: features.newTokens, expectedOutputTokens,
      });

    const decisionId = `${trace.meta.taskId}#${trace.meta.attempt}#${++this.seq}`;
    const d = applyPolicy({
      id: decisionId, advice, previousAdvice: this.state.lastAdvice, features, reason: req.reason, current, policy, tiers,
      spentUsd: this.state.spentUsd, switchesSoFar: this.state.switches,
      medianLatencyMsCurrent: current ? median((this.state.latencyMsByTier[current.tier] ?? []).slice(-LATENCY_WINDOW)) : null,
      estimateFor,
    });

    let choice = d.choice;
    let model = find(choice.provider, choice.modelId);
    let error: string | undefined;
    if (!model) {
      // The chosen model is missing (catalog or credentials): fall back to the pinned tier.
      const pinned = tiers.find((t) => t.name === policy.pinnedTier)!;
      error = `model ${choice.provider}/${choice.modelId} not found; fell back to pinned ${pinned.provider}/${pinned.modelId}`;
      choice = { tier: pinned.name, provider: pinned.provider, modelId: pinned.modelId, effort: choice.effort };
      model = find(choice.provider, choice.modelId);
      if (!model) throw new Error(`routed-harness: ${error}, which is also missing`);
    }

    const chosenKey = `${choice.provider}/${choice.modelId}`;
    const switched = !!current && chosenKey !== currentKey;
    const cacheNext = tracker.state(cacheKey(choice, prices), t0, priceFor(prices, choice.provider, choice.modelId)?.ttlS ?? 0);
    const record: DecisionRecord = {
      schema: "route-decision/1",
      ts: new Date(t0).toISOString(),
      runMeta: trace.meta,
      decisionId,
      turnIndex: features.turnIndex,
      reason: req.reason,
      level: "call",
      engine: { name: advice.engine, input: { features, current, reason: req.reason }, output: advice },
      policy: { version: policy.version, rulesFired: d.rulesFired, floorsApplied: d.floorsApplied, final: choice, previous: current, switched },
      estimate: d.estimate,
      contextLoss: {
        crossProvider: switched && current!.provider !== choice.provider,
        thinkingBlocksDropped: switched ? thinkingBlocksNotFrom(req.messages, chosenKey) : 0,
        cacheResetReason: cacheNext.warm ? undefined : cacheNext.resetReason,
      },
      summary: d.summary,
      decideMs: this.deps.now() - t0,
      ...(error ? { error } : {}),
    };
    trace.decision(record);

    // Side requests (compaction summaries) do not move the session's model and
    // do not produce a message_end in the agent loop, so they are not pending.
    if (req.reason !== "direct") {
      if (switched) this.state.switches++;
      this.state.lastChoice = choice;
      this.state.lastAdvice = advice;
      this.pending = { decisionId, at: this.deps.now(), tier: choice.tier };
    }
    return { model, thinkingLevel: choice.effort, record };
  }

  /**
   * Second level of routing: pick a model and effort for a sub-task the agent
   * delegates. The engine sees only the spec (what the child will see); the
   * policy also sees the parent's task text and touched paths, so a floor that
   * holds for the task holds for its sub-tasks. The parent's model, switch
   * count and cache state are not changed: the child is a separate session,
   * so its cache starts cold.
   */
  async routeSubtask(goal: string, spec: string, find: FindModel, signal?: AbortSignal): Promise<{ choice: RouteChoice; model: Model<Api>; record: DecisionRecord }> {
    const { policy, tiers, prices, trace } = this.deps;
    const t0 = this.deps.now();
    const features = extractFeatures([{ role: "user", content: spec, timestamp: t0 } as Message]);
    const advice = await this.deps.engine.advise({ features, reason: "subtask", tiers }, signal);
    const floorFeatures = {
      ...features,
      taskText: `${spec}\n${this.parentFloorText}`,
      touchedPaths: [...new Set([...this.parentTouched, ...features.touchedPaths])],
    };
    const cold = new CacheTracker();
    const estimateFor = (next: RouteChoice) => estimateStayVsSwitch({
      current: next, next, prices, tracker: cold, nowMs: t0,
      prefixTokens: 0, newTokens: Math.ceil(spec.length / 4), expectedOutputTokens: DEFAULT_OUTPUT_TOKENS,
    });
    const decisionId = `${trace.meta.taskId}#${trace.meta.attempt}#${++this.seq}`;
    const d = applyPolicy({
      id: decisionId, advice, features: floorFeatures, reason: "subtask", policy, tiers,
      spentUsd: this.state.spentUsd, switchesSoFar: 0, medianLatencyMsCurrent: null, estimateFor,
    });
    let choice = d.choice;
    let model = find(choice.provider, choice.modelId);
    let error: string | undefined;
    if (!model) {
      const pinned = tiers.find((t) => t.name === policy.pinnedTier)!;
      error = `model ${choice.provider}/${choice.modelId} not found; fell back to pinned ${pinned.provider}/${pinned.modelId}`;
      choice = { tier: pinned.name, provider: pinned.provider, modelId: pinned.modelId, effort: choice.effort };
      model = find(choice.provider, choice.modelId);
      if (!model) throw new Error(`routed-harness: ${error}, which is also missing`);
    }
    const record: DecisionRecord = {
      schema: "route-decision/1",
      ts: new Date(t0).toISOString(),
      runMeta: trace.meta,
      decisionId,
      turnIndex: features.turnIndex,
      reason: "subtask",
      level: "subtask",
      engine: { name: advice.engine, input: { features, reason: "subtask" }, output: advice },
      policy: { version: policy.version, rulesFired: d.rulesFired, floorsApplied: d.floorsApplied, final: choice, switched: false },
      estimate: d.estimate,
      contextLoss: { crossProvider: false, thinkingBlocksDropped: 0, cacheResetReason: "new child session" },
      summary: `sub-task "${goal.slice(0, 80)}": ${d.summary}`,
      decideMs: this.deps.now() - t0,
      subtask: { specChars: spec.length, specSha256: createHash("sha256").update(spec).digest("hex"), contextReceived: "spec only" },
      ...(error ? { error } : {}),
    };
    trace.decision(record);
    return { choice, model, record };
  }

  /** A sub-task child's assistant message: counted in the task's cost, linked to the sub-task decision. */
  onSubtaskUsage(decisionId: string, msg: { provider: string; model: string; usage: Usage; stopReason?: string }, latencyMs: number | null = null): void {
    const { prices, trace, now } = this.deps;
    const p = priceFor(prices, msg.provider, msg.model);
    const priced = p ? priceUsage(p, msg.usage).total : null;
    trace.usage({
      schema: "route-usage/1", ts: new Date(now()).toISOString(), decisionId, kind: "subtask",
      provider: msg.provider, model: msg.model, stopReason: msg.stopReason, usage: msg.usage, pricedUsd: priced, latencyMs,
    });
    this.state.spentUsd += priced ?? msg.usage.cost?.total ?? 0;
  }

  /** Call on every assistant message_end, routed or not (configs A and B record usage too). */
  onAssistantMessage(msg: { provider: string; model: string; thinkingLevel?: string; usage: Usage; stopReason?: string }): void {
    const { prices, tracker, trace, now } = this.deps;
    const t = now();
    const p = priceFor(prices, msg.provider, msg.model);
    const priced = p ? priceUsage(p, msg.usage).total : null;
    const pending = this.pending;
    this.pending = undefined;
    const latencyMs = pending ? t - pending.at : null;
    trace.usage({
      schema: "route-usage/1", ts: new Date(t).toISOString(), decisionId: pending?.decisionId ?? null, kind: "call",
      provider: msg.provider, model: msg.model, thinkingLevel: msg.thinkingLevel, stopReason: msg.stopReason,
      usage: msg.usage, pricedUsd: priced, latencyMs,
    });
    this.state.spentUsd += priced ?? msg.usage.cost?.total ?? 0;
    if (msg.stopReason === "error" || msg.stopReason === "aborted") return;
    if (pending && latencyMs !== null) (this.state.latencyMsByTier[pending.tier] ??= []).push(latencyMs);
    this.state.outputTokens.push(msg.usage.output);
    const tier = this.deps.tiers.find((x) => x.provider === msg.provider && x.modelId === msg.model);
    const effort = (msg.thinkingLevel ?? tier?.defaultEffort ?? "medium") as Effort;
    const prompt = msg.usage.input + msg.usage.cacheRead + msg.usage.cacheWrite;
    tracker.touch(cacheKey({ tier: tier?.name ?? "?", provider: msg.provider, modelId: msg.model, effort }, prices), t, prompt || undefined);
  }

  /** A compaction rewrites the conversation prefix: every cache is cold after it. */
  onCompaction(reason: string): void {
    this.deps.tracker.resetAll("compaction");
    this.deps.trace.event("compaction", { reason });
  }
}
