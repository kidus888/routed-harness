// Plain-words explanation of the latest decisions, used by /route and written
// to route-explain.txt when a task settles (same function, same text).
import type { DecisionRecord } from "../trace.ts";

const $ = (x: number | null) => (x === null ? "unpriced" : `$${x.toFixed(4)}`);
const k = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n));

export function explainOne(d: DecisionRecord): string {
  const e = d.estimate;
  const c = e.cacheCurrent;
  const cache = d.policy.previous
    ? c.warm
      ? `The cache was warm (${k(e.prefixTokens)} tokens, ${Math.round(c.ageS ?? 0)} s old).`
      : `The cache was cold (${c.resetReason ?? "unknown"}), so staying gave no cache discount.`
    : "First call of the task: no cache yet.";
  const payback = e.paybackCalls === null ? "" : e.paybackCalls === 0 ? " Switching cost no more than staying." : ` A switch pays back after ${e.paybackCalls.toFixed(1)} calls.`;
  const loss = d.contextLoss.crossProvider || d.contextLoss.thinkingBlocksDropped
    ? ` Lost on this switch: ${d.contextLoss.thinkingBlocksDropped} thinking block(s) from the previous model${d.contextLoss.crossProvider ? ", and the provider changed (tool and reasoning formats differ)" : ""}.`
    : "";
  const adv = d.engine.output;
  const advice = `Engine ${adv.engine} advised ${adv.tier}/${adv.effort} (confidence ${adv.confidence.toFixed(1)})${adv.error ? `, but failed: ${adv.error}` : ""}.`;
  return `Call ${d.turnIndex + 1} [${d.reason}]: ${d.summary} ${cache}${payback}${loss} ${advice}${d.error ? ` ERROR: ${d.error}.` : ""}`;
}

export function explainDecisions(records: DecisionRecord[], n = 5): string {
  if (!records.length) return "No routing decisions yet (routing is off, or no call has been made).";
  const last = records.slice(-n);
  const switches = records.filter((r) => r.policy.switched).length;
  return [`Last ${last.length} of ${records.length} decisions (${switches} switches so far, policy v${records.at(-1)!.policy.version}):`, ...last.map(explainOne)].join("\n");
}
