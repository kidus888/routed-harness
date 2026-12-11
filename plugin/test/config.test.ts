import { describe, expect, test } from "vitest";
import { mkdtempSync, writeFileSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { loadPolicy, loadPrices, priceFor } from "../src/config.ts";

const POLICY = new URL("../../policy/policy.yaml", import.meta.url).pathname;

function tmp(name: string, body: string): string {
  const d = mkdtempSync(join(tmpdir(), "rh-"));
  const p = join(d, name);
  writeFileSync(p, body);
  return p;
}

const prices = {
  retrieved: "2026-12-07",
  reference: { model: "anthropic/big", why: "test" },
  models: {
    "anthropic/big": {
      input: 5, output: 25, cacheRead: 0.5, cacheWrite: 6.25, cacheWrite1h: 10,
      kind: "explicit-write", ttlS: 300, effortBustsCache: false,
      aliases: ["big-2026-11-01"], source: "Prompt caching prices A",
    },
  },
};

describe("config", () => {
  test("loads policy v1.2.0 with tiers in order and max effort", () => {
    const p = loadPolicy(POLICY);
    expect(p.version).toBe("1.2.0");
    expect(p.maxEffort).toBe("high");
    expect(p.tiers).toEqual(["small", "large"]);
    expect(p.floors.map((f) => f.name)).toEqual(["payments", "auth"]);
    expect(p.stepUp.failedCommandsLast3).toBeGreaterThan(0);
  });

  test("rejects a policy whose floor names an unknown tier", () => {
    const body = readFileSync(POLICY, "utf8").replace("min_tier: large", "min_tier: huge");
    expect(() => loadPolicy(tmp("p.yaml", body))).toThrow(/payments/);
  });

  test("priceFor resolves an alias to its price key", () => {
    const t = loadPrices(tmp("prices.json", JSON.stringify(prices)));
    expect(priceFor(t, "anthropic", "big-2026-11-01")?.input).toBe(5);
    expect(priceFor(t, "anthropic", "big")?.output).toBe(25);
  });

  test("priceFor returns null for an unknown model", () => {
    const t = loadPrices(tmp("prices.json", JSON.stringify(prices)));
    expect(priceFor(t, "openai", "nope")).toBeNull();
  });
});
