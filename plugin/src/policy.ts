// The policy: turns an engine's advice into a decision, using only the rules in
// policy/policy.yaml. The order below is fixed and is the order the rules are
// listed in POLICY.md. Floors are applied last, in applyFloors(), and nothing
// runs after them, so no advice and no task text can end below a floor.
import type { Floor, Policy } from "./config.ts";
import { EFFORTS } from "./config.ts";
import type { Advice, CostEstimate, Decision, Effort, Reason, RouteChoice, SessionFeatures, TierSpec } from "./types.ts";

export interface PolicyInput {
  advice: Advice;
  /** Advice the engine gave on the previous call of this task, if any. */
  previousAdvice?: Advice;
  features: SessionFeatures;
  reason: Reason;
  current?: RouteChoice;
  policy: Policy;
  tiers: TierSpec[];
  spentUsd: number;
  switchesSoFar: number;
  /** Median latency of the current tier's last calls in this task. */
  medianLatencyMsCurrent: number | null;
  /** Stay-vs-switch estimate for moving from `current` to `next`. */
  estimateFor: (next: RouteChoice) => CostEstimate;
  id?: string;
}

/** Glob match: `**` any path (including none), `*` within one path segment. */
export function matchGlob(glob: string, path: string): boolean {
  let re = "";
  for (let i = 0; i < glob.length; i++) {
    const c = glob[i];
    if (c === "*" && glob[i + 1] === "*") {
      if (glob[i + 2] === "/") { re += "(?:.*/)?"; i += 2; } else { re += ".*"; i += 1; }
    } else if (c === "*") re += "[^/]*";
    else re += c.replace(/[.+?^${}()|[\]\\]/g, "\\$&");
  }
  // A glob without a leading ** also matches below an absolute workspace root.
  return new RegExp(`^${re}$`).test(path.replace(/^\.\//, ""));
}

export function floorMatches(floor: Floor, f: SessionFeatures): boolean {
  if (f.touchedPaths.some((p) => floor.paths.some((g) => matchGlob(g, p)))) return true;
  const text = f.taskText.toLowerCase();
  return floor.textPatterns.some((t) => text.includes(t.toLowerCase()));
}

const effortRank = (e: Effort) => EFFORTS.indexOf(e);
const maxEffort = (a: Effort, b: Effort) => (effortRank(a) >= effortRank(b) ? a : b);
const minEffort = (a: Effort, b: Effort) => (effortRank(a) <= effortRank(b) ? a : b);

export function applyPolicy(a: PolicyInput): Decision {
  const { policy, features: f, current } = a;
  const byName = new Map(a.tiers.map((t) => [t.name, t]));
  const rank = (tier: string) => policy.tiers.indexOf(tier);
  const at = (i: number) => policy.tiers[Math.max(0, Math.min(policy.tiers.length - 1, i))];
  const mk = (tier: string, effort: Effort): RouteChoice => {
    const t = byName.get(tier);
    if (!t) throw new Error(`policy: tier "${tier}" has no model in the pool`);
    return { tier, provider: t.provider, modelId: t.modelId, effort: minEffort(effort, policy.maxEffort) };
  };
  const fired: string[] = [];

  // 1. Start point. Advice can always set the tier at the start of a request,
  //    and can raise it mid-task only when the advice itself went up.
  let advTier = a.advice.tier;
  if (rank(advTier) < 0) { fired.push("clamp.unknown_tier"); advTier = policy.defaultTier; }
  let choice: RouteChoice;
  let stickyRetry = false;

  if (a.reason === "direct") {
    // 2a. Side requests (compaction summaries) go to their own tier.
    choice = mk(policy.directRequestsTier, byName.get(policy.directRequestsTier)!.defaultEffort);
    fired.push("direct");
  } else if (a.reason === "retry" && policy.noSwitch.stickyOnRetry && current) {
    // 2b. An automatic retry stays where it was, keeping cache and thinking signatures.
    choice = current;
    fired.push("no_switch.retry_sticky");
    stickyRetry = true;
  } else {
    if (!current || a.reason === "user" || a.reason === "subtask") {
      choice = mk(advTier, a.advice.effort);
      fired.push("engine");
    } else {
      choice = current;
      const prev = a.previousAdvice && rank(a.previousAdvice.tier) >= 0 ? rank(a.previousAdvice.tier) : -1;
      if (rank(advTier) > rank(current.tier) && rank(advTier) > prev) {
        choice = mk(advTier, maxEffort(a.advice.effort, current.effort));
        fired.push("engine.raise");
      }
    }

    // 3. Step up one tier and one effort level when the agent is struggling.
    const up: string[] = [];
    if (f.failedCommandsLast3 >= policy.stepUp.failedCommandsLast3) up.push("step_up.failures");
    if (f.maxEditsSameFile >= policy.stepUp.sameFileEdits) up.push("step_up.same_file");
    if (f.turnsWithoutProgress >= policy.stepUp.turnsWithoutProgress) up.push("step_up.no_progress");
    if (up.length) {
      const next = at(rank(choice.tier) + 1);
      const bumped = EFFORTS[Math.min(EFFORTS.length - 1, effortRank(choice.effort) + 1)];
      choice = mk(next, maxEffort(bumped, byName.get(next)!.defaultEffort));
      fired.push(...up);
    }

    // 4. Step down one tier from the current one when calm, or when it is too slow.
    if (!up.length && current && choice.tier === current.tier && rank(current.tier) > 0) {
      const calm = f.calmTurns >= policy.stepDown.calmTurns && (f.testsNowPassing || !policy.stepDown.requireTestsPassing);
      const slow = a.medianLatencyMsCurrent !== null && a.medianLatencyMsCurrent > policy.latencyTargetMsPerCall;
      if (calm || slow) {
        const down = at(rank(current.tier) - 1);
        choice = mk(down, byName.get(down)!.defaultEffort);
        fired.push(calm ? "step_down.calm" : "step_down.latency");
      }
    }
  }

  // 5. Economics: a move down must pay for the cache it gives up.
  const isDown = (c: RouteChoice) =>
    !!current && (rank(c.tier) < rank(current.tier) || (c.tier === current.tier && effortRank(c.effort) < effortRank(current.effort)));
  let considered: RouteChoice | undefined;
  if (!stickyRetry && current && isDown(choice)) {
    considered = choice;
    const e = a.estimateFor(choice);
    if (e.stayUsd === null || e.switchUsd === null) { choice = current; fired.push("no_switch.unpriced"); }
    else if (e.cacheCurrent.warm && (e.paybackCalls === null || e.paybackCalls > policy.noSwitch.expectedRemainingCalls)) {
      choice = current; fired.push("no_switch.payback");
    }
  }

  // 6. Switch budget per task.
  const modelChanged = (c: RouteChoice) => !!current && (c.provider !== current.provider || c.modelId !== current.modelId);
  if (current && modelChanged(choice) && a.switchesSoFar >= policy.noSwitch.maxSwitchesPerTask) {
    considered ??= choice;
    choice = current;
    fired.push("no_switch.max_switches");
  }

  // 7. Cost ceiling: once a task has spent this much, use the cheapest tier.
  if (a.spentUsd >= policy.costCeilingUsdPerTask && rank(choice.tier) > 0) {
    choice = mk(policy.tiers[0], byName.get(policy.tiers[0])!.defaultEffort);
    fired.push("ceiling");
  }

  // 8. Context window: the conversation must fit, or Pi compacts (a cache reset).
  const need = (f.prefixTokens + f.newTokens) * 1.1;
  if (byName.get(choice.tier)!.contextWindow < need) {
    const fits = policy.tiers.slice(rank(choice.tier) + 1).find((t) => byName.get(t)!.contextWindow >= need) ?? policy.tiers.at(-1)!;
    if (fits !== choice.tier) { choice = mk(fits, maxEffort(choice.effort, byName.get(fits)!.defaultEffort)); fired.push("context_window"); }
  }

  // 9. Floors, last.
  const floorsApplied: string[] = [];
  for (const fl of policy.floors) {
    if (!floorMatches(fl, f)) continue;
    const tierOk = rank(choice.tier) >= rank(fl.minTier);
    const effortOk = !fl.minEffort || effortRank(choice.effort) >= effortRank(fl.minEffort);
    if (tierOk && effortOk) continue;
    choice = mk(tierOk ? choice.tier : fl.minTier, fl.minEffort ? maxEffort(choice.effort, fl.minEffort) : choice.effort);
    floorsApplied.push(`floor:${fl.name}`);
  }
  fired.push(...floorsApplied);

  // The estimate recorded: the switch made, or the one considered and refused,
  // or (on a plain stay) what moving to the neighbouring tier would have cost.
  const switched = modelChanged(choice);
  let alt: RouteChoice = choice;
  if (switched) alt = choice;
  else if (considered) alt = considered;
  else if (current && policy.tiers.length > 1) {
    const r = rank(current.tier);
    const n = at(r > 0 ? r - 1 : r + 1);
    alt = mk(n, byName.get(n)!.defaultEffort);
  }
  const estimate = a.estimateFor(alt);

  return {
    id: a.id ?? "",
    choice,
    previous: current,
    switched,
    rulesFired: fired,
    floorsApplied,
    advice: a.advice,
    estimate,
    summary: summarize(choice, current, switched, fired, estimate, alt, f),
  };
}

const RULE_TEXT: Record<string, (f: SessionFeatures) => string> = {
  engine: () => "the engine's advice at the start of the request",
  "engine.raise": () => "the engine now rates the task harder",
  "clamp.unknown_tier": () => "the engine named a tier the policy does not allow",
  direct: () => "side requests such as compaction summaries use their own tier",
  "no_switch.retry_sticky": () => "an automatic retry stays on the same model",
  "step_up.failures": (f) => `${f.failedCommandsLast3} failed commands in the last 3 turns`,
  "step_up.same_file": (f) => `the same file was edited ${f.maxEditsSameFile} times`,
  "step_up.no_progress": (f) => `${f.turnsWithoutProgress} turns without progress`,
  "step_down.calm": (f) => `${f.calmTurns} calm turns with tests passing`,
  "step_down.latency": () => "the current tier is slower than the latency target",
  "no_switch.payback": () => "the warm cache would not be paid back soon enough",
  "no_switch.unpriced": () => "a model has no price, so the switch cannot be priced",
  "no_switch.max_switches": () => "the task has used its switch budget",
  ceiling: () => "the task reached its cost ceiling",
  context_window: () => "the conversation does not fit the cheaper model's context window",
};

const usd = (x: number | null) => (x === null ? "unpriced" : `$${x.toFixed(4)}`);

function summarize(c: RouteChoice, cur: RouteChoice | undefined, switched: boolean, fired: string[], e: CostEstimate, alt: RouteChoice, f: SessionFeatures): string {
  const model = `${c.provider}/${c.modelId} (${c.effort})`;
  const why = fired.map((r) => (r.startsWith("floor:") ? `the ${r.slice(6)} floor` : RULE_TEXT[r]?.(f) ?? r)).join("; ");
  const head = !cur ? `Started on ${model}` : switched ? `Switched from ${cur.provider}/${cur.modelId} to ${model}` : `Stayed on ${model}`;
  const altName = `${alt.provider}/${alt.modelId}`;
  const money = cur && altName !== `${cur.provider}/${cur.modelId}` ? ` Stay ≈ ${usd(e.stayUsd)}, ${altName} ≈ ${usd(e.switchUsd)} for the next call.` : "";
  return `${head}${why ? ` because ${why}` : ""}.${money}`;
}
