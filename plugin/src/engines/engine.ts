// The decision-engine interface. An engine only gives advice (tier, effort,
// confidence); the policy (policy.ts) decides. Engines are swapped with
// ROUTER_ENGINE and never read or change the policy.
import type { Usage } from "@earendil-works/pi-ai";
import type { Advice, EngineInput } from "../types.ts";
import { RulesEngine } from "./rules.ts";
import { LlmAdvisorEngine } from "./llm-advisor.ts";

export interface DecisionEngine {
  readonly name: string;
  advise(input: EngineInput, signal?: AbortSignal): Promise<Advice>;
}

export interface EngineDeps {
  /** Only the "llm" engine needs this: one completion from the advisor model. */
  complete?: (prompt: string, signal?: AbortSignal) => Promise<{ text: string; usage: Usage }>;
  /** Only the "llm" engine: told the advisor's own usage after each call. */
  onUsage?: (usage: Usage, latencyMs: number) => void;
}

export type EngineName = "rules" | "llm";

export function createEngine(name: EngineName, deps: EngineDeps): DecisionEngine {
  if (name === "rules") return new RulesEngine();
  if (name === "llm") {
    if (!deps.complete) throw new Error("engine llm needs a complete() function");
    return new LlmAdvisorEngine({ complete: deps.complete, onUsage: deps.onUsage });
  }
  throw new Error(`unknown engine "${name}" (rules | llm)`);
}

function fallback(engine: string, input: EngineInput, error: string, latencyMs: number): Advice {
  const tier = input.current?.tier ?? input.tiers[0].name;
  const effort = input.current?.effort ?? input.tiers.find((t) => t.name === tier)!.defaultEffort;
  return { engine, tier, effort, confidence: 0, rationale: `engine failed (${error}); keeping ${tier}`, latencyMs, error };
}

/**
 * Wrap an engine so it can never block or break a request: on timeout, throw,
 * or advice naming an unknown tier, it returns advice to keep the current tier
 * (or the cheapest tier on the first call) with `error` set.
 */
export function withTimeout(engine: DecisionEngine, ms: number): DecisionEngine {
  return {
    name: engine.name,
    async advise(input, signal) {
      const t0 = Date.now();
      const ctrl = new AbortController();
      signal?.addEventListener("abort", () => ctrl.abort(), { once: true });
      let timer: ReturnType<typeof setTimeout> | undefined;
      const timeout = new Promise<never>((_, rej) => {
        timer = setTimeout(() => { ctrl.abort(); rej(new Error("timeout")); }, ms);
      });
      try {
        const a = await Promise.race([engine.advise(input, ctrl.signal), timeout]);
        if (!a || !input.tiers.some((t) => t.name === a.tier)) {
          return fallback(engine.name, input, `unknown tier "${a?.tier}"`, Date.now() - t0);
        }
        return { ...a, latencyMs: a.latencyMs || Date.now() - t0 };
      } catch (e) {
        return fallback(engine.name, input, e instanceof Error ? e.message : String(e), Date.now() - t0);
      } finally {
        clearTimeout(timer);
      }
    },
  };
}
