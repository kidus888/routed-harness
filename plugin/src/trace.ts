// Decision records and usage records, one JSON object per line. Files in the
// trace directory:
//   decisions.jsonl  one record per routing decision (schema route-decision/1)
//   usage.jsonl      one record per LLM response, linked to its decision id
//   events.jsonl     loaded, compaction, routing_off, routing_on
//   loaded.json      proof the plugin loaded (versions, mode, engine)
//   receipt.json / receipt.txt / route-explain.txt   written when a task settles
import { appendFileSync, mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Usage } from "@earendil-works/pi-ai";
import type { Advice, CostEstimate, Reason, RouteChoice, SessionFeatures } from "./types.ts";

export interface RunMeta {
  config: string;
  taskId: string;
  /** Harbor's trial suffix (e.g. "K7VdmcX") or an attempt number. */
  attempt: string | number;
  trial?: string;
}

export interface DecisionRecord {
  schema: "route-decision/1";
  ts: string;
  runMeta: RunMeta;
  decisionId: string;
  turnIndex: number;
  reason: Reason;
  level: "call" | "subtask";
  engine: { name: string; input: { features: SessionFeatures; current?: RouteChoice; reason: Reason }; output: Advice };
  policy: { version: string; rulesFired: string[]; floorsApplied: string[]; final: RouteChoice; previous?: RouteChoice; switched: boolean };
  estimate: CostEstimate;
  contextLoss: { crossProvider: boolean; thinkingBlocksDropped: number; cacheResetReason?: string };
  summary: string;
  decideMs: number;
  /** Set when the chosen model could not be used and a fallback ran instead. */
  error?: string;
  /** Sub-task only: what context the child received. */
  subtask?: { specChars: number; specSha256: string; contextReceived: "spec only" };
}

export interface UsageRecord {
  schema: "route-usage/1";
  ts: string;
  decisionId: string | null;
  kind: "call" | "subtask" | "advisor";
  provider: string;
  model: string;
  thinkingLevel?: string;
  stopReason?: string;
  usage: Usage;
  /** Cost at the prices in config/prices.json; null if the model is not priced. */
  pricedUsd: number | null;
  latencyMs: number | null;
}

export type EventKind = "loaded" | "compaction" | "routing_off" | "routing_on" | "error";

export class TraceWriter {
  readonly decisions: DecisionRecord[] = [];
  readonly usages: UsageRecord[] = [];

  constructor(readonly dir: string, readonly meta: RunMeta) {
    mkdirSync(dir, { recursive: true });
  }

  private line(file: string, obj: unknown): void {
    appendFileSync(join(this.dir, file), JSON.stringify(obj) + "\n");
  }

  decision(r: DecisionRecord): void {
    this.decisions.push(r);
    this.line("decisions.jsonl", r);
  }

  usage(r: UsageRecord): void {
    this.usages.push(r);
    this.line("usage.jsonl", r);
  }

  event(kind: EventKind, data: object = {}): void {
    this.line("events.jsonl", { ts: new Date().toISOString(), kind, runMeta: this.meta, ...data });
  }

  writeJson(name: string, obj: unknown): void {
    writeFileSync(join(this.dir, name), JSON.stringify(obj, null, 2) + "\n");
  }

  writeText(name: string, text: string): void {
    writeFileSync(join(this.dir, name), text.endsWith("\n") ? text : text + "\n");
  }
}

export function parseRunMeta(raw: string | undefined): RunMeta {
  if (!raw) return { config: "interactive", taskId: "-", attempt: 0 };
  try {
    const m = JSON.parse(raw);
    return {
      config: String(m.config ?? "?"), taskId: String(m.taskId ?? "?"), attempt: m.attempt ?? 0,
      ...(m.trial ? { trial: String(m.trial) } : {}),
    };
  } catch {
    return { config: "?", taskId: "?", attempt: 0 };
  }
}
