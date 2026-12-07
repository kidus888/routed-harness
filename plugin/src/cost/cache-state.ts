import type { PriceTable } from "../config.ts";
import { priceFor } from "../config.ts";
import type { CacheState, RouteChoice } from "../types.ts";

/**
 * Cache identity of a route choice. Normally provider/model; when changing the
 * reasoning effort on that model invalidates its cache (effortBustsCache), the
 * effort is part of the key, so an effort change is priced as a cold switch.
 */
export function cacheKey(choice: RouteChoice, prices: PriceTable): string {
  const base = `${choice.provider}/${choice.modelId}`;
  return priceFor(prices, choice.provider, choice.modelId)?.effortBustsCache ? `${base}#${choice.effort}` : base;
}

/**
 * Tracks when each cache key was last written or read by a response. A key is
 * warm while (now - lastTouch) < ttl and no compaction has happened since.
 * A compaction rewrites the conversation prefix, so it resets every key.
 */
export class CacheTracker {
  private last = new Map<string, { at: number; tokens?: number }>();
  private resetAfter = new Map<string, "compaction">();

  /** Record a response on `key`; `promptTokens` is the prompt size it cached. */
  touch(key: string, atMs: number, promptTokens?: number): void {
    this.last.set(key, { at: atMs, tokens: promptTokens });
    this.resetAfter.delete(key);
  }

  resetAll(reason: "compaction"): void {
    for (const k of this.last.keys()) this.resetAfter.set(k, reason);
  }

  state(key: string, nowMs: number, ttlS: number): CacheState {
    const entry = this.last.get(key);
    if (entry === undefined) return { warm: false, ageS: null, ttlS, resetReason: "never" };
    const ageS = (nowMs - entry.at) / 1000;
    const reset = this.resetAfter.get(key);
    if (reset) return { warm: false, ageS, ttlS, resetReason: reset };
    if (ageS >= ttlS) return { warm: false, ageS, ttlS, resetReason: "idle" };
    return entry.tokens === undefined ? { warm: true, ageS, ttlS } : { warm: true, ageS, ttlS, cachedTokens: entry.tokens };
  }
}
