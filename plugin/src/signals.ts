// Session signals: features of the conversation so far, read from the messages
// Pi passes to route(). Pure function, no Pi runtime needed.
//
// A "turn" here is one assistant message (one LLM call) plus the tool results
// that answer its tool calls.
import type { Message, Usage } from "@earendil-works/pi-ai";
import type { SessionFeatures } from "./types.ts";

/** Commands that run a test suite (SWE-rebench covers Python, Go, Rust, Java and TypeScript). */
export const TEST_CMD = /pytest|tox\b|unittest|(npm|pnpm|yarn) (run )?test|jest|vitest|go test|cargo test|mvn|gradle/;
/** Output of a test command that means tests failed. */
export const TEST_FAIL = /\b\d+ failed\b|FAILED|Error:|AssertionError|--- FAIL|BUILD FAILURE|Failures: [1-9]/;

const EDIT_TOOLS = new Set(["edit", "write"]);
const PATH_TOOLS = new Set(["read", "edit", "write"]);

function text(content: unknown): string {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content.map((b: any) => (b?.type === "text" ? b.text : b?.type === "thinking" ? b.thinking : b?.type === "toolCall" ? JSON.stringify(b.arguments ?? {}) : "")).join("\n");
}
const approxTokens = (chars: number) => Math.ceil(chars / 4);
const normPath = (p: string) => p.replace(/^\.\//, "");

function maxSameFile(turns: TurnInfo[]): number {
  const n = new Map<string, number>();
  for (const t of turns) for (const p of t.edits) n.set(p, (n.get(p) ?? 0) + 1);
  return Math.max(0, ...n.values());
}

/** Number of failing tests reported in test output, or null if it gives no count. */
function failedCount(out: string): number | null {
  const m = out.match(/\b(\d+) failed\b/);
  if (m) return Number(m[1]);
  const go = out.match(/--- FAIL/g);
  if (go) return go.length;
  return null;
}

interface TurnInfo {
  failedCommands: number;
  progress: boolean;
  edits: string[];
}

/** Same-file edits are counted over this many recent turns: a burst of edits that ended is not thrashing. */
export const SAME_FILE_WINDOW_TURNS = 8;

export function extractFeatures(messages: readonly Message[], opts: { lastUsage?: Usage; currentModelKey?: string } = {}): SessionFeatures {
  const turns: TurnInfo[] = [];
  const callTurn = new Map<string, number>(); // toolCallId -> turn index (0-based)
  const callArgs = new Map<string, Record<string, any>>();
  const touched = new Set<string>();
  const callsSeen = new Set<string>();
  let taskText = "";
  let failingTestsSeen = false;
  let testsNowPassing = false;
  let lastFailCount: number | null = null;
  let thinkingOther = 0;
  let lastAssistantIdx = -1;

  messages.forEach((m: any, i) => {
    if (m.role === "user" && !taskText) taskText = text(m.content);
    if (m.role === "assistant") {
      lastAssistantIdx = i;
      turns.push({ failedCommands: 0, progress: false, edits: [] });
      const key = `${m.provider}/${m.model}`;
      for (const b of m.content ?? []) {
        if (b.type === "toolCall") {
          callTurn.set(b.id, turns.length - 1);
          callArgs.set(b.id, b.arguments ?? {});
        }
        if (b.type === "thinking" && opts.currentModelKey && key !== opts.currentModelKey) thinkingOther++;
      }
    }
    if (m.role === "toolResult") {
      const t = callTurn.get(m.toolCallId);
      const turn = t === undefined ? undefined : turns[t];
      const args = callArgs.get(m.toolCallId) ?? {};
      if (PATH_TOOLS.has(m.toolName) && typeof args.path === "string") touched.add(normPath(args.path));
      if (EDIT_TOOLS.has(m.toolName) && !m.isError && typeof args.path === "string") {
        if (turn) {
          turn.edits.push(normPath(args.path));
          turn.progress = true;
        }
      }
      // A successful call the agent has not made before explores something new: progress.
      // Repeating a call, or a call that fails, is not.
      const callKey = `${m.toolName} ${JSON.stringify(args)}`;
      if (!m.isError && !callsSeen.has(callKey) && turn) turn.progress = true;
      callsSeen.add(callKey);
      if (m.toolName === "bash") {
        const out = text(m.content);
        if (m.isError && turn) turn.failedCommands++;
        if (TEST_CMD.test(String(args.command ?? ""))) {
          const failing = m.isError || TEST_FAIL.test(out);
          const count = failing ? failedCount(out) : 0;
          if (failing) failingTestsSeen = true;
          testsNowPassing = !failing;
          if (count !== null && lastFailCount !== null && count < lastFailCount && turn) turn.progress = true;
          if (count !== null) lastFailCount = count;
        }
      }
    }
  });

  let calmTurns = 0;
  for (let i = turns.length - 1; i >= 0 && turns[i].failedCommands === 0; i--) calmTurns++;
  let turnsWithoutProgress = 0;
  for (let i = turns.length - 1; i >= 0 && !turns[i].progress; i--) turnsWithoutProgress++;

  // Prefix = what the provider already saw (and may have cached) on the last call.
  // New = the last reply's output (not cached yet) plus everything after it.
  const lastAssistant: any = lastAssistantIdx >= 0 ? messages[lastAssistantIdx] : undefined;
  const usage = opts.lastUsage ?? lastAssistant?.usage;
  const after = messages.slice(lastAssistantIdx + 1).reduce((n, m: any) => n + text(m.content).length, 0);
  let prefixTokens: number;
  let newTokens: number;
  const reported = usage ? usage.input + usage.cacheRead + usage.cacheWrite : 0;
  if (reported > 0) {
    prefixTokens = reported;
    newTokens = (usage!.output ?? 0) + approxTokens(after);
  } else {
    const before = messages.slice(0, lastAssistantIdx + 1).reduce((n, m: any) => n + text(m.content).length, 0);
    prefixTokens = approxTokens(before);
    newTokens = approxTokens(after);
  }

  return {
    turnIndex: turns.length,
    prefixTokens,
    newTokens,
    failedCommandsLast3: turns.slice(-3).reduce((n, t) => n + t.failedCommands, 0),
    failingTestsSeen,
    testsNowPassing,
    maxEditsSameFile: maxSameFile(turns.slice(-SAME_FILE_WINDOW_TURNS)),
    turnsWithoutProgress,
    calmTurns,
    touchedPaths: [...touched],
    taskText,
    thinkingBlocksFromOtherModels: thinkingOther,
  };
}

/** Thinking blocks in the conversation written by a model other than `modelKey` (provider/model). */
export function thinkingBlocksNotFrom(messages: readonly Message[], modelKey: string): number {
  let n = 0;
  for (const m of messages as any[]) {
    if (m.role !== "assistant" || `${m.provider}/${m.model}` === modelKey) continue;
    for (const b of m.content ?? []) if (b.type === "thinking") n++;
  }
  return n;
}
