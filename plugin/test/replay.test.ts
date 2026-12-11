import { fileURLToPath } from "node:url";
import { describe, expect, test } from "vitest";
import { loadPolicy, loadPool, loadPrices } from "../src/config.ts";
import { replaySession, summarize, type RecordedDecision } from "../src/replay.ts";
import { assistant, turn, user } from "./fixtures/build.ts";

const root = fileURLToPath(new URL("../../", import.meta.url));
const policy = loadPolicy(root + "policy/policy.yaml");
const pool = loadPool(root + "config/pool.json");
const prices = loadPrices(root + "config/prices.json");
const deps = { policy, tiers: pool.tiers, prices };

const ok = (cmd: string) => turn("bash", { command: cmd }, "fine");
const fail = (cmd: string) => turn("bash", { command: cmd }, "Traceback\n\nCommand exited with code 1", true);
// Reads the code, then two failed commands: on the last call the run has 2 failures in its last 3 turns.
const session = [
  user("Fix the total in the weekly report"),
  ...ok("ls"), ...ok("cat report.py"), ...fail("python report.py"), ...fail("python report.py --week 3"),
  assistant([], { text: "Looking at the traceback." }),
];

/** What a live run under `p` would have recorded: the same routing, call by call. */
async function recordedUnder(p: typeof policy): Promise<RecordedDecision[]> {
  const rows = await replaySession(session, [], { ...deps, policy: p });
  return rows.map((r, i) => ({ ts: new Date(1_000_000 + i * 1000).toISOString(), reason: i ? "continuation" : "user", policy: { final: { tier: r.now } } }));
}

describe("policy replay", () => {
  test("replay with the identical policy changes zero decisions", async () => {
    const recorded = await recordedUnder(policy);
    const rows = await replaySession(session, recorded, deps);
    expect(rows).toHaveLength(5);
    expect(summarize(rows).changed).toBe(0);
    expect(rows.at(-1)).toMatchObject({ ran: "large", rulesFired: ["step_up.failures"] });
  });

  test("replay with the step-up threshold at 3 failed commands changes exactly the fixture's one step-up", async () => {
    const recorded = await recordedUnder(policy);
    const alt = { ...policy, version: "alt", stepUp: { ...policy.stepUp, failedCommandsLast3: 3 } };
    const rows = await replaySession(session, recorded, { ...deps, policy: alt });
    expect(summarize(rows).changed).toBe(1);
    expect(rows.filter((r) => r.ran !== r.now)).toEqual([expect.objectContaining({ call: 5, ran: "large", now: "small" })]);
  });
});
