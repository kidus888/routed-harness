import { test, expect } from "vitest";
import { loadPolicy, loadPool, loadPrices, priceFor } from "../src/config.ts";

const r = new URL("../../", import.meta.url).pathname;

// Every pool the repository ships: the graded one and the $0 test pool selected by ROUTER_POOL/ROUTER_PRICES.
for (const dir of ["config/", "config/test-free/"]) {
  test(`${dir} loads, every pool tier is priced, tiers match the policy, reference is priced`, () => {
    const pol = loadPolicy(r + "policy/policy.yaml"), pool = loadPool(r + dir + "pool.json"), pr = loadPrices(r + dir + "prices.json");
    for (const t of pool.tiers) expect(priceFor(pr, t.provider, t.modelId)).not.toBeNull();
    expect(pool.tiers.map(t => t.name)).toEqual(pol.tiers);
    const [rp, ...rid] = (pr.reference?.model ?? "").split("/");
    expect(priceFor(pr, rp, rid.join("/"))).not.toBeNull();
  });
}
