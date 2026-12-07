import { test, expect } from "vitest";
import { loadPolicy, loadPool, loadPrices, priceFor } from "../src/config.ts";
test("repo configs load and every pool tier is priced", () => {
  const r = new URL("../../", import.meta.url).pathname;
  const pol = loadPolicy(r + "policy/policy.yaml"), pool = loadPool(r + "config/pool.json"), pr = loadPrices(r + "config/prices.json");
  for (const t of pool.tiers) expect(priceFor(pr, t.provider, t.modelId)).not.toBeNull();
  expect(pool.tiers.map(t => t.name)).toEqual(pol.tiers);
});
