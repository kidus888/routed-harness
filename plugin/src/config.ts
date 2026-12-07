import { readFileSync } from "node:fs";
import { parse } from "yaml";
import type { Effort, TierSpec } from "./types.ts";

export interface Floor {
  name: string;
  paths: string[];
  textPatterns: string[];
  minTier: string;
  minEffort?: Effort;
}

export interface Policy {
  version: string;
  tiers: string[];
  defaultTier: string;
  pinnedTier: string;
  maxEffort: Effort;
  costCeilingUsdPerTask: number;
  latencyTargetMsPerCall: number;
  floors: Floor[];
  stepUp: { failedCommandsLast3: number; sameFileEdits: number; turnsWithoutProgress: number };
  stepDown: { calmTurns: number; requireTestsPassing: boolean };
  noSwitch: { maxSwitchesPerTask: number; expectedRemainingCalls: number; stickyOnRetry: boolean };
  directRequestsTier: string;
  engineTimeoutMs: number;
}

/** Prices that replace the base prices when a call's prompt exceeds inputTokensAbove. */
export interface PriceTier {
  inputTokensAbove: number;
  input: number;
  output: number;
  cacheRead: number;
  cacheWrite: number;
}

export interface ModelPrice {
  key: string;
  /** Long-context tiers, lowest threshold first. */
  tiers?: PriceTier[];
  input: number;
  output: number;
  cacheRead: number;
  cacheWrite: number;
  cacheWrite1h: number | null;
  kind: "explicit-write" | "automatic";
  ttlS: number;
  effortBustsCache: boolean;
  aliases: string[];
  source: string;
}

export interface PriceTable {
  retrieved: string;
  reference: { model: string; why: string };
  models: Record<string, ModelPrice>;
  byAlias: Map<string, string>;
}

export const EFFORTS: readonly Effort[] = ["off", "minimal", "low", "medium", "high", "xhigh", "max"];

function fail(file: string, field: string, problem: string): never {
  throw new Error(`${file}: ${field}: ${problem}`);
}
function num(o: any, k: string, file: string): number {
  const v = o?.[k];
  if (typeof v !== "number" || !Number.isFinite(v) || v < 0) fail(file, k, "must be a non-negative number");
  return v;
}
function str(o: any, k: string, file: string): string {
  const v = o?.[k];
  if (typeof v !== "string" || v === "") fail(file, k, "must be a non-empty string");
  return v;
}
function strs(o: any, k: string, file: string): string[] {
  const v = o?.[k] ?? [];
  if (!Array.isArray(v) || v.some((x) => typeof x !== "string")) fail(file, k, "must be a list of strings");
  return v;
}

export function loadPolicy(path: string): Policy {
  const f = "policy";
  const y = parse(readFileSync(path, "utf8"));
  const tiers = strs(y, "tiers", f);
  if (tiers.length === 0) fail(f, "tiers", "must list at least one tier");
  const tier = (field: string, v: string) => {
    if (!tiers.includes(v)) fail(f, field, `unknown tier "${v}" (allowed: ${tiers.join(", ")})`);
    return v;
  };
  const effort = (field: string, v: unknown): Effort | undefined => {
    if (v === undefined) return undefined;
    if (typeof v !== "string" || !EFFORTS.includes(v as Effort)) fail(f, field, `unknown effort "${v}"`);
    return v as Effort;
  };
  const floors: Floor[] = (y.floors ?? []).map((fl: any, i: number) => {
    const name = str(fl, "name", f);
    return {
      name,
      paths: strs(fl, "paths", f),
      textPatterns: strs(fl, "text_patterns", f),
      minTier: tier(`floors.${name}.min_tier`, str(fl, "min_tier", f)),
      minEffort: effort(`floors.${name}.min_effort`, fl.min_effort),
    };
  });
  const su = y.step_up, sd = y.step_down, ns = y.no_switch;
  return {
    version: String(y.version ?? fail(f, "version", "missing")),
    tiers,
    defaultTier: tier("default_tier", str(y, "default_tier", f)),
    pinnedTier: tier("pinned_tier", str(y, "pinned_tier", f)),
    maxEffort: effort("max_effort", y.max_effort ?? fail(f, "max_effort", "missing"))!,
    costCeilingUsdPerTask: num(y, "cost_ceiling_usd_per_task", f),
    latencyTargetMsPerCall: num(y, "latency_target_ms_per_call", f),
    floors,
    stepUp: {
      failedCommandsLast3: num(su, "failed_commands_in_last_3_turns", f),
      sameFileEdits: num(su, "same_file_edits", f),
      turnsWithoutProgress: num(su, "turns_without_progress", f),
    },
    stepDown: { calmTurns: num(sd, "calm_turns", f), requireTestsPassing: Boolean(sd?.require_tests_passing) },
    noSwitch: {
      maxSwitchesPerTask: num(ns, "max_switches_per_task", f),
      expectedRemainingCalls: num(ns, "expected_remaining_calls", f),
      stickyOnRetry: Boolean(ns?.sticky_on_retry),
    },
    directRequestsTier: tier("direct_requests_tier", str(y, "direct_requests_tier", f)),
    engineTimeoutMs: num(y, "engine_timeout_ms", f),
  };
}

export function loadPrices(path: string): PriceTable {
  const f = "prices";
  const y = JSON.parse(readFileSync(path, "utf8"));
  const models: Record<string, ModelPrice> = {};
  const byAlias = new Map<string, string>();
  for (const [key, m] of Object.entries<any>(y.models ?? {})) {
    if (m.kind !== "explicit-write" && m.kind !== "automatic") fail(f, `${key}.kind`, "explicit-write or automatic");
    models[key] = {
      key,
      input: num(m, "input", f), output: num(m, "output", f),
      cacheRead: num(m, "cacheRead", f), cacheWrite: num(m, "cacheWrite", f),
      cacheWrite1h: m.cacheWrite1h ?? null, kind: m.kind, ttlS: num(m, "ttlS", f),
      effortBustsCache: Boolean(m.effortBustsCache), aliases: strs(m, "aliases", f), source: str(m, "source", f),
      tiers: (m.tiers ?? []).map((t: any) => ({
        inputTokensAbove: num(t, "inputTokensAbove", f), input: num(t, "input", f), output: num(t, "output", f),
        cacheRead: num(t, "cacheRead", f), cacheWrite: num(t, "cacheWrite", f),
      })).sort((x: PriceTier, y: PriceTier) => x.inputTokensAbove - y.inputTokensAbove),
    };
    byAlias.set(key, key);
    const provider = key.split("/")[0];
    for (const a of models[key].aliases) byAlias.set(`${provider}/${a}`, key);
  }
  return { retrieved: str(y, "retrieved", f), reference: y.reference, models, byAlias };
}

export function loadPool(path: string): { tiers: TierSpec[]; pinned: string } {
  const y = JSON.parse(readFileSync(path, "utf8"));
  const tiers: TierSpec[] = (y.tiers ?? []).map((t: any) => ({
    name: str(t, "name", "pool"), provider: str(t, "provider", "pool"), modelId: str(t, "modelId", "pool"),
    defaultEffort: str(t, "defaultEffort", "pool") as Effort, contextWindow: num(t, "contextWindow", "pool"),
  }));
  return { tiers, pinned: str(y, "pinned", "pool") };
}

export function priceFor(prices: PriceTable, provider: string, modelId: string): ModelPrice | null {
  const key = prices.byAlias.get(`${provider}/${modelId}`);
  return key ? prices.models[key] : null;
}
