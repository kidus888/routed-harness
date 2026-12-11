// Replay a finished run's conversation through the current router and policy.
//
// For each LLM call in a Pi session log, it rebuilds the conversation as it stood
// before that call, asks the router to decide again (engine 1, the rules engine),
// then feeds in the usage the call really had. It prints, per call, the tier the
// run used and the tier the current policy would pick, plus totals.
//
// Counterfactual on one axis only: the conversation is the one the run had. Had
// the run used other models, the agent would have taken other turns. So this
// shows how the decisions change, not how the outcome would.
//
// Usage: plugin/node_modules/.bin/tsx plugin/scripts/replay.ts <session.jsonl> <decisions.jsonl> [--policy F] [--pool F] [--prices F] [--verbose]
import { readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { loadPolicy, loadPool, loadPrices } from "../src/config.ts";
import { CacheTracker } from "../src/cost/cache-state.ts";
import { createEngine } from "../src/engines/engine.ts";
import { Router } from "../src/router.ts";
import { TraceWriter } from "../src/trace.ts";

const args = process.argv.slice(2);
const opt = (name: string, dflt: string) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : dflt;
};
const root = fileURLToPath(new URL("../../", import.meta.url));
const [sessionFile, decisionsFile] = args.filter((a, i) => !a.startsWith("--") && !args[i - 1]?.startsWith("--policy") && !args[i - 1]?.startsWith("--pool") && !args[i - 1]?.startsWith("--prices"));
if (!sessionFile || !decisionsFile) {
  console.error("usage: replay.ts <session.jsonl> <decisions.jsonl> [--policy F] [--pool F] [--prices F] [--verbose]");
  process.exit(2);
}
const policy = loadPolicy(opt("--policy", join(root, "policy/policy.yaml")));
const pool = loadPool(opt("--pool", join(root, "config/pool.json")));
const prices = loadPrices(opt("--prices", join(root, "config/prices.json")));
const verbose = args.includes("--verbose");

const jsonl = (f: string) => readFileSync(f, "utf8").split("\n").filter((l) => l.trim()).map((l) => JSON.parse(l));
const messages = jsonl(sessionFile).filter((r) => r.type === "message").map((r) => r.message).filter((m) => m.role !== "system");
const recorded = jsonl(decisionsFile);

const trace = new TraceWriter(join(tmpdir(), `rh-replay-${process.pid}`), { config: "replay", taskId: "replay", attempt: 1 });
const engine = createEngine("rules", {});
let clock = Date.parse(recorded[0]?.ts ?? "2026-01-01T00:00:00Z");
const router = new Router({ policy, tiers: pool.tiers, prices, engine, tracker: new CacheTracker(), trace, now: () => clock });
const find = (provider: string, id: string) => ({ provider, id, api: "replay" }) as any;

const count = (xs: string[]) => xs.reduce<Record<string, number>>((o, x) => ((o[x] = (o[x] ?? 0) + 1), o), {});
const was: string[] = [];
const now: string[] = [];
let call = 0;
for (let i = 0; i < messages.length; i++) {
  const m = messages[i];
  if (m.role !== "assistant") continue;
  const rec = recorded[call];
  if (rec) clock = Date.parse(rec.ts);
  const out = await router.route({ reason: rec?.reason ?? (call ? "continuation" : "user"), messages: messages.slice(0, i) }, find);
  const before = rec?.policy.final.tier ?? "?";
  const after = out.record.policy.final.tier;
  was.push(before);
  now.push(after);
  if (verbose || before !== after) {
    console.log(`call ${String(call + 1).padStart(3)} turn ${String(out.record.turnIndex).padStart(3)}: ran ${before.padEnd(6)} -> now ${after.padEnd(6)} ${out.record.policy.rulesFired.join(",")}`);
  }
  router.onAssistantMessage({ provider: m.provider, model: m.model, usage: m.usage, stopReason: m.stopReason });
  call++;
}
const switches = (xs: string[]) => xs.filter((x, i) => i > 0 && x !== xs[i - 1]).length;
console.log(`\ncalls: ${call}  policy: v${policy.version}`);
console.log(`ran:  ${JSON.stringify(count(was))}  switches ${switches(was)}`);
console.log(`now:  ${JSON.stringify(count(now))}  switches ${switches(now)}`);
