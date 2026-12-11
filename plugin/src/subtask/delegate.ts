// The delegate tool: the agent hands a self-contained sub-task to a fresh Pi
// process on the model the router picks for it (routing level 2). The child gets
// only the spec (spec.ts), runs once in print mode, and its final reply comes
// back as the tool result. Its usage is recorded in the parent's trace.
//
// The child runs with ROUTER_CHILD=1, ROUTER_MODE=off and no extensions, so it
// cannot delegate again and is not routed itself.
import { spawn } from "node:child_process";
import { existsSync } from "node:fs";
import type { Usage } from "@earendil-works/pi-ai";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import type { Router } from "../router.ts";
import type { RouteChoice } from "../types.ts";
import { buildSpec } from "./spec.ts";

const DEFAULT_TIMEOUT_S = 900;
const RESULT_CHARS = 8000;
const STDERR_CHARS = 2000;

export interface ChildMessage {
  provider: string;
  model: string;
  usage: Usage;
  stopReason?: string;
}

/** The command that runs Pi again: the same entry script when Pi was started as `node cli.js`, else `pi`. */
export function piEntry(argv1: string | undefined = process.argv[1], execPath: string = process.execPath): string[] {
  if (argv1 && existsSync(argv1)) return [execPath, argv1];
  return ["pi"];
}

export function childInvocation(
  choice: RouteChoice, spec: string, parentEnv: NodeJS.ProcessEnv, entry: string[] = piEntry(),
): { command: string; args: string[]; env: NodeJS.ProcessEnv } {
  const [command, ...pre] = entry;
  const args = [
    ...pre, "--mode", "json", "-p", "--no-session", "--no-extensions",
    "--provider", choice.provider, "--model", choice.modelId, "--thinking", choice.effort,
    spec,
  ];
  return { command, args, env: { ...parentEnv, ROUTER_CHILD: "1", ROUTER_MODE: "off" } };
}

/** The child's final reply and each assistant message's usage, from its `--mode json` event stream. */
export function readChildEvents(stdout: string): { finalText: string; usages: ChildMessage[]; stopReason?: string; errorMessage?: string } {
  let finalText = "";
  let stopReason: string | undefined;
  let errorMessage: string | undefined;
  const usages: ChildMessage[] = [];
  for (const line of stdout.split("\n")) {
    if (!line.trim()) continue;
    let e: any;
    try {
      e = JSON.parse(line);
    } catch {
      continue;
    }
    const m = e?.type === "message_end" ? e.message : undefined;
    if (m?.role !== "assistant" || !m.usage) continue;
    usages.push({ provider: m.provider, model: m.model, usage: m.usage, stopReason: m.stopReason });
    stopReason = m.stopReason;
    errorMessage = m.errorMessage;
    const text = (Array.isArray(m.content) ? m.content : []).filter((c: any) => c?.type === "text").map((c: any) => c.text).join("");
    if (text.trim()) finalText = text;
  }
  return { finalText, usages, stopReason, errorMessage };
}

function runChild(inv: ReturnType<typeof childInvocation>, cwd: string, timeoutMs: number, signal?: AbortSignal):
  Promise<{ code: number | null; stdout: string; stderr: string; timedOut: boolean }> {
  return new Promise((resolve) => {
    let stdout = "";
    let stderr = "";
    let timedOut = false;
    const proc = spawn(inv.command, inv.args, { cwd, env: inv.env, shell: false, stdio: ["ignore", "pipe", "pipe"] });
    const stop = () => {
      if (proc.exitCode !== null) return;
      proc.kill("SIGTERM");
      setTimeout(() => proc.exitCode === null && proc.kill("SIGKILL"), 5000).unref();
    };
    const timer = setTimeout(() => { timedOut = true; stop(); }, timeoutMs);
    signal?.addEventListener("abort", stop, { once: true });
    proc.stdout.on("data", (d) => (stdout += d.toString()));
    proc.stderr.on("data", (d) => (stderr = (stderr + d.toString()).slice(-STDERR_CHARS)));
    const done = (code: number | null) => {
      clearTimeout(timer);
      signal?.removeEventListener("abort", stop);
      resolve({ code, stdout, stderr, timedOut });
    };
    proc.on("close", (code) => done(code));
    proc.on("error", (err) => { stderr += String(err); done(null); });
  });
}

const DelegateParams = Type.Object({
  goal: Type.String({ description: "What the sub-task must do, self-contained: the child sees nothing else from this conversation." }),
  acceptance: Type.String({ description: "How to tell it is done, e.g. a command whose output shows success." }),
  files: Type.Optional(Type.Array(Type.String(), { description: "Paths the sub-task needs to look at or change." })),
  last_error: Type.Optional(Type.String({ description: "The relevant error output so far, if any." })),
});

export function registerDelegate(pi: ExtensionAPI, deps: {
  router: Router;
  floorsInEffect: () => string[];
  /** When routing is off (/route off), sub-tasks run on this choice instead. */
  pinnedWhenOff: () => RouteChoice | undefined;
  timeoutS?: number;
}): void {
  pi.registerTool({
    name: "delegate",
    label: "Delegate",
    description: [
      "Run a self-contained sub-task in a fresh agent on a model the router picks for it (often a cheaper one).",
      "The sub-agent sees only what you pass: goal, acceptance check, files and last error, not this conversation.",
      "Good uses: run the test suite and summarize the failures; find every caller of a function; write a reproduction script.",
      "It works in the same repository and can change files. Returns the sub-agent's final report.",
    ].join(" "),
    promptSnippet: "delegate: hand a self-contained sub-task (e.g. run tests and summarize failures) to a fresh, often cheaper sub-agent",
    // The one nudge: in the first graded run the agent never delegated. Test output is the long,
    // low-reasoning text a cheaper model can read for the expensive one.
    promptGuidelines: [
      "To run a test suite whose output may be long, use delegate with a goal like \"run <the exact test command>, do not change any files, and report which tests fail with the key error line for each\": the long output then stays out of your context and a cheaper model reads it.",
    ],
    parameters: DelegateParams,
    async execute(_id, params, signal, _onUpdate, ctx: ExtensionContext) {
      const spec = buildSpec({ goal: params.goal, acceptance: params.acceptance, files: params.files, lastError: params.last_error }, deps.floorsInEffect());
      const find = (p: string, id: string) => ctx.modelRegistry.find(p, id);
      const routed = await deps.router.routeSubtask(params.goal, spec, find, signal);
      const choice = deps.pinnedWhenOff() ?? routed.choice;
      const decisionId = routed.record.decisionId;
      const t0 = Date.now();
      const run = await runChild(childInvocation(choice, spec, process.env), ctx.cwd, (deps.timeoutS ?? DEFAULT_TIMEOUT_S) * 1000, signal);
      const out = readChildEvents(run.stdout);
      for (const u of out.usages) deps.router.onSubtaskUsage(decisionId, u);
      const head = `[sub-task ${decisionId} ran on ${choice.tier} (${choice.provider}/${choice.modelId}, effort ${choice.effort}); ` +
        `${out.usages.length} model calls in ${Math.round((Date.now() - t0) / 1000)} s; exit ${run.code}${run.timedOut ? ", stopped at the time limit" : ""}]`;
      const failed = run.code !== 0 || run.timedOut || out.stopReason === "error" || out.stopReason === "aborted";
      const body = out.finalText.trim()
        ? out.finalText.slice(-RESULT_CHARS)
        : `(no final reply${out.errorMessage ? `; error: ${out.errorMessage}` : ""}${run.stderr.trim() ? `; stderr: ${run.stderr.trim().slice(-500)}` : ""})`;
      return {
        content: [{ type: "text", text: `${head}\n${body}` }],
        details: { decisionId, choice, calls: out.usages.length, exitCode: run.code, timedOut: run.timedOut, failed },
      };
    },
  });
}
