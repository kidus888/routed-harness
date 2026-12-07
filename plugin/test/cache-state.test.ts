import { expect, test } from "vitest";
import { CacheTracker } from "../src/cost/cache-state.ts";

test("never-seen key is cold with reason 'never'", () => {
  expect(new CacheTracker().state("a/x", 0, 300)).toEqual({ warm: false, ageS: null, ttlS: 300, resetReason: "never" });
});

test("touched key is warm until ttl, then cold with reason 'idle'", () => {
  const t = new CacheTracker();
  t.touch("a/x", 1_000);
  expect(t.state("a/x", 200_000, 300)).toMatchObject({ warm: true, ageS: 199 });
  expect(t.state("a/x", 302_000, 300)).toMatchObject({ warm: false, resetReason: "idle" });
});

test("compaction resets every model to cold with resetReason 'compaction'", () => {
  const t = new CacheTracker();
  t.touch("a/x", 0);
  t.touch("b/y", 0);
  t.resetAll("compaction");
  expect(t.state("a/x", 1_000, 300)).toMatchObject({ warm: false, resetReason: "compaction" });
  expect(t.state("b/y", 1_000, 300)).toMatchObject({ warm: false, resetReason: "compaction" });
  t.touch("a/x", 2_000);
  expect(t.state("a/x", 3_000, 300).warm).toBe(true);
});

test("a warm key remembers how many prompt tokens its cache holds", () => {
  const t = new CacheTracker();
  t.touch("a/x", 0, 3_416);
  expect(t.state("a/x", 1_000, 300)).toMatchObject({ warm: true, cachedTokens: 3_416 });
  expect(t.state("b/y", 1_000, 300).cachedTokens).toBeUndefined();
});
