import { describe, expect, test } from "vitest";
import { extractFeatures } from "../src/signals.ts";
import { assistant, turn, user } from "./fixtures/build.ts";

const fail = (cmd: string) => turn("bash", { command: cmd }, "boom\n\nCommand exited with code 1", true);
const ok = (cmd: string, out = "fine") => turn("bash", { command: cmd }, out);
const edit = (path: string, err = false) => turn("edit", { path, edits: [] }, err ? "no match" : "ok", err);

describe("extractFeatures", () => {
  test("counts two failed bash commands in the last three turns", () => {
    const m = [user("fix it"), ...fail("make"), ...ok("ls"), ...ok("ls"), ...fail("make"), ...fail("make"), ...ok("ls")];
    const f = extractFeatures(m);
    expect(f.turnIndex).toBe(6);
    expect(f.failedCommandsLast3).toBe(2);
    expect(f.calmTurns).toBe(1);
  });

  test("detects failing pytest output then passing", () => {
    const failing = [user("t"), ...turn("bash", { command: "pytest -q" }, "3 failed, 2 passed\nCommand exited with code 1", true)];
    const f1 = extractFeatures(failing);
    expect(f1.failingTestsSeen).toBe(true);
    expect(f1.testsNowPassing).toBe(false);
    const f2 = extractFeatures([...failing, ...ok("pytest -q", "5 passed in 0.3s")]);
    expect(f2.failingTestsSeen).toBe(true);
    expect(f2.testsNowPassing).toBe(true);
  });

  test("go and cargo test failures are recognised", () => {
    expect(extractFeatures([user("t"), ...turn("bash", { command: "go test ./..." }, "--- FAIL: TestX", true)]).failingTestsSeen).toBe(true);
    expect(extractFeatures([user("t"), ...turn("bash", { command: "cargo test" }, "test result: FAILED. 1 passed; 2 failed", true)]).failingTestsSeen).toBe(true);
  });

  test("same file edited 3 times gives maxEditsSameFile 3; failed edits do not count", () => {
    const m = [user("t"), ...edit("a.py"), ...edit("b.py"), ...edit("a.py"), ...edit("a.py", true), ...edit("./a.py")];
    const f = extractFeatures(m);
    expect(f.maxEditsSameFile).toBe(3);
    expect(f.touchedPaths.sort()).toEqual(["a.py", "b.py"]);
  });

  test("turnsWithoutProgress resets on a successful edit; repeated and failed commands are not progress", () => {
    const m = [user("t"), ...ok("ls"), ...edit("a.py"), ...ok("ls"), ...ok("ls"), ...fail("make")];
    expect(extractFeatures(m).turnsWithoutProgress).toBe(3);
    expect(extractFeatures([user("t"), ...ok("ls"), ...ok("ls")]).turnsWithoutProgress).toBe(1);
  });

  test("exploring something new is progress (reading the code at the start does not look like being stuck)", () => {
    const m = [user("t"), ...ok("ls"), ...ok("cat a.py"), ...turn("read", { path: "b.py" }, "x = 1"), ...ok("grep -rn foo ."), ...ok("cat c.py"), ...ok("cat d.py")];
    expect(extractFeatures(m).turnsWithoutProgress).toBe(0);
    const failing = [user("t"), ...fail("make a"), ...fail("make b"), ...fail("make c")];
    expect(extractFeatures(failing).turnsWithoutProgress).toBe(3);
  });

  test("same-file edits count only the last 8 turns, so a finished burst of edits stops counting", () => {
    const burst = [user("t"), ...edit("a.py"), ...edit("a.py"), ...edit("a.py"), ...edit("a.py")];
    expect(extractFeatures(burst).maxEditsSameFile).toBe(4);
    const later = [...burst, ...ok("pytest -q", "5 passed"), ...ok("cat a.py"), ...ok("git diff"), ...ok("ls"), ...ok("cat b.py"), ...ok("cat c.py")];
    expect(extractFeatures(later).maxEditsSameFile).toBe(2);
    expect(extractFeatures([...later, ...ok("cat d.py"), ...ok("cat e.py")]).maxEditsSameFile).toBe(0);
  });

  test("a drop in the failing-test count is progress", () => {
    const m = [
      user("t"),
      ...turn("bash", { command: "pytest" }, "4 failed", true),
      ...ok("cat a"),
      ...turn("bash", { command: "pytest" }, "1 failed, 3 passed", true),
    ];
    expect(extractFeatures(m).turnsWithoutProgress).toBe(0);
  });

  test("prefixTokens uses provider usage when present, chars/4 otherwise", () => {
    const withUsage = [user("t"), assistant([], { usage: { input: 100, cacheRead: 5000, cacheWrite: 900, output: 40 }, text: "x" }), user("more please")];
    const f = extractFeatures(withUsage);
    expect(f.prefixTokens).toBe(6000);
    // the previous reply's output is not cached yet, so it counts as new
    expect(f.newTokens).toBe(40 + Math.ceil("more please".length / 4));
    // first call: nothing has been sent before, so everything is new
    const first = extractFeatures([user("a".repeat(400))]);
    expect(first.prefixTokens).toBe(0);
    expect(first.newTokens).toBe(100);
  });

  test("counts thinking blocks from another model", () => {
    const m = [user("t"), assistant([], { model: "big", thinking: true, text: "a" }), assistant([], { model: "small", thinking: true, text: "b" })];
    expect(extractFeatures(m, { currentModelKey: "anthropic/small" }).thinkingBlocksFromOtherModels).toBe(1);
    expect(extractFeatures(m, { currentModelKey: "openai/gpt" }).thinkingBlocksFromOtherModels).toBe(2);
  });

  test("taskText is the first user message, touchedPaths include read paths", () => {
    const m = [user("Fix payments/ledger.py rounding"), ...turn("read", { path: "src/payments/ledger.py" }, "...")];
    const f = extractFeatures(m);
    expect(f.taskText).toContain("payments/ledger.py");
    expect(f.touchedPaths).toEqual(["src/payments/ledger.py"]);
  });
});
