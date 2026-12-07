import type { ModelPrice, PriceTable } from "../config.ts";
import { priceFor } from "../config.ts";
import type { CacheState, CostEstimate, RouteChoice } from "../types.ts";
import { CacheTracker, cacheKey } from "./cache-state.ts";

const PER_M = 1e-6;

/**
 * Cost in USD of one call. Prices are USD per million tokens.
 *   cached = warm ? min(prefix, tokens the cache last held) : 0
 *   explicit-write (Anthropic): warm = cached*read + (prefix-cached+new)*write + out*output
 *                               cold = (prefix+new)*write + out*output
 *   automatic (OpenAI):         warm = cached*read + (prefix-cached+new)*input + out*output
 *                               cold = (prefix+new)*input + out*output
 */
export function estimateCall(p: ModelPrice, cache: CacheState, prefixTokens: number, newTokens: number, outTokens: number): number {
  p = ratesFor(p, prefixTokens + newTokens);
  const fresh = p.kind === "explicit-write" ? p.cacheWrite : p.input;
  // A warm cache holds at most the prompt it last saw; the rest of the prefix is fresh input.
  const cached = cache.warm ? Math.min(prefixTokens, cache.cachedTokens ?? prefixTokens) : 0;
  const inputUsd = cached * p.cacheRead + (prefixTokens - cached + newTokens) * fresh;
  return (inputUsd + outTokens * p.output) * PER_M;
}

/**
 * Long-context pricing: when the prompt (prefix + new tokens) exceeds a tier's
 * threshold, every token of the call is priced at that tier's rates.
 */
export function ratesFor(p: ModelPrice, promptTokens: number): ModelPrice {
  const tier = (p.tiers ?? []).filter((t) => promptTokens > t.inputTokensAbove).at(-1);
  return tier ? { ...p, ...tier } : p;
}

const WARM: CacheState = { warm: true, ageS: 0, ttlS: Infinity };

export function estimateStayVsSwitch(a: {
  current: RouteChoice;
  next: RouteChoice;
  prices: PriceTable;
  tracker: CacheTracker;
  nowMs: number;
  prefixTokens: number;
  newTokens: number;
  expectedOutputTokens: number;
}): CostEstimate {
  const pc = priceFor(a.prices, a.current.provider, a.current.modelId);
  const pn = priceFor(a.prices, a.next.provider, a.next.modelId);
  const cacheCurrent = a.tracker.state(cacheKey(a.current, a.prices), a.nowMs, pc?.ttlS ?? 0);
  const cacheNext = a.tracker.state(cacheKey(a.next, a.prices), a.nowMs, pn?.ttlS ?? 0);
  const out: CostEstimate = {
    prefixTokens: a.prefixTokens, newTokens: a.newTokens, expectedOutputTokens: a.expectedOutputTokens,
    cacheCurrent, cacheNext, stayUsd: null, switchUsd: null, perCallSavingUsd: null, paybackCalls: null,
  };
  if (!pc || !pn) return out;

  const call = (p: ModelPrice, c: CacheState) => estimateCall(p, c, a.prefixTokens, a.newTokens, a.expectedOutputTokens);
  const stay = call(pc, cacheCurrent);
  const sw = call(pn, cacheNext);
  const saving = call(pc, WARM) - call(pn, WARM);
  out.stayUsd = stay;
  out.switchUsd = sw;
  out.perCallSavingUsd = saving;
  out.paybackCalls = sw <= stay ? 0 : saving > 0 ? (sw - stay) / saving : null;
  return out;
}

export interface PricedUsage {
  cachedInput: number;
  uncachedInput: number;
  cacheWrite: number;
  output: number;
  total: number;
}

/**
 * Price the usage a provider reported. Pi normalises usage so that `input`
 * excludes cached and cache-write tokens for every provider (for OpenAI it
 * subtracts them: pi-ai dist/api/openai-responses-shared.js), so the four
 * buckets never overlap.
 */
export function priceUsage(p: ModelPrice, u: { input: number; output: number; cacheRead: number; cacheWrite: number }): PricedUsage {
  const r = ratesFor(p, u.input + u.cacheRead + u.cacheWrite);
  const out = {
    cachedInput: u.cacheRead * r.cacheRead * PER_M,
    uncachedInput: u.input * r.input * PER_M,
    cacheWrite: u.cacheWrite * r.cacheWrite * PER_M,
    output: u.output * r.output * PER_M,
    total: 0,
  };
  out.total = out.cachedInput + out.uncachedInput + out.cacheWrite + out.output;
  return out;
}
