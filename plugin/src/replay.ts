// Replay a finished run's conversation through a policy (engine 1, the rules engine).
//
// For each LLM call in the session, it rebuilds the conversation as it stood
// before that call, lets a fresh Router decide, then feeds in the usage the call
// really had (so cache and spend state follow the run). It returns, per call, the
// tier the run used and the tier this policy picks.
//
// Counterfactual on one axis only: the conversation is the one the run had. Had
// the run used other models, the agent would have taken other turns, so this
// shows how the decisions change, not how the outcome (pass or fail) would.
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { Message } from "@earendil-works/pi-ai";
import type { Policy, PriceTable } from "./config.ts";
import { CacheTracker } from "./cost/cache-state.ts";
import { createEngine, type DecisionEngine } from "./engines/engine.ts";
import { Router } from "./router.ts";
import { TraceWriter } from "./trace.ts";
import type { Reason, TierSpec } from "./types.ts";

export interface RecordedDecision {
  ts: string;
  reason: Reason;
  level?: string;
  policy: { final: { tier: string } };
}

export interface ReplayRow {
  call: number;
  turnIndex: number;
  ran: string;
  now: string;
  rulesFired: string[];
}

export async function replaySession(
  messages: readonly Message[],
  recorded: readonly RecordedDecision[],
  deps: { policy: Policy; tiers: TierSpec[]; prices: PriceTable; engine?: DecisionEngine },
): Promise<ReplayRow[]> {
  const calls = recorded.filter((d) => (d.level ?? "call") === "call");
  const trace = new TraceWriter(mkdtempSync(join(tmpdir(), "rh-replay-")), { config: "replay", taskId: "replay", attempt: 1 });
  let clock = Date.parse(calls[0]?.ts ?? "2026-01-01T00:00:00Z");
  const router = new Router({
    policy: deps.policy, tiers: deps.tiers, prices: deps.prices, engine: deps.engine ?? createEngine("rules", {}),
    tracker: new CacheTracker(), trace, now: () => clock,
  });
  const find = (provider: string, id: string) => ({ provider, id, api: "replay" }) as any;
  const rows: ReplayRow[] = [];
  const convo = messages.filter((m: any) => m.role !== "system");
  for (let i = 0; i < convo.length; i++) {
    const m: any = convo[i];
    if (m.role !== "assistant") continue;
    const rec = calls[rows.length];
    if (rec) clock = Date.parse(rec.ts);
    const out = await router.route({ reason: rec?.reason ?? (rows.length ? "continuation" : "user"), messages: convo.slice(0, i) }, find);
    rows.push({
      call: rows.length + 1, turnIndex: out.record.turnIndex, ran: rec?.policy.final.tier ?? "?",
      now: out.record.policy.final.tier, rulesFired: out.record.policy.rulesFired,
    });
    router.onAssistantMessage({ provider: m.provider, model: m.model, usage: m.usage, stopReason: m.stopReason });
  }
  return rows;
}

export function summarize(rows: readonly ReplayRow[]): { changed: number; ran: Record<string, number>; now: Record<string, number>; switchesRan: number; switchesNow: number } {
  const count = (xs: string[]) => xs.reduce<Record<string, number>>((o, x) => ((o[x] = (o[x] ?? 0) + 1), o), {});
  const switches = (xs: string[]) => xs.filter((x, i) => i > 0 && x !== xs[i - 1]).length;
  const ran = rows.map((r) => r.ran);
  const now = rows.map((r) => r.now);
  return { changed: rows.filter((r) => r.ran !== r.now).length, ran: count(ran), now: count(now), switchesRan: switches(ran), switchesNow: switches(now) };
}
