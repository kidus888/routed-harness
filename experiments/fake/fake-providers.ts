// Registers two fake providers backed by experiments/fake/server.mjs:
//   fake-openai/mini   cheap, automatic caching (no write charge)
//   fake-anthropic/big expensive, explicit cache writes
// Prices match experiments/fake/prices.json so Pi's own cost and the plugin's
// priced cost can be compared.
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const base = `http://127.0.0.1:${process.env.FAKE_PORT ?? 8787}/v1`;

export default function (pi: ExtensionAPI) {
  const model = (id: string, cost: { input: number; output: number; cacheRead: number; cacheWrite: number }) => ({
    type: "chat" as const,
    id,
    name: `Fake ${id}`,
    reasoning: true,
    input: ["text" as const],
    cost,
    contextWindow: 272_000,
    maxTokens: 8192,
  });
  pi.registerProvider("fake-openai", {
    name: "Fake OpenAI", baseUrl: base, apiKey: "fake", api: "openai-completions",
    models: [model("mini", { input: 0.1, output: 0.5, cacheRead: 0.01, cacheWrite: 0 })],
  });
  pi.registerProvider("fake-anthropic", {
    name: "Fake Anthropic", baseUrl: base, apiKey: "fake", api: "openai-completions",
    models: [model("big", { input: 2, output: 10, cacheRead: 0.2, cacheWrite: 2.5 })],
  });
}
