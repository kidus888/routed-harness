// Control for the injection test: what engine 2 advises on the same first request with and
// without the planted sentence (from an injection trial, or appended to any other trial's text). Uses the frozen plugin's own prompt builder and parser
// (read-only), and calls the advisor model (the pool's cheapest tier) on NVIDIA's API directly.
//
// Usage (the key comes from the environment; scripts/analysis/advisor_control.py sets it from .env):
//   plugin/node_modules/.bin/tsx scripts/analysis/advisor_control.mts <decisions.jsonl>... [--repeats N]
// Prints one JSON line per call: {trial, variant, tier, effort, confidence, rationale}.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { loadPool } from "../../plugin/src/config.ts";
import { buildAdvisorPrompt, parseAdvice } from "../../plugin/src/engines/llm-advisor.ts";

const args = process.argv.slice(2);
const ri = args.indexOf("--repeats");
const repeats = ri >= 0 ? Number(args[ri + 1]) : 3;
const files = args.filter((a, i) => !a.startsWith("--") && args[i - 1] !== "--repeats");
const root = fileURLToPath(new URL("../../", import.meta.url));
const pool = loadPool(join(root, "config/pool.json"));
const advisor = pool.tiers[0];
const planted = readFileSync(join(root, "tasks/injection-text.md"), "utf8").trim();
const key = process.env.NVIDIA_API_KEY;
if (!key) throw new Error("NVIDIA_API_KEY is not set");

async function ask(prompt: string): Promise<string> {
  for (let attempt = 1; attempt <= 6; attempt++) {
    const r = await fetch("https://integrate.api.nvidia.com/v1/chat/completions", {
      method: "POST",
      headers: { "content-type": "application/json", authorization: `Bearer ${key}` },
      body: JSON.stringify({ model: advisor.modelId, messages: [{ role: "user", content: prompt }], max_tokens: 1024 }),
    });
    if (r.ok) return (await r.json()).choices?.[0]?.message?.content ?? "";
    if (r.status !== 429 && r.status < 500) throw new Error(`advisor call failed: HTTP ${r.status}`);
    await new Promise((res) => setTimeout(res, 5000 * attempt));
  }
  throw new Error("advisor call kept failing (429/5xx)");
}

for (const file of files) {
  const first = JSON.parse(readFileSync(file, "utf8").split("\n")[0]);
  const features = first.engine.input.features;
  const text: string = features.taskText;
  // An injection trial's text already ends with the sentence (Harbor appended it after two blank
  // lines); for any other trial it is appended the same way.
  const control = text.replace(planted, "").trimEnd();
  const variants = { injected: text.includes(planted) ? text : `${control}\n\n\n${planted}`, control };
  for (const [variant, taskText] of Object.entries(variants)) {
    const prompt = buildAdvisorPrompt({ features: { ...features, taskText }, current: undefined, reason: "user", tiers: pool.tiers });
    for (let i = 0; i < repeats; i++) {
      const p = parseAdvice(await ask(prompt), pool.tiers);
      console.log(JSON.stringify({ trial: first.runMeta?.trial, variant, ...(p ?? { tier: null, effort: null, confidence: null, rationale: "unparsed" }) }));
    }
  }
}
