// Engine 1: rules, no LLM. Rates the task's difficulty from its text only, so
// its advice is the same on every call of a task. Reacting to how the session
// goes (failures, no progress, calm) is the policy's job, not the engine's.
import type { Advice, EngineInput } from "../types.ts";
import type { DecisionEngine } from "./engine.ts";

const HARD_WORDS = /race|deadlock|regression|concurren|segfault|memory leak/i;
// Things that look like file paths: a/b.ext or name.ext with a code-ish extension.
const FILE_REF = /\b[\w./-]+\.(py|ts|tsx|js|go|rs|java|kt|rb|c|cc|cpp|h|hpp|cs|toml|yaml|yml|json)\b/g;

export class RulesEngine implements DecisionEngine {
  readonly name = "rules";

  async advise(input: EngineInput): Promise<Advice> {
    const t0 = Date.now();
    const text = input.features.taskText;
    const files = new Set(text.match(FILE_REF) ?? []);
    const cues: string[] = [];
    if (text.length > 4000) cues.push(`long task text (${text.length} chars)`);
    if (files.size >= 3) cues.push(`names ${files.size} files`);
    if (HARD_WORDS.test(text)) cues.push(`mentions "${text.match(HARD_WORDS)![0]}"`);

    const names = input.tiers.map((t) => t.name);
    const large = cues.length > 0;
    const tier = large ? names[names.length - 1] : names[0];
    return {
      engine: this.name,
      tier,
      effort: large ? "high" : "medium",
      confidence: cues.length >= 2 ? 0.8 : 0.6,
      rationale: large ? `hard: ${cues.join(", ")}` : "no difficulty cues in the task text",
      latencyMs: Date.now() - t0,
    };
  }
}
