// Wiring only: reads the environment, registers the routed/auto virtual model,
// listens to Pi events, and adds the /route command. All logic lives in the
// modules it imports.
//
// It never registers context, context_with_system or before_provider_request
// handlers: Pi assembles every request; this plugin only picks the model.
//
// Environment:
//   ROUTER_MODE=auto|off    auto (default) selects routed/auto at session start
//   ROUTER_ENGINE=rules|llm decision engine (default rules; llm asks the pool's cheapest model)
//   ROUTER_POLICY, ROUTER_PRICES, ROUTER_POOL   file paths (default: repo files)
//   ROUTER_TRACE_DIR        where decision records go
//   ROUTER_RUN_META         JSON {config, taskId, attempt}
//   ROUTER_CHILD=1          set in sub-task children (no delegation, no auto-select)
//   ROUTER_SUBTASK_TIMEOUT_S time limit for one sub-task child (default 900)
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import type { Usage } from "@earendil-works/pi-ai";
import { getAgentDir, VERSION, type ExtensionAPI, type ExtensionContext } from "@earendil-works/pi-coding-agent";
import { loadPolicy, loadPool, loadPrices, priceFor } from "./config.ts";
import { priceUsage } from "./cost/switch-cost.ts";
import { CacheTracker } from "./cost/cache-state.ts";
import { createEngine, withTimeout, type EngineName } from "./engines/engine.ts";
import { Router, type RouterState } from "./router.ts";
import { parseRunMeta, TraceWriter } from "./trace.ts";
import { explainDecisions } from "./ui/explain.ts";
import { registerDelegate } from "./subtask/delegate.ts";
import { buildReceipt, formatReceipt } from "./ui/receipt.ts";

export const PLUGIN_VERSION = "0.2.0";
const VIRTUAL = { provider: "routed", id: "auto" } as const;

export default function (pi: ExtensionAPI): void {
  const env = process.env;
  const root = fileURLToPath(new URL("../../", import.meta.url));
  const mode = env.ROUTER_MODE === "off" ? "off" : "auto";
  const engineName = (env.ROUTER_ENGINE ?? "rules") as EngineName;
  const isChild = env.ROUTER_CHILD === "1";

  const policy = loadPolicy(env.ROUTER_POLICY ?? join(root, "policy/policy.yaml"));
  const pool = loadPool(env.ROUTER_POOL ?? join(root, "config/pool.json"));
  const prices = loadPrices(env.ROUTER_PRICES ?? join(root, "config/prices.json"));
  for (const t of policy.tiers) {
    if (!pool.tiers.some((p) => p.name === t)) throw new Error(`routed-harness: policy tier "${t}" has no model in pool.json`);
  }
  const pinned = pool.tiers.find((t) => t.name === policy.pinnedTier)!;
  const traceDir = env.ROUTER_TRACE_DIR ?? join(getAgentDir(), "routed-harness", new Date().toISOString().replace(/[:.]/g, "-"));
  const trace = new TraceWriter(traceDir, parseRunMeta(env.ROUTER_RUN_META));
  // Engine 2 asks the pool's cheapest tier through Pi's own model registry (so Pi resolves its key);
  // the registry is only reachable from a route() call, which always comes before the engine runs.
  let registry: ExtensionContext["modelRegistry"] | undefined;
  const advisorTier = pool.tiers[0];
  const complete = async (prompt: string, signal?: AbortSignal): Promise<{ text: string; usage: Usage }> => {
    const model = registry?.find(advisorTier.provider, advisorTier.modelId);
    if (!registry || !model) throw new Error(`advisor model ${advisorTier.provider}/${advisorTier.modelId} not available`);
    const msg = await registry.complete(model, { messages: [{ role: "user", content: prompt, timestamp: Date.now() }] }, { signal, maxTokens: 1024 });
    if (msg.stopReason === "error" || msg.stopReason === "aborted") throw new Error(msg.errorMessage ?? `advisor call ${msg.stopReason}`);
    return { text: msg.content.map((c) => (c.type === "text" ? c.text : "")).join(""), usage: msg.usage };
  };
  const onUsage = (usage: Usage, latencyMs: number) => {
    const p = priceFor(prices, advisorTier.provider, advisorTier.modelId);
    trace.usage({
      schema: "route-usage/1", ts: new Date().toISOString(), decisionId: null, kind: "advisor",
      provider: advisorTier.provider, model: advisorTier.modelId, usage, pricedUsd: p ? priceUsage(p, usage).total : null, latencyMs,
    });
  };
  const engine = withTimeout(createEngine(engineName, engineName === "llm" ? { complete, onUsage } : {}), policy.engineTimeoutMs);
  const router = new Router({ policy, tiers: pool.tiers, prices, engine, tracker: new CacheTracker(), trace, now: Date.now });

  // Level 2: sub-tasks. Only the routed configurations get the delegate tool (A and B stay plain Pi),
  // and a child never does, so it cannot delegate again.
  let routingOn = mode === "auto";
  if (mode === "auto" && !isChild) {
    registerDelegate(pi, {
      router,
      floorsInEffect: () => {
        const last = [...trace.decisions].reverse().find((d) => d.level === "call");
        return (last?.policy.floorsApplied ?? []).map((f) => {
          const fl = policy.floors.find((x) => `floor:${x.name}` === f);
          return fl ? `${fl.name}: at least ${fl.minTier}${fl.minEffort ? `/${fl.minEffort}` : ""}` : f;
        });
      },
      pinnedWhenOff: () => (routingOn ? undefined : { tier: pinned.name, provider: pinned.provider, modelId: pinned.modelId, effort: pinned.defaultEffort }),
      timeoutS: Number(env.ROUTER_SUBTASK_TIMEOUT_S) || undefined,
    });
  }

  pi.registerFlag("route-off", { description: "Start with routing off, pinned to the policy's pinned model", type: "boolean", default: false });

  pi.registerVirtualModel<RouterState>({
    provider: VIRTUAL.provider,
    id: VIRTUAL.id,
    name: `Routed (policy v${policy.version}, ${engine.name})`,
    thinkingLevels: ["medium"],
    contextWindow: Math.min(...pool.tiers.map((t) => t.contextWindow)),
    async route(request, ctx) {
      registry = ctx.modelRegistry;
      router.hydrate(request.state);
      const out = await router.route(request, (p, id) => ctx.modelRegistry.find(p, id));
      return { model: out.model, thinkingLevel: out.thinkingLevel, state: request.reason === "direct" ? undefined : structuredClone(router.state) };
    },
  });

  const setPinned = async (ctx: ExtensionContext) => {
    const m = ctx.modelRegistry.find(pinned.provider, pinned.modelId);
    if (!m || !(await pi.setModel(m))) throw new Error(`routed-harness: cannot select pinned model ${pinned.provider}/${pinned.modelId}`);
  };
  const setRouted = async (ctx: ExtensionContext) => {
    const m = ctx.modelRegistry.find(VIRTUAL.provider, VIRTUAL.id);
    if (!m || !(await pi.setModel(m))) throw new Error("routed-harness: cannot select routed/auto");
  };

  pi.on("session_start", async (_e, ctx) => {
    const routeOff = pi.getFlag("route-off") === true;
    const loaded = {
      plugin: "routed-harness", pluginVersion: PLUGIN_VERSION, piVersion: VERSION, policyVersion: policy.version,
      mode: routeOff ? "off" : mode, engine: engine.name, child: isChild, pool: pool.tiers, pinned: `${pinned.provider}/${pinned.modelId}`,
      traceDir, runMeta: trace.meta, selectedAtStart: ctx.model ? `${ctx.model.provider}/${ctx.model.id}` : null, ts: new Date().toISOString(),
    };
    trace.writeJson("loaded.json", loaded);
    trace.event("loaded", loaded);
    if (routeOff) {
      routingOn = false;
      await setPinned(ctx);
    }
    else if (mode === "auto" && !isChild) await setRouted(ctx);
  });

  pi.on("message_end", async (event) => {
    const m: any = event.message;
    if (m.role === "assistant") router.onAssistantMessage(m);
  });

  pi.on("session_compact", async (event) => router.onCompaction(event.reason));

  const writeReport = () => {
    const r = buildReceipt(trace.usages, trace.decisions, prices, `${pinned.provider}/${pinned.modelId}`);
    trace.writeJson("receipt.json", r);
    trace.writeText("receipt.txt", formatReceipt(r));
    trace.writeText("route-explain.txt", explainDecisions(trace.decisions, 5));
    return r;
  };
  pi.on("agent_settled", async () => void writeReport());

  pi.registerCommand("route", {
    description: "Explain routing decisions; /route off | on | receipt",
    getArgumentCompletions: (prefix: string) =>
      ["off", "on", "receipt"].filter((v) => v.startsWith(prefix)).map((v) => ({ value: v, label: v })),
    handler: async (args, ctx) => {
      const arg = args.trim();
      if (arg === "off") {
        await setPinned(ctx);
        routingOn = false;
        trace.event("routing_off", { pinned: `${pinned.provider}/${pinned.modelId}` });
        ctx.ui.notify(`Routing is off. Pi is pinned to ${pinned.provider}/${pinned.modelId}. /route on turns it back on.`, "info");
      } else if (arg === "on") {
        await setRouted(ctx);
        routingOn = true;
        trace.event("routing_on", {});
        ctx.ui.notify(`Routing is on (policy v${policy.version}, engine ${engine.name}).`, "info");
      } else if (arg === "receipt") {
        ctx.ui.notify(formatReceipt(writeReport()), "info");
      } else {
        ctx.ui.notify(explainDecisions(trace.decisions, 5), "info");
      }
    },
  });
}
