// Replay a finished run's conversation through a policy and compare the tiers
// (see plugin/src/replay.ts for what it can and cannot show).
//
// Usage: plugin/node_modules/.bin/tsx plugin/scripts/replay.ts <session.jsonl> <decisions.jsonl>
//          [--policy F] [--pool F] [--prices F] [--verbose]
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { loadPolicy, loadPool, loadPrices } from "../src/config.ts";
import { replaySession, summarize } from "../src/replay.ts";

const args = process.argv.slice(2);
const flags = new Set(["--policy", "--pool", "--prices"]);
const opt = (name: string, dflt: string) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : dflt;
};
const positional = args.filter((a, i) => !a.startsWith("--") && !flags.has(args[i - 1]));
const [sessionFile, decisionsFile] = positional;
if (!sessionFile || !decisionsFile) {
  console.error("usage: replay.ts <session.jsonl> <decisions.jsonl> [--policy F] [--pool F] [--prices F] [--verbose]");
  process.exit(2);
}
const root = fileURLToPath(new URL("../../", import.meta.url));
const policy = loadPolicy(opt("--policy", join(root, "policy/policy.yaml")));
const pool = loadPool(opt("--pool", join(root, "config/pool.json")));
const prices = loadPrices(opt("--prices", join(root, "config/prices.json")));
const verbose = args.includes("--verbose");

const jsonl = (f: string) => readFileSync(f, "utf8").split("\n").filter((l) => l.trim()).map((l) => JSON.parse(l));
const messages = jsonl(sessionFile).filter((r) => r.type === "message").map((r) => r.message);
const rows = await replaySession(messages, jsonl(decisionsFile), { policy, tiers: pool.tiers, prices });
for (const r of rows) {
  if (verbose || r.ran !== r.now) {
    console.log(`call ${String(r.call).padStart(3)} turn ${String(r.turnIndex).padStart(3)}: ran ${r.ran.padEnd(6)} -> now ${r.now.padEnd(6)} ${r.rulesFired.join(",")}`);
  }
}
const s = summarize(rows);
console.log(`\ncalls: ${rows.length}  policy: v${policy.version}  changed: ${s.changed}`);
console.log(`ran:  ${JSON.stringify(s.ran)}  switches ${s.switchesRan}`);
console.log(`now:  ${JSON.stringify(s.now)}  switches ${s.switchesNow}`);
console.log("(the conversation is the run's own: this shows how decisions change, not how pass/fail would)");
