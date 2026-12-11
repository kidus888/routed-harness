// The receipt written at the end of each task: model mix, cost split, cache hit
// rate, switches, and the estimated cost of the same tokens on the pinned model.
import type { PriceTable } from "../config.ts";
import { priceFor } from "../config.ts";
import { estimateCall, priceUsage } from "../cost/switch-cost.ts";
import type { DecisionRecord, UsageRecord } from "../trace.ts";

export interface Receipt {
  modelMix: { model: string; calls: number; usd: number | null }[];
  tokens: { input: number; cacheRead: number; cacheWrite: number; output: number };
  usd: { cachedInput: number; uncachedInput: number; cacheWrite: number; output: number; total: number };
  unpricedCalls: number;
  cacheHitRate: number | null;
  pinnedModel: string;
  pinnedEstimateUsd: number | null;
  pinnedEstimateLabel: string;
  calls: number;
  decisions: number;
  switches: number;
  decideMsTotal: number;
  subtasks: number;
  /** Agent calls, sub-task child calls and engine-2 advisor calls, counted apart. */
  byKind: Record<"call" | "subtask" | "advisor", { calls: number; usd: number | null }>;
}

export function buildReceipt(usage: UsageRecord[], decisions: DecisionRecord[], prices: PriceTable, pinnedModelKey: string): Receipt {
  const mix = new Map<string, { calls: number; usd: number | null }>();
  const tokens = { input: 0, cacheRead: 0, cacheWrite: 0, output: 0 };
  const usd = { cachedInput: 0, uncachedInput: 0, cacheWrite: 0, output: 0, total: 0 };
  let unpriced = 0;
  const [pp, ...pid] = pinnedModelKey.split("/");
  const pinnedPrice = priceFor(prices, pp, pid.join("/"));
  let pinnedUsd: number | null = pinnedPrice ? 0 : null;
  // One cache chain for the agent, one per sub-task child (a separate session).
  const prevPrompt = new Map<string, number>();
  const byKind: Receipt["byKind"] = { call: { calls: 0, usd: 0 }, subtask: { calls: 0, usd: 0 }, advisor: { calls: 0, usd: 0 } };

  for (const r of usage) {
    const k = byKind[r.kind] ?? byKind.call;
    k.calls++;
    if (k.usd !== null) k.usd = r.pricedUsd === null ? null : k.usd + r.pricedUsd;
    const key = `${r.provider}/${r.model}`;
    const m = mix.get(key) ?? { calls: 0, usd: 0 };
    m.calls++;
    for (const k of ["input", "cacheRead", "cacheWrite", "output"] as const) tokens[k] += r.usage[k];
    const p = priceFor(prices, r.provider, r.model);
    if (p) {
      const c = priceUsage(p, r.usage);
      for (const k of Object.keys(usd) as (keyof typeof usd)[]) usd[k] += c[k];
      if (m.usd !== null) m.usd += c.total;
    } else {
      unpriced++;
      m.usd = null;
    }
    // Replay the call on the pinned model with its cache kept warm: the previous
    // call's prompt is cached, the rest is fresh. Switching caused the routed
    // run's cache misses; a pinned run would not have had them. Advisor calls
    // are left out: a pinned run makes none.
    const prompt = r.usage.input + r.usage.cacheRead + r.usage.cacheWrite;
    const chain = r.kind === "subtask" ? `subtask:${r.decisionId}` : "agent";
    if (pinnedPrice && pinnedUsd !== null && prompt > 0 && r.kind !== "advisor") {
      const prev = prevPrompt.get(chain);
      const cache = prev === undefined
        ? { warm: false, ageS: null, ttlS: pinnedPrice.ttlS, resetReason: "never" as const }
        : { warm: true, ageS: 0, ttlS: pinnedPrice.ttlS, cachedTokens: prev };
      pinnedUsd += estimateCall(pinnedPrice, cache, prompt, 0, r.usage.output);
      prevPrompt.set(chain, prompt);
    }
    mix.set(key, m);
  }
  const promptTokens = tokens.input + tokens.cacheRead + tokens.cacheWrite;
  return {
    modelMix: [...mix].map(([model, v]) => ({ model, ...v })),
    tokens,
    usd,
    unpricedCalls: unpriced,
    cacheHitRate: promptTokens ? tokens.cacheRead / promptTokens : null,
    pinnedModel: pinnedModelKey,
    pinnedEstimateUsd: pinnedUsd,
    pinnedEstimateLabel: `ESTIMATE: the same agent and sub-task calls replayed on ${pinnedModelKey} with its cache kept warm (each call reads the previous prompt from cache), advisor calls left out; ignores that a pinned run would take other turns`,
    calls: usage.length,
    decisions: decisions.length,
    switches: decisions.filter((d) => d.policy.switched).length,
    decideMsTotal: decisions.reduce((n, d) => n + d.decideMs, 0),
    subtasks: decisions.filter((d) => d.level === "subtask").length,
    byKind,
  };
}

const $ = (x: number | null) => (x === null ? "n/a" : `$${x.toFixed(4)}`);
const pct = (x: number | null) => (x === null ? "n/a" : `${(x * 100).toFixed(1)}%`);

export function formatReceipt(r: Receipt): string {
  const lines = [
    "Routing receipt",
    `  Calls: ${r.calls}   decisions: ${r.decisions}   switches: ${r.switches}   sub-tasks: ${r.subtasks}`,
    "  Model mix:",
    ...r.modelMix.map((m) => `    ${m.model.padEnd(36)} ${String(m.calls).padStart(4)} calls  ${$(m.usd)}`),
    `  By kind: agent ${r.byKind.call.calls} calls ${$(r.byKind.call.usd)}, sub-task ${r.byKind.subtask.calls} calls ${$(r.byKind.subtask.usd)}, advisor ${r.byKind.advisor.calls} calls ${$(r.byKind.advisor.usd)}`,
    `  Cost: ${$(r.usd.total)}  (cached input ${$(r.usd.cachedInput)}, uncached input ${$(r.usd.uncachedInput)}, cache writes ${$(r.usd.cacheWrite)}, output ${$(r.usd.output)})`,
    `  Cache hit rate: ${pct(r.cacheHitRate)}  (cache-read tokens / all prompt tokens)`,
    `  Pinned to ${r.pinnedModel}: ${$(r.pinnedEstimateUsd)}  [${r.pinnedEstimateLabel}]`,
    `  Time spent deciding: ${(r.decideMsTotal / 1000).toFixed(2)} s`,
  ];
  if (r.unpricedCalls) lines.push(`  WARNING: ${r.unpricedCalls} call(s) on models with no price; cost above excludes them.`);
  return lines.join("\n");
}
